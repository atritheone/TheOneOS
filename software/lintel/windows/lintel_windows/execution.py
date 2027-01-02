"""Resolve native commands and run Windows jobs with pipes or a pseudoconsole."""

import base64
import codecs
import contextlib
import ctypes as c
import json
import msvcrt
import os
import re
import queue
import subprocess
import tempfile
import threading
import time
import uuid
from collections import deque
from contextlib import ExitStack
from ctypes import wintypes as w
from pathlib import Path
from typing import NamedTuple

import windows_brick as brick
from .files import check_handle, handle, pinned
from .storage import SYSTEM, k

MODES = ("off", "granted", "native")
INPUT_CONTROLS = {"send input to", "close input of", "interrupt operation", "resize terminal"}
CONTROLS = {"operation details", "stop operation", "wait for", "read log", "follow log"} | INPUT_CONTROLS
LAUNCH = {"run", "pipe to"}
OUTPUT_ENCODINGS = {"utf8": "utf-8", "utf-8": "utf-8", "utf16le": "utf-16-le", "utf16be": "utf-16-be",
                    "ansi": "mbcs", "oem": "oem", "bytes": None, "auto": "auto"}
DISCOVERY = {"list windows tools", "find windows tool"}


def native_step(step):
    return step.name == "pipe to" or step.name == "run" and not brick.isolated_python(step.args)


def uses_input(step):
    return bool(step.args.get("attached")) or step.name in (
        "save text to", "append text to", "save bytes to", "append bytes to",
        "replace lines", "save recipe", "send input to")


def environment():
    # Don't pass the MCP server's config, tokens, Python injection variables or grants.
    names = {
        "systemroot", "windir", "systemdrive", "comspec", "programdata", "programfiles",
        "programfiles(x86)", "programw6432", "commonprogramfiles", "userprofile", "appdata",
        "localappdata", "temp", "tmp", "home", "homedrive", "homepath", "username", "userdomain",
        "pathext", "processor_architecture", "number_of_processors", "os", "computername",
    }
    return {key: value for key, value in os.environ.items() if key.casefold() in names}


def directories(value=None):
    seen = set()
    for entry in (os.environ.get("PATH", "") if value is None else value).split(";"):
        path = Path(entry.strip().strip('"'))
        if path.is_absolute() and len(path.drive) == 2 and path not in seen:
            seen.add(path)
            yield path


def command(exe, args):
    if any("\0" in a for a in args):
        raise brick.Fault("invalid_arguments")
    line = subprocess.list2cmdline([str(exe), *args])
    if len(line.encode("utf-16-le")) >= 65534:
        raise brick.Fault("argument_limit", "The Windows command exceeds 32766 UTF-16 units. Use with input or a file.")
    return line


def identity(path):
    info = path.stat()
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


# Each non-executable has an explicit host. Keep the program and host pinned
# from approval through CreateProcess, and never interpret general command text.
SCRIPT_HOSTS = {".py": "python", ".js": "node", ".cjs": "node", ".mjs": "node",
                ".cmd": "cmd", ".bat": "cmd"}


class Launch(NamedTuple):
    tool: Path
    cwd: Path
    cwd_key: tuple
    exe: Path
    argv: tuple
    line: str
    env: dict
    pins: tuple


def environment_block(env):
    if not env:
        raise brick.Fault("invalid_environment")
    return c.create_unicode_buffer("".join(f"{a}={b}\0" for a, b in sorted(
        env.items(), key=lambda pair: pair[0].upper())) + "\0")


def process_environment(base, args):
    """Apply a per-child overlay. Never modify the parent or echo values in errors."""
    env = {k.upper(): v for k, v in base.items()}
    env.setdefault("PYTHONUTF8", "1")
    inherit = args.get("inherit")
    keys = inherit.split(",") if inherit else []
    entries = []
    if "environment" in args:
        raw = args["environment"]
        if raw.lstrip().startswith("{"):
            try:
                entries = json.loads(raw, object_pairs_hook=lambda pairs: pairs)
            except (ValueError, RecursionError):
                raise brick.Fault("invalid_environment", "Use NAME=value or a JSON object of strings.") from None
        else:
            key, eq, value = raw.partition("=")
            if not eq:
                raise brick.Fault("invalid_environment", "Use NAME=value or a JSON object of strings.")
            entries = [(key, value)]
    seen = set()
    for key, value in [*((key.strip(), os.getenv(key.strip())) for key in keys), *entries]:
        if (not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9().-]{0,127}", key) or key.upper() in seen
                or value is not None and (not isinstance(value, str) or "\0" in value)):
            raise brick.Fault("invalid_environment", "Use unique variable names with string values or null.")
        key = key.upper()
        seen.add(key)
        if value is None:
            env.pop(key, None)
        else:
            try:
                value.encode("utf-16-le")
            except UnicodeError:
                raise brick.Fault("invalid_environment") from None
            env[key] = value
    if sum(len(k) + len(v) + 2 for k, v in env.items()) > 131072:
        raise brick.Fault("environment_limit")
    return env


