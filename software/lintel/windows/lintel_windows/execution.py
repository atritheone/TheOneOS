"""Resolve native commands and run Windows jobs with pipes or a pseudoconsole."""

import base64
import codecs
import contextlib
import csv
import ctypes as c
import json
import msvcrt
import os
import re
import subprocess
import tempfile
import threading
import time
import uuid
from collections import deque
from contextlib import ExitStack
from ctypes import wintypes as w
from pathlib import Path

import windows_brick as brick
from .files import check_handle, handle, pinned
from .storage import k

MODES = ("off", "granted", "native")
CONTROLS = {"operation details", "stop operation", "wait for", "read log", "follow log"}
DISCOVERY = {"list windows tools", "find windows tool"}


def environment():
    # Don't pass the MCP server's config, tokens, Python injection variables or grants.
    names = {
        "systemroot", "windir", "systemdrive", "comspec", "programdata", "programfiles",
        "programfiles(x86)", "programw6432", "commonprogramfiles", "userprofile", "appdata",
        "localappdata", "temp", "tmp", "home", "homedrive", "homepath", "username", "userdomain",
        "pathext", "processor_architecture", "number_of_processors", "os", "computername",
    }
    return {key: value for key, value in os.environ.items() if key.casefold() in names}


def directories():
    seen = set()
    for entry in os.environ.get("PATH", "").split(";"):
        path = Path(entry.strip().strip('"'))
        if path.is_absolute() and len(path.drive) == 2 and path not in seen:
            seen.add(path)
            yield path


def command(exe, args):
    if any("\0" in a for a in args):
        raise brick.Fault("invalid_arguments")
    line = subprocess.list2cmdline([str(exe), *args])
    if len(line.encode("utf-16-le")) >= 65534:
        raise brick.Fault("argument_limit")
    return line


def identity(path):
    info = path.stat()
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


class Resolver:
    def __init__(self):
        self.mode = "granted"
        self.grants = {}
        self.ambiguous = set()
        for name in os.environ.get("LINTEL_WINDOWS_TOOLS", "").split(";"):
            path = Path(name)
            if not (path.is_absolute() and path.suffix.lower() == ".exe" and path.is_file()):
                continue
            key = path.stem.casefold()
            path = path.resolve(strict=True)
            if path.suffix.lower() != ".exe":
                continue
            if key in self.grants and self.grants[key] != path:
                self.ambiguous.add(key)
            self.grants[key] = path
        for key in self.ambiguous:
            self.grants.pop(key)
        self.cache = {}
        self.dirs = tuple(directories())
        self.env = dict(environment(), PATH=os.pathsep.join(map(str, self.dirs)))

    def locate(self, ctx, tool, cwd):
        if self.mode == "off":
            raise brick.Fault("execution_disabled", status="denied")
        if not tool or any(c in tool for c in '\0*?"<>|') or tool.endswith((" ", ".", "\\", "/")):
            raise brick.Fault("invalid_arguments")
        value = Path(tool)
        if value.suffix.casefold() in (".cmd", ".bat", ".ps1", ".py", ".com", ".sh"):
            raise brick.Fault("unsupported_executable_type", "Specify an authorised interpreter explicitly.")
        if ":" in tool[2:] or value.drive and (not value.is_absolute() or len(value.drive) != 2):
            raise brick.Fault("invalid_arguments")
        filename = tool if tool.lower().endswith(".exe") else tool + ".exe"
        if any(c in filename for c in "/\\:"):
            path = Path(filename)
            if not path.is_absolute():
                if path.root:
                    raise brick.Fault("invalid_arguments")
                if re.match(r"^\d+[/\\]", filename):
                    path = ctx.resolve(filename)
                else:
                    path = cwd / path
            if self.mode == "granted" and path not in self.grants.values():
                raise brick.Fault("tool_not_granted", status="denied")
        else:
            key = filename[:-4].casefold()
            if key in self.ambiguous:
                raise brick.Fault("ambiguous_tool")
            path = self.grants.get(key)
            if path is None:
                if self.mode == "granted":
                    raise brick.Fault("tool_not_granted", status="denied")
                # Cache only positive PATH lookups. Revalidate and pin the executable for every launch.
                cached = self.cache.get((key, cwd))
                if cached and time.monotonic() < cached[0] and cached[1].is_file():
                    path = cached[1]
                else:
                    path = next((d / filename for d in self.dirs if d != cwd and (d / filename).is_file()), None)
                    if path:
                        if len(self.cache) >= 128:
                            self.cache.clear()
                        self.cache[key, cwd] = (time.monotonic() + 2, path)
        if path is None or not path.is_file():
            raise brick.Fault("executable_not_found", "Check PATH or use an absolute .exe path.")
        final = path.resolve(strict=True)
        if final.suffix.casefold() != ".exe":
            raise brick.Fault("unsupported_executable_type")
        if self.mode == "granted" and final not in self.grants.values():
            raise brick.Fault("tool_not_granted", status="denied")
        return final

    def prepare(self, ctx, args):
        if self.mode == "off":
            raise brick.Fault("execution_disabled", status="denied")
        try:
            cwd = ctx.resolve(args.get("path", "."))
            limit = os.getenv("LINTEL_WINDOWS_ROOT")
            if limit and not cwd.is_relative_to(Path(limit).resolve(strict=True)):
                raise brick.Fault("outside_workspace", status="denied")
            if not cwd.is_dir():
                raise brick.Fault("invalid_working_directory")
            with pinned(cwd):
                exe = self.locate(ctx, args["tool"], cwd)
                command(exe, args.get("arguments", ()))
                brick.seconds(args, 60, maximum=brick.duration_limit(ctx, "launch windows", args))
                return exe, cwd, identity(exe)
        except PermissionError:
            raise brick.Fault("access_denied", status="denied") from None
        except OSError:
            raise brick.Fault("executable_not_found") from None


