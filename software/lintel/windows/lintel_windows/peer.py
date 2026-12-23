"""Shared logon and build identity for Windows launcher and local worker."""

import ctypes as c
import os
import sys

try:
    from _sha2 import sha256
except ImportError:
    from hashlib import sha256

from . import DISTRO, ENGINE

k = c.WinDLL("kernel32", use_last_error=True)


def identity(pid):
    adv = c.WinDLL("advapi32", use_last_error=True)
    k.OpenProcess.restype = c.c_void_p
    proc = c.c_void_p(k.OpenProcess(0x1000, 0, pid))
    if not proc:
        raise PermissionError("Cannot verify peer process")
    token = c.c_void_p()
    try:
        if not adv.OpenProcessToken(proc, 8, c.byref(token)):
            raise PermissionError("Cannot verify peer token")

        def info(kind):
            buf, size = (
                c.create_string_buffer(4 if kind in (12, 20) else 4096),
                c.c_uint(),
            )
            if not adv.GetTokenInformation(token, kind, buf, len(buf), c.byref(size)):
                raise c.WinError(c.get_last_error())
            return buf

        def sid(kind):
            buf = info(kind)
            ptr = c.c_void_p.from_buffer(buf)
            return c.string_at(ptr, adv.GetLengthSid(ptr))

        # User SID, integrity level, logon LUID, session and elevation.
        return (sid(1), sid(25), info(10).raw[8:16], info(12).raw[:4], info(20).raw[:4])
    finally:
        if token:
            k.CloseHandle(token)
        k.CloseHandle(proc)


def verify(pipe, server=False):
    get = k.GetNamedPipeClientProcessId if server else k.GetNamedPipeServerProcessId
    pid = c.c_uint()
    if not get(c.c_void_p(pipe.fileno()), c.byref(pid)) or identity(pid.value) != identity(os.getpid()):
        raise PermissionError("Windows broker identity mismatch")


def address():
    path = os.path.abspath(__file__)
    key = (
        DISTRO,
        ENGINE,
        sys.executable,
        path,
        os.stat(path).st_mtime_ns,
        identity(os.getpid()),
        os.getenv("LOCALAPPDATA"),
    )
    return r"\\.\pipe\Lintel-" + sha256(repr(key).encode()).hexdigest()[:32]