def batch_line(exe, path, args):
    # cmd /s strips only the outside quote pair. Reject operands that could
    # terminate a quote or trigger expansion even when quoted. No shell fallback.
    words = [str(path), *args]
    if any(re.search(r'["%\r\n\0]', x) for x in words):
        raise brick.Fault("unsafe_batch_argument", "Use the program entry point directly for quotes or percent signs.")
    line = subprocess.list2cmdline([str(exe)]) + ' /d /v:off /s /c "' + " ".join('"' + x + '"' for x in words) + '"'
    if len(line.encode("utf-16-le")) > 2 * 8191:
        raise brick.Fault("argument_limit", "This batch command exceeds the cmd limit. Use its program entry point.")
    return line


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

    def locate(self, ctx, tool, cwd, dirs=None):
        if self.mode == "off":
            raise brick.Fault("execution_disabled", status="denied")
        if not tool or any(c in tool for c in '\0*?"<>|') or tool.endswith((" ", ".", "\\", "/")):
            raise brick.Fault("invalid_arguments")
        value = Path(tool)
        suffix = value.suffix.lower()
        if suffix in (".ps1", ".psm1", ".sh") or suffix in SCRIPT_HOSTS and self.mode != "native":
            raise brick.Fault("unsupported_executable_type", "Use a supported program or port the script to its target runtime.")
        if ":" in tool[2:] or value.drive and (not value.is_absolute() or len(value.drive) != 2):
            raise brick.Fault("invalid_arguments")
        extensions = {".exe", ".com"} | SCRIPT_HOSTS.keys() if self.mode == "native" else {".exe"}
        names = (tool,) if suffix in extensions else (
            (tool + ".exe", tool + ".com", tool + ".cmd", tool + ".bat") if self.mode == "native"
            else (tool + ".exe",))
        if any(c in tool for c in "/\\:"):
            def explicit(filename):
                path = Path(filename)
                if path.is_absolute():
                    return path
                if path.root:
                    raise brick.Fault("invalid_arguments")
                return ctx.resolve(filename) if re.match(r"^\d+[/\\]", filename) else cwd / path

            paths = [explicit(name) for name in names]
            if self.mode == "granted" and paths[0] not in self.grants.values():
                raise brick.Fault("tool_not_granted", status="denied")
            path = next((p for p in paths if p.is_file()), None)
        else:
            key = tool.removesuffix(value.suffix).casefold() if suffix == ".exe" else tool.casefold()
            if key in self.ambiguous:
                raise brick.Fault("ambiguous_tool")
            path = self.grants.get(key)
            if path is None:
                if self.mode == "granted":
                    raise brick.Fault("tool_not_granted", status="denied")
                search = self.dirs if dirs is None else dirs
                # A current-directory program must always be requested explicitly.
                cache_key = (tuple(name.casefold() for name in names), cwd, search)
                cached = self.cache.get(cache_key)
                if cached and time.monotonic() < cached[0] and cached[1].is_file():
                    path = cached[1]
                else:
                    path = next((d / filename for d in search if d != cwd for filename in names
                                 if (d / filename).is_file()), None)
                    if path:
                        if len(self.cache) >= 128:
                            self.cache.clear()
                        self.cache[cache_key] = (time.monotonic() + 2, path)
        if path is None or not path.is_file():
            raise brick.Fault("executable_not_found", "Check PATH or use an explicit program path.")
        final = path.resolve(strict=True)
        if final.suffix.casefold() not in extensions:
            raise brick.Fault("unsupported_executable_type")
        if self.mode == "granted" and final not in self.grants.values():
            raise brick.Fault("tool_not_granted", status="denied")
        return final

    def prepare(self, ctx, step):
        args = step.args
        if self.mode == "off":
            raise brick.Fault("execution_disabled", status="denied")
        if self.mode != "native" and args.keys() & {"environment", "inherit", "detached"}:
            raise brick.Fault("native_execution_required", status="denied")
        try:
            # Discovery and pipes take a tool and an optional working path.
            # Both forms of run take the same target and working directory.
            script = False
            if step.name != "run":
                target, cwd = args["tool"], ctx.resolve(args.get("path", "."))
            else:
                target, cwd = args["path"], ctx.resolve(args.get("cwd", "."))
                script = target.casefold().endswith(".bpl")
                if target.casefold().endswith(".py") and not step.spelling.casefold().startswith("launch"):
                    # Keep the same script when switching from the isolated Runner.
                    # Old launch commands still use explicit paths or PATH, never an implicit local file.
                    target = str(ctx.resolve(target))
            limit = os.getenv("LINTEL_WINDOWS_ROOT")
            if limit and not cwd.is_relative_to(Path(limit).resolve(strict=True)):
                raise brick.Fault("outside_workspace", status="denied")
            if not cwd.is_dir():
                raise brick.Fault("invalid_working_directory")
            with pinned(cwd):
                env = process_environment(self.env, args)
                if script:
                    from .bpl import prepare

                    return prepare(ctx, target, cwd, args, env, self.mode)
                dirs = tuple(directories(env.get("PATH", ""))) if args.keys() & {"environment", "inherit"} else self.dirs
                tool = self.locate(ctx, target, cwd, dirs)
                exe = tool
                argv = tuple(brick.program_arguments(ctx, args))
                paths = [tool]
                host = SCRIPT_HOSTS.get(tool.suffix.lower())
                line = None
                if host:
                    stem = tool.stem.lower()
                    entry = tool.parent / "node_modules" / "npm" / "bin" / (stem + "-cli.js")
                    if host == "cmd" and stem in ("npm", "npx") and entry.is_file():
                        # Prefer npm's actual entry point so quotes and metacharacters
                        # are delivered to Node exactly as supplied.
                        entry = entry.resolve(strict=True)
                        paths.append(entry)
                        host = "node"
                    else:
                        entry = tool
                    if host == "cmd":
                        exe = SYSTEM / "cmd.exe"
                        line = batch_line(exe, tool, argv)
                    else:
                        exe = self.locate(ctx, host + ".exe", cwd, dirs)
                        argv = (str(entry), *argv)
                    paths.append(exe)
                if args.get("encoding", "auto").lower() not in OUTPUT_ENCODINGS:
                    raise brick.Fault("invalid_encoding", "Choose utf8, utf16le, utf16be, ansi, oem, bytes or auto.")
                brick.seconds(args, 60, maximum=brick.duration_limit(ctx, "run", args))
                return Launch(tool, cwd, identity(cwd)[:2], exe, argv, line or command(exe, argv), env,
                              tuple((path, identity(path)) for path in paths))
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
    def __init__(self, exe, args, cwd, timeout, size, *, security=None, environment=None, line=None, sink=None):
        self.sink = sink
        self.capture_failed = False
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
            self.drain = threading.Thread(target=self.read, args=(reader,), daemon=True)
            # ClosePseudoConsole flushes into the reader. Keep its handle alive
            # until the read finishes, including on a timed-out terminal.
            resources.callback(lambda: self.drain.ident is not None and self.drain.join(2))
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
            # Explicit null handles let ConPTY initialise all three streams.
            # Otherwise a redirected parent can leak its MCP transport to the child.
            si.display[7] = subprocess.STARTF_USESTDHANDLES
            proc = Process()
            k.CreateJobObjectW.restype = H
            self.job = H(k.CreateJobObjectW(None, None))
            checked(self.job)
            resources.callback(k.CloseHandle, self.job)
            limits = (c.c_uint * 36)()
            limits[4] = 0x2000
            checked(k.SetInformationJobObject(self.job, 9, limits, c.sizeof(limits)))
            cmd = c.create_unicode_buffer(line or command(exe, args))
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
            self.pid = proc.pid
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
            self.drain.start()
            threading.Thread(target=self.wait, daemon=True).start()

    def read(self, reader):
        count, buf = w.DWORD(), c.create_string_buffer(16384)
        while k.ReadFile(reader, buf, len(buf), c.byref(count), None) and count.value:
            if self.sink:
                try:
                    self.sink("stdout", buf.raw[: count.value])
                except OSError:
                    self.capture_failed = True
                    self.stop()
                continue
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

    def writer(self):
        # Own a duplicate. The host can close the original while a send is pending.
        with self.lock:
            if not self.console:
                return None
            output = H()
            process = H(-1)
            checked(k.DuplicateHandle(process, self.input, process, c.byref(output), 0, False, 2))
            return os.fdopen(msvcrt.open_osfhandle(output.value, os.O_WRONLY | os.O_BINARY), "wb", buffering=0)

    def resize(self, cols, lines):
        if not 2 <= cols <= 500 or not 2 <= lines <= 300:
            raise brick.Fault("invalid_terminal_size")
        with self.lock:
            if not self.console:
                raise brick.Fault("operation_finished")
            size = dimensions(cols, lines)
            if k.ResizePseudoConsole(self.console, size):
                raise brick.Fault("resize_failed")
            self.size = size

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


