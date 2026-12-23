"""A dedicated Windows pseudoconsole. Brick retains exclusive ownership of the real tty."""

import base64
import ctypes as c
import subprocess
import threading
import time
import uuid
from ctypes import wintypes as w
from collections import deque
from contextlib import ExitStack

from .drives import k
from .providers import result

H = c.c_void_p


class Startup(c.Structure):
    _fields_ = [
        ("cb", w.DWORD),
        ("reserved", H),
        ("desktop", H),
        ("title", H),
        ("display", w.DWORD * 8),
        ("show", w.WORD),
        ("bytes", w.WORD),
        ("data", H),
        ("stdin", H),
        ("stdout", H),
        ("stderr", H),
        ("attributes", H),
    ]


class Process(c.Structure):
    _fields_ = [("process", H), ("thread", H), ("pid", w.DWORD), ("tid", w.DWORD)]


def checked(ok):
    if not ok:
        raise c.WinError(c.get_last_error())


def dimensions(cols, lines):
    return min(500, max(2, cols)) | min(300, max(2, lines)) << 16


class ConsoleJob:
    def __init__(self, exe, args, cwd, timeout, size, *, security=None, environment=None):
        self.id = "WIN" + uuid.uuid4().hex[:16]
        self.done = threading.Event()
        self.lock = threading.RLock()
        self.changed = threading.Condition(self.lock)
        self.blocks = deque()
        self.timedout = False
        self.status = w.DWORD()
        self.job = self.console = self.input = None
        self.end = time.monotonic() + timeout
        with ExitStack() as resources:

            def pipe():
                a, b = H(), H()
                checked(k.CreatePipe(c.byref(a), c.byref(b), None, 65536))
                resources.callback(k.CloseHandle, a)
                resources.callback(k.CloseHandle, b)
                return a, b

            rin, self.input = pipe()
            reader, wout = pipe()
            self.size = dimensions(*size)
            console = H()
            if k.CreatePseudoConsole(self.size, rin, wout, 0, c.byref(console)):
                raise OSError("Windows pseudoconsole creation failed")
            self.console = console
            k.CloseHandle(rin)
            k.CloseHandle(wout)
            rin.value = wout.value = None
            resources.callback(k.ClosePseudoConsole, console)
            length = c.c_size_t()
            count = 2 if security is not None else 1
            k.InitializeProcThreadAttributeList(None, count, 0, c.byref(length))
            attrs = c.create_string_buffer(length.value)
            checked(k.InitializeProcThreadAttributeList(attrs, count, 0, c.byref(length)))
            resources.callback(k.DeleteProcThreadAttributeList, attrs)
            checked(k.UpdateProcThreadAttribute(attrs, 0, 0x20016, console, c.sizeof(H), None, None))
            if security is not None:
                checked(
                    k.UpdateProcThreadAttribute(attrs, 0, 0x20009, security, c.sizeof(security), None, None)
                )
            si = Startup()
            si.cb, si.attributes = c.sizeof(si), c.addressof(attrs)
            proc = Process()
            k.CreateJobObjectW.restype = H
            self.job = H(k.CreateJobObjectW(None, None))
            checked(self.job)
            resources.callback(k.CloseHandle, self.job)
            limits = (c.c_uint * 36)()
            limits[4] = 0x2000
            checked(k.SetInformationJobObject(self.job, 9, limits, c.sizeof(limits)))
            cmd = c.create_unicode_buffer(subprocess.list2cmdline([str(exe), *args]))
            checked(
                k.CreateProcessW(
                    c.c_wchar_p(str(exe)),
                    cmd,
                    None,
                    None,
                    0,
                    0x80404,
                    environment,
                    c.c_wchar_p(str(cwd)),
                    c.byref(si),
                    c.byref(proc),
                )
            )
            self.proc = H(proc.process)
            resources.callback(k.CloseHandle, self.proc)
            thread = H(proc.thread)
            try:
                checked(k.AssignProcessToJobObject(self.job, self.proc))
                if k.ResumeThread(thread) == -1:
                    raise c.WinError(c.get_last_error())
            except BaseException:
                k.TerminateProcess(self.proc, 1)
                raise
            finally:
                k.CloseHandle(thread)
            self.resources = resources.pop_all()
            self.drain = threading.Thread(target=self.read, args=(reader,), daemon=True)
            self.drain.start()
            threading.Thread(target=self.wait, daemon=True).start()

    def read(self, reader):
        count, buf = w.DWORD(), c.create_string_buffer(16384)
        while k.ReadFile(reader, buf, len(buf), c.byref(count), None) and count.value:
            with self.changed:
                while len(self.blocks) >= 64 and time.monotonic() < self.end:
                    self.changed.wait(0.1)
                if len(self.blocks) < 64:
                    self.blocks.append(buf.raw[: count.value])
                    self.changed.notify_all()

    def stop(self):
        with self.lock:
            self.end = 0
            if self.job:
                k.TerminateJobObject(self.job, 1)

    def wait(self):
        while k.WaitForSingleObject(self.proc, 100) == 258:
            if time.monotonic() >= self.end:
                self.timedout = True
                self.stop()
        k.GetExitCodeProcess(self.proc, c.byref(self.status))
        with self.lock:
            k.TerminateJobObject(self.job, 1)
            self.job = None
            self.console = None
        self.resources.close()
        self.drain.join(2)
        self.done.set()

    def exchange(self, data, size):
        raw = base64.b64decode(data, validate=True)
        if len(raw) > 4096:
            raise ValueError("Input chunk too large")
        with self.changed:
            if self.console and self.size != dimensions(*size):
                self.size = dimensions(*size)
                k.ResizePseudoConsole(self.console, self.size)
            handle = self.input if self.console else None
        if raw and handle:
            count = w.DWORD()
            k.WriteFile(handle, raw, len(raw), c.byref(count), None)
        with self.changed:
            if not self.blocks and not self.done.is_set():
                self.changed.wait(0.015)
            out = b"".join(self.blocks)
            self.blocks.clear()
            self.changed.notify_all()
            return dict(
                output=base64.b64encode(out).decode(),
                done=self.done.is_set(),
                exit=self.status.value,
                timedout=self.timedout,
            )

    def report(self):
        return result([dict(id=self.id, state="running")], "started")
