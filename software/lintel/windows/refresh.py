"""Update only Lintel-owned system files. Run outside the guest chroot by LintelSetup."""

import errno
import hashlib
import json
import os
import shutil
import stat
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

RELEASE = "os/the one/build/lintel/release.json"
ALLOWED = (
    "os/the one/build/",
    "os/the one/resources/",
    "os/the one/software/",
    "os/the one/catalogue/",
    "os/the one/settings/",
)


def destination(name):
    path = PurePosixPath(name)
    if (
        path.is_absolute()
        or ".." in path.parts
        or str(path) != name
        or not (name.startswith(ALLOWED) or name == "bin/lintel")
    ):
        raise ValueError("Unexpected system path " + name)
    return Path("/") / path


def retire_unused(current, release, folder):
    # Only unmodified, root-owned app code and native libraries from our
    # previous receipt are eligible. Files edited or added by a user survive.
    for name in current["files"].keys() - release["files"].keys():
        if not (
            name.startswith("os/the one/build/")
            and name.endswith(".py")
            or name.startswith("os/the one/catalogue/python/")
        ):
            continue
        live = destination(name)
        if live.resolve(strict=False) != live or not live.is_file():
            continue
        if live.stat().st_uid or live.parent.stat().st_uid:
            continue
        with live.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != current["files"][name]:
                continue
        os.replace(live, folder / ("retired-" + hashlib.sha256(name.encode()).hexdigest()))

    # Releases before the single-file shell installed a private package.
    # Never remove additions, modified files, links or other build folders.
    retired = destination("os/the one/build/brickcore")
    if (
        any(name.startswith("os/the one/build/brickcore/") for name in current["files"])
        and retired.resolve(strict=False) == retired
        and retired.is_dir()
        and retired.stat().st_uid == 0
    ):
        try:
            retired.rmdir()
        except OSError as error:
            if error.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                raise


def refresh(distro, digest):
    current = json.loads(destination(RELEASE).read_bytes())
    if os.getuid() or current.get("name") != distro or current.get("format") != 1:
        raise ValueError("This is not the selected Lintel installation")
    # Stage and authenticate the entire Windows stream before changing files.
    with tempfile.TemporaryDirectory(dir="/root", prefix="update-") as working:
        folder = Path(working)
        image = folder / "image.tar"
        with image.open("xb") as out:
            shutil.copyfileobj(sys.stdin.buffer, out, 1024 * 1024)
        with image.open("rb") as data:
            if hashlib.file_digest(data, "sha256").hexdigest() != digest:
                raise ValueError("Incomplete Lintel update")
        with tarfile.open(image, mode="r:") as archive:
            release = json.load(archive.extractfile(RELEASE))
            if release["name"] != distro or release["format"] != 1 or release["python"] != current["python"]:
                raise ValueError("Incompatible Lintel image")
            updates = []
            for entry in archive:
                name = entry.name
                if not entry.isfile() or not (name.startswith(ALLOWED) or name == "bin/lintel"):
                    continue
                live = destination(name)
                live.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
                if live.resolve(strict=False) != live or live.parent.stat().st_uid:
                    raise ValueError("Unsafe installation path")
                if name != RELEASE:
                    expected = release["files"].get(
                        name, hashlib.sha256(b"").hexdigest() if entry.size == 0 else None
                    )
                    if live.is_file():
                        with live.open("rb") as old:
                            if (
                                hashlib.file_digest(old, "sha256").hexdigest() == expected
                                and stat.S_IMODE(live.stat().st_mode) == entry.mode
                            ):
                                continue
                staged = folder / str(len(updates))
                with staged.open("xb") as out:
                    shutil.copyfileobj(archive.extractfile(entry), out)
                    out.flush()
                    os.fsync(out.fileno())
                staged.chmod(entry.mode & 0o755)
                if name != RELEASE and hashlib.sha256(staged.read_bytes()).hexdigest() != expected:
                    raise ValueError("Image hash mismatch for " + name)
                updates.append((staged, live))
            # Publish atomically per file, with the release marker last. A
            # retry after power loss repairs only missing or mismatched files.
            for staged, live in sorted(updates, key=lambda pair: pair[1] == destination(RELEASE)):
                if live == destination(RELEASE):
                    retire_unused(current, release, folder)
                os.replace(staged, live)
                if live == Path("/bin/lintel"):
                    os.link(live, folder / "mount")
                    os.replace(folder / "mount", "/bin/mount")
        print(f"Updated {len(updates)} Lintel system files")


refresh(sys.argv[1], sys.argv[2])
