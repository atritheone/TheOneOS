"""A local, same-logon command worker. Always exchange bytes, never pickle."""

import _winapi
import ctypes as c
from .quick import address, verify
import json
import os
import subprocess
import sys
import threading
import time
from multiprocessing.connection import PipeClient, PipeListener

from .storage import SYSTEM, k


class LocalPipe(PipeListener):
    def _new_handle(self, first=False):
        flags = _winapi.PIPE_ACCESS_DUPLEX | _winapi.FILE_FLAG_OVERLAPPED
        if first:
            flags |= _winapi.FILE_FLAG_FIRST_PIPE_INSTANCE
        # PIPE_REJECT_REMOTE_CLIENTS
        # Restrict access to the current logon SID before making the pipe visible.
        adv = c.WinDLL("advapi32", use_last_error=True)
        token, text, descriptor = c.c_void_p(), c.c_wchar_p(), c.c_void_p()

        class Attributes(c.Structure):
            _fields_ = [("size", c.c_uint), ("security", c.c_void_p), ("inherit", c.c_int)]

        try:
            if not adv.OpenProcessToken(c.c_void_p(-1), 8, c.byref(token)):
                raise c.WinError(c.get_last_error())
            groups, needed = c.create_string_buffer(4096), c.c_uint()
            if not adv.GetTokenInformation(token, 28, groups, len(groups), c.byref(needed)):
                raise c.WinError(c.get_last_error())
            if c.c_uint.from_buffer(groups).value != 1:
                raise PermissionError("Windows logon SID unavailable")
            sid = c.c_void_p.from_buffer(groups, 8)
            if not adv.ConvertSidToStringSidW(sid, c.byref(text)):
                raise c.WinError(c.get_last_error())
            acl = c.c_wchar_p(f"D:P(A;;GA;;;{text.value})")
            if not adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                acl, 1, c.byref(descriptor), None
            ):
                raise c.WinError(c.get_last_error())
            attrs = Attributes(c.sizeof(Attributes), descriptor, 0)
            k.CreateNamedPipeW.restype = c.c_void_p
            pipe = k.CreateNamedPipeW(
                c.c_wchar_p(self._address), flags, 0x0E, 8, 65536, 65536, 0, c.byref(attrs)
            )
            if pipe == c.c_void_p(-1).value:
                raise c.WinError(c.get_last_error())
            return pipe
        finally:
            if descriptor:
                k.LocalFree(descriptor)
            if text:
                k.LocalFree(text)
            if token:
                k.CloseHandle(token)


def background():
    import contextlib
    import io
    from .quick import execute
    from .files import language
    from .quick import eligible

    if any(k.startswith("LINTEL_") for k in os.environ):
        return 125
    pipe = address()
    try:
        listener = LocalPipe(pipe)
    except PermissionError:
        return 0
    lang = language()
    try:
        while True:
            timer = threading.Timer(300, stop)
            timer.daemon = True
            timer.start()
            try:
                conn = listener.accept()
            finally:
                timer.cancel()
            with conn:
                try:
                    verify(conn, server=True)
                    if not conn.poll(3):
                        continue
                    data = conn.recv_bytes(128 * 1024)
                    if data == b"shutdown":
                        conn.send_bytes(b"ok")
                        break
                    _, cwd, args = json.loads(data)
                    if (
                        not isinstance(args, list)
                        or not all(type(s) is str for s in args)
                        or not eligible(args)
                    ):
                        conn.send_bytes(b"remap")
                        continue
                    out, err = io.StringIO(), io.StringIO()
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                        try:
                            status = execute(["--local", *args], cwd, lang)
                        except Exception as exc:
                            print("lintel:", str(exc), file=err)
                            status = 125
                    conn.send_bytes(
                        json.dumps([status, out.getvalue(), err.getvalue()], ensure_ascii=False).encode()
                    )
                except (ValueError, OSError, EOFError, TypeError):
                    continue
    finally:
        listener.close()
    return 0


def stop():
    request()
    return 0


def request(volumes=None, args=None):
    pipe = address()
    try:
        conn = PipeClient(pipe)
    except FileNotFoundError:
        if args is None:
            return
        proc = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                os.path.abspath(sys.argv[0]),
                "--resident-worker",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
            cwd=SYSTEM,
        )
        deadline = time.monotonic() + 3
        while True:
            try:
                conn = PipeClient(pipe)
                break
            except FileNotFoundError:
                if proc.poll() is not None or time.monotonic() >= deadline:
                    return None
                time.sleep(0.005)
    with conn:
        verify(conn)
        if args is None:
            conn.send_bytes(b"shutdown")
            conn.poll(2)
            return
        frame = json.dumps([volumes, os.getcwd(), args], ensure_ascii=False).encode()
        if len(frame) > 120 * 1024:
            raise ValueError("Command too long")
        conn.send_bytes(frame)
        try:
            data = conn.recv_bytes(48 * 1024 * 1024)
        except EOFError:
            raise OSError("Worker disconnected. Check the last receipt before retrying.") from None
    if data == b"remap":
        return None
    status, output, errors = json.loads(data)
    sys.stdout.buffer.write(output.encode())
    sys.stderr.buffer.write(errors.encode())
    return status
