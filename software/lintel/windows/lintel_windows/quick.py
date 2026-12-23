"""A warm --local client avoids importing the installer, drive and worker stacks."""

import os
import sys


def eligible(args):
    if args == ["tier"]:
        return True
    offset = 2 if args[:1] == ["--cd"] else 1 if args[:1] == ["--here"] else 0
    return args[offset : offset + 1] in (["execute"], ["--json"])


def start():
    args = sys.argv[1:]
    if (
        args[:1] == ["--local"]
        and eligible(args[1:])
        and not any(k.startswith("LINTEL_") for k in os.environ)
    ):
        try:
            status = connect(args[1:])
            if status is None:
                from .resident import request

                status = request(args=args[1:])
        except (OSError, ValueError, KeyboardInterrupt) as exc:
            print("lintel: connection interrupted, check the receipt before retrying.", exc, file=sys.stderr)
            return 125
        if status is not None:
            return status
    from .cli import main

    return main()


def connect(args):
    import ctypes as c
    from .peer import address, k, verify

    import json

    frame = json.dumps([None, os.getcwd(), args], ensure_ascii=False).encode()
    if len(frame) > 120 * 1024:
        return None
    k.CreateFileW.restype = c.c_void_p
    h = k.CreateFileW(c.c_wchar_p(address()), 0xC0000000, 0, None, 3, 0x110000, None)
    if h == c.c_void_p(-1).value:
        if c.get_last_error() in (2, 231):
            return None
        raise c.WinError(c.get_last_error())
    handle = c.c_void_p(h)
    try:

        class Peer:
            def fileno(self):
                return h

        verify(Peer())
        mode, count = c.c_uint(2), c.c_uint()
        if not k.SetNamedPipeHandleState(handle, c.byref(mode), None, None):
            raise c.WinError(c.get_last_error())
        if not k.WriteFile(handle, frame, len(frame), c.byref(count), None) or count.value != len(frame):
            raise c.WinError(c.get_last_error())
        response, block = bytearray(), c.create_string_buffer(65536)
        while True:
            ok = k.ReadFile(handle, block, len(block), c.byref(count), None)
            if not ok and c.get_last_error() != 234:
                raise c.WinError(c.get_last_error())
            response.extend(block.raw[: count.value])
            if len(response) > 48 * 1024 * 1024:
                raise ValueError("Response too large")
            if ok:
                break
    finally:
        k.CloseHandle(handle)
    if response == b"remap":
        return None
    status, out, errors = json.loads(response)
    sys.stdout.buffer.write(out.encode())
    sys.stderr.buffer.write(errors.encode())
    return status
