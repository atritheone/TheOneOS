"""Package a Python console script using pip's standard distlib Windows stub."""

import hashlib
import io
import sys
import zipfile
from pathlib import Path


def build(output, name):
    from importlib.metadata import distribution

    from pip._vendor import distlib

    license_file = next(
        f for f in distribution("pip").files if str(f).endswith("distlib/LICENSE.txt")
    )
    stub = Path(distlib.__file__).with_name("t64.exe").read_bytes()
    here = Path(__file__).resolve().parent
    files = {
        f"lintel_windows/{p.name}": p.read_bytes().replace(b"\r\n", b"\n")
        for p in sorted((here / "lintel_windows").glob("*.py"))
    }
    files["licenses/distlib.txt"] = license_file.read_binary()
    files["lintel_windows/__init__.py"] = f"DISTRO = {name!r}\n".encode()
    files["windows_brick.py"] = (
        (here.parents[2] / "source/build software/brick/brick.py")
        .read_bytes()
        .replace(b"\r\n", b"\n")
    )
    files["lintel_windows/__init__.py"] += (
        f"ENGINE = {hashlib.sha256(files['windows_brick.py']).hexdigest()!r}\n".encode()
    )
    files["__main__.py"] = (
        b"from lintel_windows.quick import start\nraise SystemExit(start())\n"
    )
    with io.BytesIO() as buf:
        with zipfile.ZipFile(buf, "w") as z:
            for key, data in files.items():
                z.writestr(
                    zipfile.ZipInfo(key), data, compress_type=zipfile.ZIP_DEFLATED
                )
        # Installer payloads must never record a developer's personal Python path.
        interpreter = "python.exe" if name == "Lintel" else sys.executable
        output.write_bytes(stub + f'#!"{interpreter}" -I -S\n'.encode() + buf.getvalue())


if __name__ == "__main__":
    build(Path(sys.argv[1]), sys.argv[2])
