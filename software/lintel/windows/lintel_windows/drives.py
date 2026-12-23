"""Discover Windows volumes, pin identities, and select the guest overlay."""

import ctypes as c
import re
from ctypes import wintypes as w
from pathlib import Path

k = c.WinDLL("kernel32", use_last_error=True)
k.CreateFileW.restype = w.HANDLE
k.CreateFileW.argtypes = [
    w.LPCWSTR,
    w.DWORD,
    w.DWORD,
    c.c_void_p,
    w.DWORD,
    w.DWORD,
    w.HANDLE,
]
k.CloseHandle.argtypes = [w.HANDLE]
BAD = w.HANDLE(-1).value
k.SetErrorMode(1 | 0x8000)
buf = c.create_unicode_buffer(32768)
if not 0 < k.GetSystemDirectoryW(buf, len(buf)) < len(buf):
    raise c.WinError(c.get_last_error())
SYSTEM = Path(buf.value)
WSL = str(SYSTEM / "wsl.exe")


def guid(root):
    vol = c.create_unicode_buffer(128)
    if k.GetVolumeNameForVolumeMountPointW(str(root), vol, len(vol)):
        match = re.search(r"\{([a-f0-9A-F-]{36})\}", vol.value)
        if match:
            return match[1]


def usb(root, label):
    if not label.upper().startswith("T1OS"):
        return False
    try:
        for sub in (
            "the one",
            "the one/settings",
            "master",
            "software",
            "the one/settings/hardware-root.marker",
        ):
            p = root / sub
            if p.lstat().st_file_attributes & 1024 or p.is_dir() == sub.endswith(
                ".marker"
            ):
                return False
        with p.open("rb") as f:
            return f.read(65).rstrip(b"\r\n") == b"T1OS hardware root filesystem"
    except OSError:
        return False


def writable(path):
    handle = k.CreateFileW(str(path), 6, 7, None, 3, 0x02200000, None)
    if handle == BAD:
        return False
    k.CloseHandle(handle)
    return True


def discover(args):
    mode = args.pop(0) if args and args[0] in ("--local", "--usb") else "auto"
    target = None
    if mode == "--usb" and args and re.fullmatch("[a-zA-Z]:", args[0]):
        target = args.pop(0)[0].upper()
    system = SYSTEM.drive[0].upper()
    seen, volumes = set(), []
    mask = k.GetLogicalDrives()
    for letter in [system] + [
        chr(65 + i) for i in range(26) if mask & (1 << i) and chr(65 + i) != system
    ]:
        root = Path(letter + ":\\")
        kind = k.GetDriveTypeW(str(root))
        if kind not in (2, 3, 5):
            continue
        label, fs, flags = (
            c.create_unicode_buffer(261),
            c.create_unicode_buffer(64),
            w.DWORD(),
        )
        uid = guid(root)
        if (
            not uid
            or uid in seen
            or not k.GetVolumeInformationW(
                str(root), label, len(label), None, None, c.byref(flags), fs, len(fs)
            )
        ):
            continue
        seen.add(uid)
        role = "W" if letter == system else "D"
        readonly = bool(flags.value & 0x80000)
        overlay = False
        if role == "D" and usb(root, label.value):
            if mode == "--local" or (target and target != letter):
                continue
            role = "T"
            overlay = readonly or not writable(root / "master")
        entry = (
            letter
            + role
            + ("R" if kind == 2 else "F")
            + ("O" if overlay else "R" if readonly else "W")
        )
        volumes.append((entry + uid, label.value, fs.value))
    if not volumes or volumes[0][0][1] != "W":
        raise ValueError("The Windows system volume is unavailable.")
    count = sum(v[0][1] == "T" for v in volumes)
    if count > 1:
        raise ValueError(
            "Multiple drives contain The One OS. Choose --usb D: or --local."
        )
    if mode == "--usb" and not count:
        raise ValueError(
            "No matching USB drive containing The One OS. Reconnect it or choose --local."
        )
    return volumes
