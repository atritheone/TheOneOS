"""A local, same-logon command worker. Always exchange bytes, never pickle."""

import _winapi
import ctypes as c
from .peer import address, verify
import json
import os
import subprocess
import sys
import threading
import time
from multiprocessing.connection import PipeClient, PipeListener

from . import DISTRO
from .drives import SYSTEM, k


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
            if not adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(acl, 1, c.byref(descriptor), None):
                raise c.WinError(c.get_last_error())
            attrs = Attributes(c.sizeof(Attributes), descriptor, 0)
            k.CreateNamedPipeW.restype = c.c_void_p
            pipe = k.CreateNamedPipeW(c.c_wchar_p(self._address), flags, 0x0e, 8, 65536, 65536, 0, c.byref(attrs))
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
    import windows_brick as brick
    from .broker import mapping, serve
    from .cli import launch
    from .drives import WSL, discover
    from .providers import Host

    # Obtain the mount map from Windows, never from the pipe client.
    volumes = discover(["--local"])
    cmd = [
        WSL,
        "--distribution",
        DISTRO,
        "--user",
        "root",
        "--cd",
        "/",
        "--exec",
        "/bin/lintel",
        "--volumes",
        *(item for row in volumes for item in row),
        "--",
        "@worker",
    ]
    pipe_name = address()
    listener = LocalPipe(pipe_name)
    host = Host(mapping(volumes))
    idle = threading.Event()

    def stop():
        idle.set()
        try:
            PipeClient(pipe_name).close()
        except OSError:
            pass

    try:
        with launch(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW,
        ) as worker:
            def watch():
                worker.wait()
                if not idle.is_set():
                    stop()

            threading.Thread(target=watch, daemon=True).start()
            try:
                while worker.poll() is None:
                    timer = threading.Timer(300, stop)
                    timer.daemon = True
                    timer.start()
                    try:
                        conn = listener.accept()
                    finally:
                        timer.cancel()
                    with conn:
                        if idle.is_set():
                            break
                        try:
                            verify(conn, True)
                            if not conn.poll(5):
                                continue
                            data = conn.recv_bytes(128 * 1024)
                            if data == b"shutdown":
                                conn.send_bytes(b"ok")
                                break
                            if data.startswith(b"tier:"):
                                # Plain Windows location requires no guest session state.
                                # Unsupported roots and links go through the full path.
                                from pathlib import Path
                                from .files import pinned, translate
                                result = b"remap"
                                here = Path(data[5:].decode())
                                if worker.poll() is None and discover(["--local"]) == volumes:
                                    for number, (base, _) in host.volumes.items():
                                        if here.is_relative_to(base):
                                            tier = f"{number}/" + "/".join(here.relative_to(base).parts)
                                            try:
                                                _, _, path = translate(host.volumes, tier)
                                                with pinned(path):
                                                    if path.is_dir():
                                                        result = b"tier:" + tier.encode() + b"\n"
                                            except (OSError, ValueError, RuntimeError, brick.Fault):
                                                pass
                                            break
                                conn.send_bytes(result)
                                continue
                            fingerprint, cwd, args = json.loads(data)
                            if (
                                worker.poll() is not None
                                or (fingerprint is not None and list(map(tuple, fingerprint)) != volumes)
                                or discover(["--local"]) != volumes
                            ):
                                conn.send_bytes(b"remap")
                                break
                            if fingerprint is None and not (
                                args == ["tier"] or args[:1] in (["execute"], ["--json"])
                            ):
                                conn.send_bytes(b"remap")
                                continue
                            data = json.dumps([cwd, args], ensure_ascii=False).encode()
                            worker.stdin.write(len(data).to_bytes(4, "little") + data)
                            worker.stdin.flush()
                            reply = serve(worker, volumes, host)
                            if reply is None:
                                break
                            conn.send_bytes(
                                json.dumps(reply, ensure_ascii=False).encode()
                            )
                        except (EOFError, ValueError, OSError):
                            continue
            finally:
                idle.set()
                worker.stdin.close()
    finally:
        host.close()
        listener.close()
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
                os.path.abspath(sys.argv[0]),
                "--resident-worker",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
            cwd=SYSTEM,
        )
        for _ in range(150):
            try:
                conn = PipeClient(pipe)
                break
            except FileNotFoundError:
                if proc.poll() is not None:
                    return None
                time.sleep(0.02)
        else:
            return None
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
            raise OSError(
                "Worker disconnected. Check the last receipt before retrying."
            ) from None
    if data == b"remap":
        return None
    status, output, errors = json.loads(data)
    sys.stdout.buffer.write(output.encode())
    sys.stderr.buffer.write(errors.encode())
    return status