@contextlib.contextmanager
def verified(exe, expected):
    with pinned(exe):
        h = handle(exe, 0x80, share=1)
        try:
            check_handle(h)
            if identity(exe) != expected:
                raise brick.Fault("executable_changed", status="denied")
            yield
        finally:
            k.CloseHandle(h)


def result(rows=(), code="done", **meta):
    return dict(items=list(rows), code=code, data=meta)


# Pseudoconsole jobs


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


# Native jobs and output snapshots


STREAMS = ("stdout", "stderr")
MIB = 1024 * 1024


class Budget:
    def __init__(self):
        self.lock = threading.Lock()
        self.used = 0


class Job:
    def __init__(self, exe, args, cwd, timeout, env, budget):
        self.id = "WIN" + uuid.uuid4().hex[:16]
        self.budget = budget
        self.lock = threading.RLock()
        self.done = threading.Event()
        self.finished = self.reason = self.exit = None
        self.started = time.monotonic()
        self.truncated = False
        self.encoding = {}
        self.offset = dict.fromkeys(STREAMS, 0)
        self.length = dict(self.offset)
        self.buffers = {s: tempfile.SpooledTemporaryFile(max_size=65536) for s in STREAMS}
        self.readers = {}
        try:
            with ExitStack() as clean:
                k.CreateJobObjectW.restype = H
                self.job = H(k.CreateJobObjectW(None, None))
                checked(self.job)
                clean.callback(k.CloseHandle, self.job)
                limits = (c.c_uint * 36)()
                limits[4] = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                checked(k.SetInformationJobObject(self.job, 9, limits, c.sizeof(limits)))
                self.spawn(clean, exe, args, cwd, env)
                self.resources = clean.pop_all()
            threading.Thread(target=self.watch, args=(timeout,), daemon=True).start()
        except BaseException:
            if hasattr(self, "resources"):
                self.resources.close()
            for stream in self.readers.values():
                stream.close()
            self.close()
            raise

    def spawn(self, clean, exe, args, cwd, env):
        with ExitStack() as temp:
            handles = [msvcrt.get_osfhandle(temp.enter_context(open(os.devnull, "rb")).fileno())]
            for key in STREAMS:
                read, write = os.pipe()
                temp.callback(os.close, write)
                self.readers[key] = os.fdopen(read, "rb", buffering=0)
                handles.append(msvcrt.get_osfhandle(write))
            for h in handles:
                os.set_handle_inheritable(h, True)
            size = c.c_size_t()
            k.InitializeProcThreadAttributeList(None, 1, 0, c.byref(size))
            attrs = c.create_string_buffer(size.value)
            checked(k.InitializeProcThreadAttributeList(attrs, 1, 0, c.byref(size)))
            temp.callback(k.DeleteProcThreadAttributeList, attrs)
            allowed = (H * 3)(*handles)
            checked(k.UpdateProcThreadAttribute(attrs, 0, 0x20002, allowed, c.sizeof(allowed), None, None))
            si = Startup()
            si.cb = c.sizeof(si)
            si.display[7] = subprocess.STARTF_USESTDHANDLES
            si.stdin, si.stdout, si.stderr = handles
            si.attributes = c.addressof(attrs)
            proc = Process()
            line = c.create_unicode_buffer(command(exe, args))
            block = c.create_unicode_buffer("".join(f"{a}={b}\0" for a, b in sorted(env.items())) + "\0")
            # A hidden console also keeps launcher shims' child programs off the desktop.
            flags = 0x80000 | 0x400 | 0x4 | subprocess.CREATE_NO_WINDOW  # extended, Unicode, suspended
            checked(k.CreateProcessW(str(exe), line, None, None, True, flags,
                                     block, str(cwd), c.byref(si), c.byref(proc)))
            self.process = H(proc.process)
            clean.callback(k.CloseHandle, self.process)
            thread = H(proc.thread)
            temp.callback(k.CloseHandle, thread)
            try:
                checked(k.AssignProcessToJobObject(self.job, self.process))
                checked(k.ResumeThread(thread) != -1)
            except BaseException:
                k.TerminateProcess(self.process, 1)
                raise

    def drain(self, key):
        try:
            with self.readers[key] as pipe:
                while block := pipe.read(65536):
                    with self.lock, self.budget.lock:
                        available = min(32*MIB - sum(self.length.values()), 64*MIB - self.budget.used)
                        if self.truncated:
                            continue
                        if available < len(block):
                            self.truncated = True
                        if available:
                            buf = self.buffers[key]
                            buf.seek(self.length[key])
                            n = buf.write(block[:available])
                            self.length[key] += n
                            self.budget.used += n
        except OSError:
            self.stop("capture_failed")
            with self.lock:
                self.truncated = True

    def stop(self, reason="stopped"):
        with self.lock:
            if self.job and not self.reason and k.WaitForSingleObject(self.process, 0) == 258:
                self.reason = reason
                k.TerminateJobObject(self.job, 1)

    def watch(self, timeout):
        drains = []
        try:
            for key in STREAMS:
                thread = threading.Thread(target=self.drain, args=(key,), daemon=True)
                thread.start()
                drains.append(thread)
            if k.WaitForSingleObject(self.process, int(timeout * 1000)) == 258:
                self.stop("timed_out")
                k.WaitForSingleObject(self.process, 3000)
            code = c.c_ulong()
            checked(k.GetExitCodeProcess(self.process, c.byref(code)))
            self.exit = code.value
        except (OSError, RuntimeError):
            self.reason = "capture_failed"
        finally:
            with self.lock:
                self.job = None
                self.resources.close()
            for thread in drains:
                thread.join()
            self.finished = time.monotonic()
            self.done.set()

    def close(self):
        with self.lock, self.budget.lock:
            self.budget.used -= sum(self.length.values())
            for buf in self.buffers.values():
                buf.close()

    def report(self, wait=False, *, details=False):
        if wait:
            self.done.wait()
        with self.lock:
            done = self.done.is_set()
            state = (self.reason or ("failed" if self.exit else "exited")) if done else "running"
            row = dict(id=self.id, state=state, exit=self.exit if done else None, truncated=self.truncated,
                       sizes=dict(self.length), elapsed_ms=brick.elapsed(self.started) if not done
                       else round((self.finished-self.started)*1000, 2))
        code = "nonzero_exit" if state == "failed" else state
        status = {"timed_out": "timed_out", "failed": "failed", "cancelled": "cancelled",
                  "capture_failed": "failed"}.get(state, "partial" if row["truncated"] else "ok")
        if status == "partial":
            code = "output_limit"
        return dict(items=[row], code=code, status=status, schema="operation" if details or not done else "native",
                    data=dict(operation=self.id, state=state, exit=row["exit"], truncated=row["truncated"]))

    def read(self, key, start, size):
        with self.lock:
            stream = self.buffers[key]
            stream.seek(start)
            return stream.read(size)

    def codec(self, key, end):
        if key in self.encoding:
            return self.encoding[key]
        raw = self.read(key, 0, min(65536, end))
        if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            name = "utf-16-le" if raw.startswith(codecs.BOM_UTF16_LE) else "utf-16-be"
        elif b"\0" in raw:
            name = None
        else:
            try:
                codecs.getincrementaldecoder("utf8")().decode(raw, final=len(raw) == end and self.done.is_set())
                name = "utf-8"
            except UnicodeError:
                name = "oem"
        if self.done.is_set() and end == self.length[key]:
            self.encoding[key] = name
        return name

    def chunk(self, key, start, end, size=4096):
        raw = self.read(key, start, min(size, end-start))
        name = self.codec(key, end)
        if name:
            try:
                decoder = codecs.getincrementaldecoder(name)()
                text = decoder.decode(raw, final=start+len(raw) == end)
                used = len(raw) - len(decoder.getstate()[0])
                if used and "\0" not in text and text.encode(name) == raw[:used]:
                    return text, used, name
            except UnicodeError:
                pass
        return base64.b64encode(raw).decode("ascii"), len(raw), None

    def records(self, ctx, key, start, end, fmt):
        if fmt == "bytes":
            for pos in range(start, end, 4096):
                yield dict(stream=key, offset=pos,
                           base64=base64.b64encode(self.read(key, pos, min(end-pos, 4096))).decode("ascii"))
            return
        def lines():
            pending = ""
            pos = start
            while pos < end:
                ctx.tick()
                text, used, encoding = self.chunk(key, pos, end, 16384)
                if not encoding:
                    raise brick.Fault("binary_output", "Use read log with as bytes.")
                if not pos:
                    text = text.removeprefix("\ufeff")
                pos += used
                parts = (pending + text).split("\n")
                pending = parts.pop()
                for line in parts:
                    yield line + "\n"
                if len(pending) > MIB:
                    raise brick.Fault("line_too_long", "Use wait for to page raw output.")
            if pending:
                yield pending
        if fmt == "lines":
            for line in lines():
                yield dict(stream=key, text=line.rstrip("\r\n"))
            return
        try:
            if fmt == "csv":
                records = csv.DictReader(lines(), strict=True)
                fields = records.fieldnames or []
                if len(set(fields)) != len(fields):
                    raise brick.Fault("duplicate_field")
            elif fmt == "jsonl":
                records = (json.loads(line) for line in lines())
            else:
                obj = json.loads("".join(lines()))
                records = obj if isinstance(obj, list) else [obj]
            for row in records:
                if fmt == "csv" and None in row:
                    raise brick.Fault("invalid_format")
                yield row if isinstance(row, dict) else {"value": row}
        except (ValueError, csv.Error, RecursionError) as exc:
            raise brick.Fault("invalid_format") from exc

    def logs(self, ctx, args, follow=False):
        fmt = args.get("format", "lines").lower()
        if fmt == "text":
            fmt = "lines"
        if fmt not in ("lines", "bytes", "csv", "json", "jsonl"):
            raise brick.Fault("invalid_format")
        keys = STREAMS if fmt in ("lines", "bytes") else ("stdout",)
        with self.lock:
            ends = dict(self.length)
            truncated = self.truncated
        if fmt == "bytes" and not args.get("last") and not getattr(ctx, "log_pipeline", False):
            return brick.Result(items=[dict(id=self.id, sizes=ends)], schema="native_bytes",
                                status="partial" if truncated else "ok", code="output_limit" if truncated else "log",
                                data=dict(operation=self.id, truncated=truncated))

        def rows():
            for key in keys:
                start = self.offset[key] if follow else 0
                yield from self.records(ctx, key, start, ends[key], fmt)
                if follow:
                    self.offset[key] = ends[key]
        items = deque(rows(), maxlen=args["last"]) if "last" in args else rows()
        return brick.Result(items=items, schema="log", status="partial" if truncated else "ok",
                            code="output_limit" if truncated else "log",
                            data=dict(operation=self.id, truncated=truncated, stderr_bytes=ends["stderr"]))

    def page(self, ctx, data, cursor):
        """Read only this page. Cursors reference immutable completed captures."""
        row = dict(data["items"][0])
        offsets = dict(cursor["position"]) if cursor else dict.fromkeys(STREAMS, 0)
        start = sum(offsets.values())
        remaining = 8192
        binary = data["schema"] == "native_bytes.v1"
        chunks = []
        for key in STREAMS:
            end = row["sizes"][key]
            row[key] = ""
            if offsets[key] == end or remaining < 4:
                continue
            if binary:
                raw = self.read(key, offsets[key], min(end-offsets[key], remaining))
                chunks.append(dict(stream=key, offset=offsets[key], base64=base64.b64encode(raw).decode("ascii")))
                offsets[key] += len(raw)
                remaining -= len(raw)
                continue
            text, used, encoding = self.chunk(key, offsets[key], end, remaining)
            if encoding:
                row[key] = text
                if encoding != "utf-8":
                    row[key+"_encoding"] = encoding
            else:
                row[key+"_base64"] = text
            offsets[key] += used
            remaining -= used
        total = sum(row["sizes"].values())
        next_id = None
        if sum(offsets.values()) < total:
            if not cursor:
                cursor = dict(data=data, cwd=ctx.cwd, versions={}, origin=ctx.id, bytes=0,
                              expires=time.monotonic() + brick.LIMITS["retention"])
            cursor["position"] = offsets
            while len(ctx.cursors) >= brick.LIMITS["cursors"]:
                ctx.cursors.popitem(last=False)
            next_id = brick.ident("R")
            ctx.cursors[next_id] = cursor
        items = chunks if binary else [row]
        return dict(data, items=items, offset_bytes=start, total_bytes=total, rows=len(items),
                    page_bytes=8192-remaining, complete=not next_id, next=next_id,
                    reason="page_limit" if next_id else None)