class InputPipe:
    """Keep the dispatch thread responsive even when a program stops reading."""
    def __init__(self, writer, data, keep_open, terminal=False):
        self.writer = writer
        self.terminal = terminal
        self.lock = threading.Lock()
        self.queue = queue.Queue()
        self.pending = 0
        self.closed = self.incomplete = False
        if data:
            self.send(data)
        if not keep_open:
            self.eof()
        self.worker = threading.Thread(target=self.pump, daemon=True)
        self.worker.start()

    def send(self, data, *, close=False):
        with self.lock:
            if self.closed:
                raise brick.Fault("input_closed")
            if self.pending + len(data) > brick.LIMITS["output"] or self.queue.qsize() >= 512:
                raise brick.Fault("input_queue_full", "Wait for the program to read pending input.")
            if data:
                self.pending += len(data)
                self.queue.put(data)
            if close:
                self.closed = True
                self.queue.put(None)

    def eof(self):
        # ConPTY is a terminal. Its console EOF key is Ctrl+Z followed by Enter.
        self.send(b"\x1a\r" if self.terminal else b"", close=True)

    def pump(self):
        try:
            with self.writer:
                while (data := self.queue.get()) is not None:
                    view = memoryview(data)
                    while view:
                        n = self.writer.write(view[:65536])
                        if not n:
                            raise BrokenPipeError
                        view = view[n:]
                        with self.lock:
                            self.pending -= n
        except OSError:
            pass  # Exited programs can close their input before consuming it.
        finally:
            with self.lock:
                self.closed = True
                self.incomplete = bool(self.pending)
                while not self.queue.empty():
                    self.queue.get_nowait()

    def finish(self):
        with self.lock:
            if not self.closed:
                self.closed = True
                self.queue.put(None)
        self.worker.join(2)


