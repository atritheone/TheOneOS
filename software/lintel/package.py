"""Build the Lintel WSL image using the locked runtime for The One OS in this checkout."""

import argparse
import hashlib
import io
import json
import sys
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SOURCE = ROOT / "source"
sys.path.insert(0, str(ROOT / "scripts/brick"))
sys.path.insert(0, str(HERE))
import runtime
from catalogue import original, shipped as catalogue


def shipped():
    return catalogue(windows=True)


def normalized(path):
    return path.read_bytes().replace(b"\r\n", b"\n")


def package_sources():
    # An unrelated desktop app, checkout, or USB can never supply guest code.
    build = SOURCE / "build software"
    paths = [
        build / "brick/brick.py",
        build / "python/python.py",
        build / "python/tools.json",
    ]
    assets = {path: runtime.OS + "build/" + path.relative_to(build).as_posix() for path in paths}
    assets[SOURCE / "settings/runtime paths.json"] = runtime.OS + "settings/runtime paths.json"
    for path in sorted((HERE / "guest").glob("*.py")):
        assets[path] = runtime.OS + "build/lintel/" + path.name
    if any(path.is_symlink() for path in assets):
        raise ValueError("Unexpected linked source")
    return assets


class Image:
    def __init__(self, archive):
        self.archive = archive
        self.entries = set()
        self.hashes = {}

    def add(self, name, data=b"", *, mode=0o644, uid=0, kind=tarfile.REGTYPE, link=""):
        name = name.strip("/")
        if not name or name in self.entries or ".." in name.split("/"):
            raise ValueError(f"Invalid image path {name}")
        parent = name.rpartition("/")[0]
        if parent and parent not in self.entries:
            self.folder(parent)
        entry = tarfile.TarInfo(name)
        entry.uid = entry.gid = uid
        entry.mode = mode
        entry.type = kind
        entry.linkname = link
        if isinstance(data, str):
            data = data.encode()
        entry.size = len(data)
        self.archive.addfile(entry, io.BytesIO(data))
        self.entries.add(name)
        if kind == tarfile.REGTYPE:
            self.hashes[name] = hashlib.sha256(data).hexdigest()

    def folder(self, name, uid=0, mode=0o755):
        self.add(name, uid=uid, mode=mode, kind=tarfile.DIRTYPE)

    def install(self, boot, name, seed):
        version, release, dependencies = runtime.checked(seed)
        # The outer WSL plumbing stays outside the filesystem seen by Brick.
        for directory in ("dev", "proc", "sys", "tmp", "run", "root", "mnt"):
            self.folder(directory)
        passwd = "root:x:0:0:root:/root:/bin/lintel\nlintel:x:1000:1000:Lintel:/os/master:/bin/lintel\n"
        groups = "root:x:0:\nlintel:x:1000:\n"
        self.add("etc/passwd", passwd)
        self.add("etc/group", groups)
        self.add("etc/shells", "/bin/lintel\n")
        self.add("etc/fstab")
        self.add("etc/os-release", f'NAME="The One OS"\nID=t1os\nVERSION_ID="{version}"\n')
        self.add(
            "etc/wsl.conf",
            """[automount]
enabled=false
mountFsTab=false
[interop]
enabled=false
appendWindowsPath=false
[user]
default=lintel
[boot]
systemd=false
""",
        )
        self.add(
            "etc/wsl-distribution.conf",
            f"""[oobe]
defaultName={name}
defaultUid=1000
[shortcut]
enabled=false
[windowsterminal]
enabled=false
""",
        )
        self.add("bin/lintel", boot.read_bytes(), mode=0o755)
        self.add("bin/mount", kind=tarfile.LNKTYPE, link="bin/lintel", mode=0o755)
        self.add("bin/sh", kind=tarfile.SYMTYPE, link="/bin/lintel", mode=0o777)
        self.add("sbin/mount.drvfs", kind=tarfile.SYMTYPE, link="/init", mode=0o777)
        self.folder("os", mode=0o1777)
        for directory in (
            "boot",
            ".ephemeral/volumes",
            "the one/drivers/processes",
            "the one/drivers/state",
            "the one/drivers/nodes",
            "the one/logs",
        ):
            self.folder("os/" + directory)
        for directory in (
            "master",
            "master/development",
            "software",
            ".rubbish",
            ".remainder",
            ".ephemeral/tmp",
            ".ephemeral/lintel",
        ):
            self.folder("os/" + directory, uid=1000, mode=0o700)
        for node in ("tty", "null", "zero", "random", "urandom"):
            self.add("os/dev/" + node)
        self.add("os/etc/resolv.conf")
        self.add("os/etc/passwd", passwd.replace("/os/master", "/master"))
        self.add("os/etc/group", groups)
        self.add("os/etc/hosts", "127.0.0.1 localhost\n::1 localhost\n")
        self.add("os/etc/nsswitch.conf", "hosts: files dns\n")
        for relative, (data, mode) in sorted(dependencies.items()):
            self.add(runtime.OS + relative, data, mode=mode)
        for source, dest in package_sources().items():
            self.add(dest, normalized(source))
        self.add("os/the one/settings/t1osversion.txt", version + "\n")
        self.add("os/the one/build/lintel/directives.json", json.dumps(original(), ensure_ascii=False))
        self.add(
            "os/the one/build/lintel/release.json",
            json.dumps(
                {
                    "format": 1,
                    "name": name,
                    "version": version,
                    "python": release,
                    "catalogue": shipped().digest,
                    "engine": hashlib.sha256(normalized(SOURCE / "build software/brick/brick.py")).hexdigest(),
                    "files": self.hashes,
                },
                sort_keys=True,
            ),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--name", default="Lintel")
    parser.add_argument("--seed", type=Path, help="verified LintelSetup extraction for a clean Git checkout")
    args = parser.parse_args()
    target = args.directory / "lintel.tar"
    with tarfile.open(target, "w", format=tarfile.PAX_FORMAT) as archive:
        Image(archive).install(args.directory / "boot", args.name, args.seed)
    print(f"{target} · {target.stat().st_size:,} bytes · {len(shipped().specs)} directives")
