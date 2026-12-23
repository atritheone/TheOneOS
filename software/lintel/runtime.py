"""Locked binary inputs shared by a full workspace for The One OS and a Git-only build."""

import hashlib
import json
import tarfile
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SOURCE = ROOT / "source"
OS = "os/the one/"
PYTHON = "software/python/manifest.json"
CA = "settings/network/cacerts.pem"
IMAGE = "catalogue/image/"
ZONES = "resources/zoneinfo/"
FONTS = ("FiraCode-Regular.ttf", "FiraCode-Bold.ttf", "FiraCode-SemiBold.ttf")


# The transitive Linux library dependencies of CPython, its extensions,
# Pillow, patchelf and python-command. Desktop and audio stacks stay on T1OS.
LIBRARIES = {
    "ld-linux-x86-64.so.2",
    "libbz2.so.1.0",
    "libc.so.6",
    "libcrypto.so.3",
    "libffi.so.8",
    "libgcc_s.so.1",
    "liblzma.so.5",
    "libm.so.6",
    "libsqlite3.so.0",
    "libssl.so.3",
    "libstdc++.so.6",
    "libz.so.1",
    "libzstd.so.1",
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def tools():
    document = json.loads((SOURCE / "build software/python/tools.json").read_bytes())
    for key, row in document.items():
        if key != "format":
            folder = "software/system/" if key == "patchelf" else "build/python/"
            yield folder + row["filename"], row, 0o644 if key == "pip" else 0o755


def python_files(manifest):
    for area in ("catalogue", "software"):
        for row in manifest[area]["files"]:
            name = row["path"]
            if area == "catalogue" and name not in LIBRARIES:
                continue
            if "__pycache__" in name or name.endswith(".pyc") or name.startswith("bin/python3."):
                continue
            yield area + "/python/" + name, row, int(row["install_mode"], 8)


def workspace():
    raw = (SOURCE / PYTHON).read_bytes()
    yield PYTHON, raw, 0o644
    for path, _, mode in python_files(json.loads(raw)):
        yield path, (SOURCE / path).read_bytes(), mode
    for path, _, mode in tools():
        yield path, (SOURCE / path.replace("build/", "build software/")).read_bytes(), mode
    yield CA, (SOURCE / CA).read_bytes(), 0o644
    for prefix, root in ((IMAGE, SOURCE / IMAGE), (ZONES, SOURCE / "software/chromium/resources/zoneinfo")):
        for path in sorted(root.rglob("*")):
            if path.is_file() and not path.is_symlink() and "__pycache__" not in path.parts:
                data = path.read_bytes()
                if prefix == IMAGE or data.startswith(b"TZif"):
                    yield prefix + path.relative_to(root).as_posix(), data, 0o644


def bundled(archive):
    # Never extract a tar path on Windows or import a previous copy of Brick.
    allowed = {PYTHON, CA, *(path for path, _, _ in tools())}
    prefixes = ("software/python/", "catalogue/python/", IMAGE, ZONES)
    with tarfile.open(archive, "r:") as source:
        for member in source:
            if not member.isfile() or not member.name.startswith(OS):
                continue
            path = member.name[len(OS) :]
            if path in allowed or path.startswith(prefixes):
                yield path, source.extractfile(member).read(), member.mode


def inventory(files, fonts):
    data = {}
    for name, contents, mode in files:
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts or name != str(path) or name in data:
            raise ValueError("Invalid runtime file " + name)
        data[name] = (contents, mode)
    lock = json.loads((SOURCE / "python/locks/release.json").read_bytes())
    manifest = json.loads(data[PYTHON][0])
    if (
        digest(data[PYTHON][0]) != lock["outputs"]["manifest_sha256"]
        or manifest["state"] != "verified"
        or manifest["release"] != lock["release"]
    ):
        raise ValueError("Stage the canonical Python release for The One OS before building Lintel")
    if {name.split("/")[-1] for name in data if name.startswith("catalogue/python/")} != LIBRARIES:
        raise ValueError("Unexpected native Python catalogue")
    for name, row, mode in (*python_files(manifest), *tools()):
        contents, actual = data[name]
        if len(contents) != row["size"] or digest(contents) != row["sha256"] or mode != actual:
            raise ValueError("Unexpected runtime file " + name)
    if (
        b"PRIVATE KEY" in data[CA][0]
        or not any(key.startswith(IMAGE) for key in data)
        or not any(key.startswith(ZONES) for key in data)
    ):
        raise ValueError("Incomplete or unsafe runtime for The One OS")
    rows = [(name, mode, digest(contents)) for name, (contents, mode) in sorted(data.items())]
    return data, {
        "python": manifest["release"],
        "files": len(rows),
        "sha256": digest(json.dumps(rows, separators=(",", ":")).encode()),
        "fonts": {name: digest((fonts / name).read_bytes()) for name in FONTS},
    }


def checked(seed=None):
    lock = json.loads((HERE / "runtime.json").read_bytes())
    fonts = seed or ROOT / "resource/fonts/Fira_Code_v6.2/ttf"
    files = bundled(seed / "lintel.tar") if seed else workspace()
    data, identity = inventory(files, fonts)
    if identity != lock["runtime"]:
        raise ValueError("The installer dependencies do not match software/lintel/runtime.json")
    return lock["one_os"], identity["python"], data
