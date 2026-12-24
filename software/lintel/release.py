"""Check that the Windows installer matches this checkout without running it."""

import ast
import hashlib
import json
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "scripts/brick"))
from catalogue import shipped, original


def digest(data):
    return hashlib.sha256(data).hexdigest()


def inspect(path):
    if path.with_suffix(".pyz.sha256").read_text().split()[0] != digest(path.read_bytes()):
        raise ValueError("Installer digest mismatch")
    with zipfile.ZipFile(path) as z:
        exe = path.with_suffix(".exe")
        if exe.read_bytes() != z.read("launcher.bin") + b"#!python.exe -I -B\n" + path.read_bytes():
            raise ValueError("Executable and archive disagree")
        manifest = json.loads(z.read("manifest.json"))
        if sorted(z.namelist()) != sorted([*manifest, "manifest.json"]):
            raise ValueError("Unexpected installer entries")
        for name, sha in manifest.items():
            data = z.read(name)
            if digest(data) != sha:
                raise ValueError("Corrupt payload " + name)
            if name.endswith(".py") and name != "app/windows_brick.py":
                tree = ast.parse(data)
                for node in ast.walk(tree):
                    if (
                        isinstance(node, ast.Constant)
                        and isinstance(node.value, str)
                        and any(
                            part in node.value.lower()
                            for part in ("wsl.exe", "wslapi", "--distribution", "/bin/lintel", "drvfs")
                        )
                    ):
                        raise ValueError("Unexpected dependency " + name)
        for p in (HERE / "windows/lintel_windows").glob("*.py"):
            if z.read("app/lintel_windows/" + p.name) != p.read_bytes():
                raise ValueError("Rebuild after changing " + p.name)
        for p in (HERE / "assets").iterdir():
            if z.read("assets/" + p.name) != p.read_bytes():
                raise ValueError(p.name)
        for key, source in {
            "app/lintel_windows/codex.py": HERE / "codex.py",
            "app/lintel_windows/skills/lintel/SKILL.md": HERE / "skills/lintel/SKILL.md",
            "__main__.py": HERE / "setup.py",
            "profile.json": HERE / "windows/profile.json",
            "app/windows_brick.py": ROOT / "source/build software/brick/brick.py",
            "app/GODDESS/calculation.py": ROOT / "source/build software/GODDESS/calculation.py",
            "client.py": ROOT / "scripts/brick/client.py",
        }.items():
            if z.read(key) != source.read_bytes().replace(b"\r\n", b"\n"):
                raise ValueError("Rebuild after changing " + key)
        lock = json.loads((HERE / "native.json").read_bytes())
        for name, sha in lock["wheels"].items():
            if manifest["wheels/" + name] != sha:
                raise ValueError(name)
        info = json.loads(z.read("app/lintel_windows/release.json"))
        if (
            info["engine"] != manifest["app/windows_brick.py"]
            or info["version"] != lock["version"]
            or info["catalogue"] != shipped(windows=True).digest
            or json.loads(z.read("app/lintel_windows/directives.json")) != json.loads(json.dumps(original()))
        ):
            raise ValueError("Brick catalogue or version mismatch")
        print("Verified", len(manifest), "payload files and", len(shipped(windows=True).specs), "directives")


if __name__ == "__main__":
    inspect(HERE / "LintelSetup.pyz")
