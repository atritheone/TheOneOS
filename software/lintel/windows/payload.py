"""Build a deterministic ZIP of exactly the files LintelSetup may install."""

import hashlib
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent


def main(target, fonts):
    files = [
        target / "lintel.exe",
        target / "lintel.tar",
        HERE / "profile.json",
        HERE / "refresh.py",
        HERE / "FiraCode-OFL.txt",
        fonts / "FiraCode-Regular.ttf",
        fonts / "FiraCode-Bold.ttf",
        fonts / "FiraCode-SemiBold.ttf",
        ROOT / "scripts/brick/client.py",
        HERE.parent / "README.md",
        HERE.parent / "NOTICES.md",
        ROOT / "LICENCE.md",
    ]
    assets = {f.name: f for f in files}
    assets["OneOS.png"] = ROOT / "flash/T1OS Logo - White Transparent.png"
    with zipfile.ZipFile(target / "payload.zip", "w", compression=zipfile.ZIP_DEFLATED) as out:
        sums = {}
        for name, path in assets.items():
            data = path.read_bytes()
            if path.suffix in (".py", ".md", ".txt", ".json"):
                data = data.replace(b"\r\n", b"\n")
            sums[name] = hashlib.sha256(data).hexdigest()
            out.writestr(zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED)
        out.writestr(zipfile.ZipInfo("sha256.json"), json.dumps(sums, sort_keys=True))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
