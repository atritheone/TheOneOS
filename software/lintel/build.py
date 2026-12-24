"""Build the offline Lintel installer with Windows Python alone."""

import argparse
import hashlib
import io
import json
import sys
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "scripts/brick"))
from catalogue import original, shipped


def digest(data):
    return hashlib.sha256(data).hexdigest()


def build(cache, target, offline):
    cache.mkdir(parents=True, exist_ok=True)
    lock = json.loads((HERE / "native.json").read_bytes())
    files = {}
    for name, expected in lock["wheels"].items():
        wheel = cache / name
        if not wheel.exists() and not offline:
            project, version = name.split("-")[:2]
            with urllib.request.urlopen(
                f"https://pypi.org/pypi/{project}/{version}/json", timeout=30
            ) as source:
                url = next(entry["url"] for entry in json.load(source)["urls"] if entry["filename"] == name)
            with urllib.request.urlopen(url, timeout=90) as source:
                data = source.read()
            if digest(data) != expected:
                raise ValueError(name)
            wheel.write_bytes(data)
        data = wheel.read_bytes()
        if digest(data) != expected:
            raise ValueError("Incorrect wheel digest " + name)
        files["wheels/" + name] = data
        if name.startswith("pip-"):
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                files["launcher.bin"] = archive.read("pip/_vendor/distlib/t64.exe")
    for p in sorted((HERE / "assets").iterdir()):
        files["assets/" + p.name] = p.read_bytes()
    for p in sorted((HERE / "windows/lintel_windows").glob("*.py")):
        files["app/lintel_windows/" + p.name] = p.read_bytes()
    for key, src in {
        "app/lintel_windows/codex.py": HERE / "codex.py",
        "app/lintel_windows/skills/lintel/SKILL.md": HERE / "skills/lintel/SKILL.md",
        "app/windows_brick.py": ROOT / "source/build software/brick/brick.py",
        "app/GODDESS/calculation.py": ROOT / "source/build software/GODDESS/calculation.py",
        "client.py": ROOT / "scripts/brick/client.py",
        "profile.json": HERE / "windows/profile.json",
        "__main__.py": HERE / "setup.py",
    }.items():
        files[key] = src.read_bytes().replace(b"\r\n", b"\n")
    files["app/version.txt"] = lock["version"].encode() + b"\n"
    files["app/lintel_windows/directives.json"] = json.dumps(original(), ensure_ascii=False).encode()
    engine = digest(files["app/windows_brick.py"])
    files["app/lintel_windows/__init__.py"] = f'DISTRO = "LintelNative"\nENGINE = "{engine}"\n'.encode()
    files["app/lintel_windows/release.json"] = json.dumps(
        dict(name="Lintel", version=lock["version"], engine=engine, catalogue=shipped(windows=True).digest)
    ).encode()
    files["manifest.json"] = json.dumps({k: digest(v) for k, v in files.items()}, sort_keys=True).encode()
    with zipfile.ZipFile(target, "w") as archive:
        for key, value in sorted(files.items()):
            archive.writestr(zipfile.ZipInfo(key), value, compress_type=zipfile.ZIP_DEFLATED)
    checksum = digest(target.read_bytes())
    target.with_suffix(".pyz.sha256").write_text(checksum + "  " + target.name + "\n")
    # The optional stock console stub resolves python.exe on the destination.
    # The .pyz also supports explicit interpreter selection without a PATH entry.
    exe = target.with_suffix(".exe")
    exe.write_bytes(files["launcher.bin"] + b"#!python.exe -I -B\n" + target.read_bytes())
    exe_sha = digest(exe.read_bytes())
    exe.with_suffix(".exe.sha256").write_text(exe_sha + "  " + exe.name + "\n")
    target.with_suffix(".json").write_text(
        json.dumps(
            dict(
                runtime="windows-native",
                installer=checksum,
                executable=exe_sha,
                inputs=json.loads(files["manifest.json"]),
            ),
            indent=2,
        )
    )
    print(target, checksum)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache", type=Path, default=ROOT / "environment/software/lintel/native-wheels")
    parser.add_argument("--output", type=Path, default=HERE / "LintelSetup.pyz")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    build(args.cache, args.output, args.offline)