def private_console():
    """Do not change the code page of a terminal shared with another application."""
    if k.GetConsoleWindow() or not k.GetConsoleOutputCP():
        return False
    members = (w.DWORD * 4)()
    count = k.GetConsoleProcessList(members, len(members))
    return 0 < count <= len(members) and not set(members[:count]) - {os.getpid(), os.getppid()}


def private_utf8():
    if not private_console():
        return False
    original = k.GetConsoleOutputCP(), k.GetConsoleCP()
    if k.SetConsoleOutputCP(65001) and k.SetConsoleCP(65001):
        return original
    k.SetConsoleOutputCP(original[0])
    k.SetConsoleCP(original[1])
    return False


def restore_console(original):
    if original:
        k.SetConsoleOutputCP(original[0])
        k.SetConsoleCP(original[1])


def detached(plan):
    # This explicit mode owns no pipes, console or job object. Managed launches
    # always retain kill-on-close, including cancellation and disconnect.
    process = subprocess.Popen(plan.line, executable=plan.exe, cwd=plan.cwd, env=plan.env,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True)
    threading.Thread(target=process.wait, daemon=True).start()
    return result([dict(pid=process.pid, state="detached", name=plan.tool.name)], "detached", pid=process.pid)


class Job:
    def __init__(self, plan, timeout, budget, *, data=b"", open_input=False, interactive=False,
                 encoding="auto", private_console=False):
        self.id = "WIN" + uuid.uuid4().hex[:16]
        self.budget = budget
        self.lock = threading.RLock()
        self.done = threading.Event()
        self.finished = self.reason = self.exit = None
        self.started = time.monotonic()
        self.truncated = False
        self.encoding = {}
        self.requested = OUTPUT_ENCODINGS[encoding.lower()]
        self.offset = dict.fromkeys(STREAMS, 0)
        self.length = dict(self.offset)
        self.buffers = {s: tempfile.SpooledTemporaryFile(max_size=65536) for s in STREAMS}
        self.readers = {}
        self.terminal = self.feed = self.job = None
        self.private_console = private_console
        try:
            if interactive:
                self.terminal = ConsoleJob(plan.exe, plan.argv, plan.cwd, timeout, (120, 36),
                                           environment=environment_block(plan.env), line=plan.line, sink=self.capture)
                self.pid = self.terminal.pid
                writer = self.terminal.writer()
                if writer:
                    self.feed = InputPipe(writer, data, True, terminal=True)
            else:
                with ExitStack() as clean:
                    k.CreateJobObjectW.restype = H
                    self.job = H(k.CreateJobObjectW(None, None))
                    checked(self.job)
                    clean.callback(k.CloseHandle, self.job)
                    limits = (c.c_uint * 36)()
                    limits[4] = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                    checked(k.SetInformationJobObject(self.job, 9, limits, c.sizeof(limits)))
                    self.spawn(clean, plan, data, open_input)
                    self.resources = clean.pop_all()
            threading.Thread(target=self.watch, args=(timeout,), daemon=True).start()
        except BaseException:
            if self.terminal:
                self.terminal.stop()
                self.terminal.done.wait(3)
            if hasattr(self, "resources"):
                self.resources.close()
            if self.feed:
                self.feed.finish()
            for stream in self.readers.values():
                stream.close()
            self.close()
            raise

    def spawn(self, clean, plan, data, open_input):
        with ExitStack() as temp:
            if open_input or data:
                reader, writer = os.pipe()
                temp.callback(os.close, reader)
                stdin = msvcrt.get_osfhandle(reader)
                output = os.fdopen(writer, "wb", buffering=0)
                clean.callback(lambda: self.feed is None and output.close())
            else:
                stdin = msvcrt.get_osfhandle(temp.enter_context(open(os.devnull, "rb")).fileno())
            handles = [stdin]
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
            line = c.create_unicode_buffer(plan.line)
            block = environment_block(plan.env)
            flags = 0x80000 | 0x400 | 0x4  # extended, Unicode, suspended
            # A new hidden console would reset the producer to the legacy OEM
            # page. Share only our private UTF-8 console, never the user's.
            flags |= subprocess.CREATE_NEW_PROCESS_GROUP if self.private_console else subprocess.CREATE_NO_WINDOW
            checked(k.CreateProcessW(str(plan.exe), line, None, None, True, flags,
                                     block, str(plan.cwd), c.byref(si), c.byref(proc)))
            self.process = H(proc.process)
            self.pid = proc.pid
            clean.callback(k.CloseHandle, self.process)
            thread = H(proc.thread)
            temp.callback(k.CloseHandle, thread)
            try:
                checked(k.AssignProcessToJobObject(self.job, self.process))
                checked(k.ResumeThread(thread) != -1)
                if open_input or data:
                    self.feed = InputPipe(output, data, open_input)
            except BaseException:
                k.TerminateProcess(self.process, 1)
                raise

    def capture(self, key, block):
        with self.lock, self.budget.lock:
            available = max(0, min(32*MIB - sum(self.length.values()), 64*MIB - self.budget.used))
            if self.truncated:
                return
            if available < len(block):
                self.truncated = True
            if available:
                buf = self.buffers[key]
                buf.seek(self.length[key])
                n = buf.write(block[:available])
                self.length[key] += n
                self.budget.used += n

    def drain(self, key):
        try:
            with self.readers[key] as pipe:
                while block := pipe.read(65536):
                    self.capture(key, block)
        except OSError:
            self.stop("capture_failed")
            with self.lock:
                self.truncated = True

    def control(self, name, args, data=b""):
        with self.lock:
            if self.done.is_set() or self.exit is not None or self.reason:
                raise brick.Fault("operation_finished")
            if name == "resize terminal":
                if not self.terminal:
                    raise brick.Fault("terminal_required")
                self.terminal.resize(args["columns"], args["lines"])
            elif name == "interrupt operation":
                if self.terminal and self.feed:
                    self.feed.send(b"\x03")
                elif self.job and self.private_console and k.WaitForSingleObject(self.process, 0) == 258:
                    checked(k.GenerateConsoleCtrlEvent(1, self.pid))  # CTRL_BREAK_EVENT, this group only
                else:
                    raise brick.Fault("terminal_required", "Use an interactive launch for Ctrl+C.")
            elif not self.feed:
                raise brick.Fault("input_closed", "Use with open input or interactive on launch.")
            elif name == "close input of":
                self.feed.eof()
            else:
                if self.terminal and not args.get("base64"):
                    data = data.replace(b"\r\n", b"\r").replace(b"\n", b"\r")
                self.feed.send(data)
        return brick.Result(**self.report(details=True))

    def stop(self, reason="stopped"):
        with self.lock:
            if self.terminal and not self.reason and not self.terminal.done.is_set():
                self.reason = reason
                self.terminal.stop()
            elif self.job and not self.reason and k.WaitForSingleObject(self.process, 0) == 258:
                self.reason = reason
                k.TerminateJobObject(self.job, 1)

    def watch(self, timeout):
        drains = []
        try:
            if self.terminal:
                self.terminal.done.wait()
                self.exit = self.terminal.status.value
                if self.terminal.timedout and not self.reason:
                    self.reason = "timed_out"
                if self.terminal.capture_failed:
                    self.reason = "capture_failed"
                return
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
                if not self.terminal:
                    self.resources.close()
            if self.feed:
                self.feed.finish()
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
        if self.feed:
            row["input"] = "closed" if self.feed.closed else "open"
            if self.feed.incomplete:
                row["unsent_bytes"] = self.feed.pending
                if status == "ok" and done and state == "exited":
                    status, code = "partial", "input_incomplete"
        if self.terminal:
            row["terminal"] = True
        if details:
            row["pid"] = self.pid
        return dict(items=[row], code=code, status=status, schema="operation" if details or not done else "native",
                    data=dict(operation=self.id, state=state, exit=row["exit"], truncated=row["truncated"],
                              **({"stderr_bytes": row["sizes"]["stderr"]} if row["sizes"]["stderr"] else {})))

    def read(self, key, start, size):
        with self.lock:
            stream = self.buffers[key]
            stream.seek(start)
            return stream.read(size)

    def codec(self, key, end):
        if self.requested != "auto":
            return self.requested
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

    def has_output(self):
        with self.lock:
            return any(end > self.offset[k] and self.readable_end(k, end) > self.offset[k]
                       for k, end in self.length.items())

    def readable_end(self, key, end):
        """Leave a split code point for the next live read instead of mislabelling it binary."""
        if self.done.is_set() or not end:
            return end
        codec = self.codec(key, end)
        if not codec:
            return end
        # Start at a character boundary. Decoding the whole log for each follow
        # would turn an incremental read into a quadratic operation.
        start = max(0, end-8)
        if codec.startswith("utf-16"):
            start -= start % 2
        raw = self.read(key, start, end-start)
        decoder = codecs.getincrementaldecoder(codec)(errors="ignore")
        decoder.decode(raw, final=False)
        return end - len(decoder.getstate()[0])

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
        if fmt in ("csv", "tsv"):
            yield from brick.parse_rows(lines(), fmt, None)
            return
        if fmt == "jsonl":
            records = (brick.parse_json(line) for line in lines())
        else:
            obj = brick.parse_json("".join(lines()))
            records = obj if isinstance(obj, list) else [obj]
        for row in records:
            yield row if isinstance(row, dict) else {"value": row}

    def logs(self, ctx, args, follow=False):
        fmt = args.get("format", "lines").lower()
        if fmt == "text":
            fmt = "lines"
        if fmt not in ("lines", "bytes", "csv", "tsv", "json", "jsonl"):
            raise brick.Fault("invalid_format")
        keys = STREAMS if fmt in ("lines", "bytes") else ("stdout",)
        with self.lock:
            ends = dict(self.length)
            truncated = self.truncated
        if fmt != "bytes":
            ends = {k: self.readable_end(k, v) for k, v in ends.items()}
        if fmt == "bytes" and not follow and not args.get("last") and not getattr(ctx, "log_pipeline", False):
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
                            data=dict(operation=self.id, truncated=truncated, stderr_bytes=ends["stderr"],
                                      **({"format": fmt} if fmt != "lines" else {}),
                                      **({"terminal": True} if self.terminal else {})))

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
