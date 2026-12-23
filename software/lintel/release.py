"""Match the downloadable installer to the checked-out Brick and Lintel sources."""

import argparse
import hashlib
import json
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

from package import Image, normalized, package_sources, shipped

SETUP = "LintelSetup.exe"
RECORD = "LintelSetup.json"
LOGO = ROOT / "flash/T1OS Logo - White Transparent.png"


def sha256(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def bundled_files():
    return [
        HERE / "windows/profile.json",
        HERE / "windows/refresh.py",
        ROOT / "README.md",
        ROOT / "scripts/brick/client.py",
    ]


def source_hashes():
    inputs = {
        *package_sources(),
        *bundled_files(),
        *HERE.glob("*.py"),
        *HERE.glob("*.ps1"),
        *(path for path in HERE.joinpath("windows").rglob("*.*")
          if path.suffix in {".cmd", ".cpp", ".cs", ".json", ".manifest", ".ps1", ".py"}),
        HERE / "runtime.json",
        HERE / "guest/boot.c",
        ROOT / "scripts/brick/catalogue.py",
        ROOT / "source/python/locks/release.json",
        ROOT / "flash/T1OS Logo.ico",
        LOGO,
    }
    return {
        path.relative_to(ROOT).as_posix(): (
            sha256(path) if path.suffix in (".png", ".ico") else hashlib.sha256(normalized(path)).hexdigest()
        )
        for path in sorted(inputs, key=lambda p: p.as_posix())
        if path.is_file()
    }


def identity(directory):
    exe = directory / SETUP
    digest = sha256(exe)
    expected = (directory / (SETUP + ".sha256")).read_text("ascii").strip()
    if expected != digest + "  " + SETUP:
        raise ValueError("Installer SHA-256 mismatch")
    if exe.stat().st_size >= 50 * 1024 * 1024:
        raise ValueError("The installer exceeds the repository's 50 MiB download target")
    lock = json.loads((HERE / "runtime.json").read_bytes())
    return {
        "format": 1,
        "one_os": lock["one_os"],
        "python": lock["runtime"]["python"],
        "catalogue": shipped().digest,
        "directives": len(shipped().specs),
        "filename": SETUP,
        "bytes": exe.stat().st_size,
        "sha256": digest,
        "sources": source_hashes(),
    }


def inspect(directory, building):
    # Use a new, empty location. No WSL registration or profile changes.
    with tempfile.TemporaryDirectory(prefix="Lintel verification ") as folder:
        temp = Path(folder)
        extracted = temp / "package"
        subprocess.run([directory / SETUP, "--extract", extracted], check=True, timeout=120)
        for source in bundled_files():
            if (extracted / source.name).read_bytes() != normalized(source):
                raise ValueError("Incorrect bundled file " + source.name)
        if sha256(LOGO) != sha256(extracted / "OneOS.png"):
            raise ValueError("Incorrect Windows Terminal logo")
        if building:
            for name in ("lintel.tar", "lintel.exe"):
                if sha256(directory / name) != sha256(extracted / name):
                    raise ValueError("Incorrect build output " + name)
        import zipfile
        with zipfile.ZipFile(extracted / "lintel.exe") as script:
            for source in (HERE / "windows/lintel_windows").glob("*.py"):
                if script.read("lintel_windows/" + source.name) != normalized(source):
                    raise ValueError("Incorrect Windows provider " + source.name)
            if script.read("windows_brick.py") != normalized(ROOT / "source/build software/brick/brick.py"):
                raise ValueError("Windows and guest Brick sources differ")
        with tarfile.open(extracted / "lintel.tar", "r:") as image:
            boot = image.extractfile("bin/lintel").read()
            if not boot.startswith(b"\x7fELF"):
                raise ValueError("Missing WSL bootstrap")
            (temp / "boot").write_bytes(boot)
        # Rebuild the image independently from the checked-out code and only
        # the pinned binary dependencies. Compare headers, permissions, links,
        # file ordering and contents, including any unexpected extra files.
        if building and sha256(temp / "boot") != sha256(directory / "boot"):
            raise ValueError("Incorrect bootstrap")
        with tarfile.open(temp / "expected.tar", "w", format=tarfile.PAX_FORMAT) as image:
            Image(image).install(temp / "boot", "Lintel", extracted)
        if sha256(temp / "expected.tar") != sha256(extracted / "lintel.tar"):
            raise ValueError("Bundled image of The One OS differs from the checked-out sources")
        return {"launcher": sha256(extracted / "lintel.exe"), "image": sha256(extracted / "lintel.tar")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", type=Path, help="write a manifest for a freshly built installer")
    parser.add_argument("--inspect", action="store_true", help="extract and reproduce the enclosed file tree")
    args = parser.parse_args()
    directory = (args.record or HERE).resolve()
    record = directory / RECORD
    actual = identity(directory)
    if args.record:
        actual["payload"] = inspect(directory, True)
        record.write_text(json.dumps(actual, indent=2) + "\n", encoding="utf8", newline="\n")
    else:
        expected = json.loads(record.read_bytes())
        payload = expected.pop("payload")
        if actual != expected:
            changed = sorted(
                name
                for name in actual["sources"].keys() | expected["sources"].keys()
                if actual["sources"].get(name) != expected["sources"].get(name)
            )
            raise ValueError("Rebuild LintelSetup.exe. Changed inputs: " + ", ".join(changed))
        if args.inspect and inspect(directory, False) != payload:
            raise ValueError("Unexpected launcher or WSL image")
    print(f"Verified {actual['directives']} directives, {len(actual['sources'])} inputs and {SETUP}.")
    print(actual["sha256"])


if __name__ == "__main__":
    main()
