"""Pin the installed console command to this PC's interpreter, offline."""

import pathlib
import sys
import zipfile


def bind():
    if (
        sys.implementation.name != "cpython"
        or sys.maxsize < 2**32
        or sys.version_info < (3, 13)
        or not sys.flags.isolated
    ):
        raise ValueError("Lintel needs 64-bit Windows CPython 3.13 or newer.")
    # Probe required modules before setup imports or upgrades a distribution.
    import importlib
    for module in ("windows_brick", "lintel_windows.resident", "lintel_windows.providers"):
        importlib.import_module(module)
    path = pathlib.Path(sys.argv[0]).absolute()
    if path.name.lower() != "lintel.exe" or path.parent.name[:7] != "Lintel-":
        raise ValueError("Run the installer to select the Windows Python interpreter.")
    with zipfile.ZipFile(path) as archive:
        offset = min(entry.header_offset for entry in archive.infolist())
    raw = path.read_bytes()
    at = raw.rfind(b"#!", 0, offset)
    if at < 0 or not raw[at:offset].endswith(b" -I -S\n"):
        raise ValueError("Invalid console wrapper")
    exe = pathlib.Path(sys.executable)
    if not exe.is_file() or exe.name.casefold() != "python.exe":
        raise ValueError("Select an installed Windows python.exe using LINTEL_PYTHON.")
    line = f'#!"{exe}" -I -S\n'.encode()
    if raw[at:offset] != line:
        path.write_bytes(raw[:at] + line + raw[offset:])
    return 0
