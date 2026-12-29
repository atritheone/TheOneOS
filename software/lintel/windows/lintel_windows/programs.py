"""Isolated Python programs, background operations and unittest snapshots."""

import base64
import contextlib
import ctypes as c
import hashlib
import json
import msvcrt
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import windows_brick as brick
from windows_brick import (
    ENVIRONMENT,
    Fault,
    MAX_JOBS,
    MAX_LIVE,
    MAX_LOG,
    RETENTION,
    ident,
    persist,
)
from .execution import H, ConsoleJob, InputPipe, Process, Startup, checked
from .files import check_handle, handle, language, pinned
from .storage import APP, DATA, checked_stat, discover, exclusive, k, mount

adv = c.WinDLL("advapi32", use_last_error=True)
user = c.WinDLL("userenv", use_last_error=True)
NAME = "TheOneOS.Lintel.Python"


def sandbox_sid(name=NAME):
    sid = H()
    result = user.CreateAppContainerProfile(name, name, name, None, 0, c.byref(sid))
    if result and (
        result & 0xFFFFFFFF != 0x800700B7
        or user.DeriveAppContainerSidFromAppContainerName(c.c_wchar_p(name), c.byref(sid))
    ):
        raise PermissionError("Windows AppContainer is unavailable")
    ptr = c.c_wchar_p()
    try:
        checked(adv.ConvertSidToStringSidW(sid, c.byref(ptr)))
        return sid, ptr.value
    finally:
        k.LocalFree(ptr)


def grant(folder, sid, writable=False):
    # Only newly created, private directories get this ACL. No source ACL changes.
    from .quick import identity

    ptr = c.c_wchar_p()
    checked(adv.ConvertSidToStringSidW(identity(os.getpid())[0], c.byref(ptr)))
    owner = ptr.value
    k.LocalFree(ptr)
    rights = "FA" if writable else "FRFX"
    sddl = f"D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;{owner})(A;OICI;{rights};;;{sid})"
    descriptor = H()
    checked(adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, c.byref(descriptor), None))
    try:
        checked(adv.SetFileSecurityW(str(folder), 0x80000004, descriptor))
    finally:
        k.LocalFree(descriptor)


def runtime(sid):
    base = Path(sys.base_prefix)
    release = (APP / "lintel_windows/release.json").read_bytes()
    key = hashlib.sha256(
        release
        + sys.version.encode()
        + str(base).encode()
        + (Path(__file__).with_name("program.py")).read_bytes()
        + (Path(__file__).with_name("suite.py")).read_bytes()
        + sid.encode()
    ).hexdigest()[:16]
    dest = DATA / ("runtime-" + key)
    with (DATA / "runtime.lock").open("a+b") as lock:
        exclusive(lock)
        if not dest.exists():
            with tempfile.TemporaryDirectory(dir=DATA) as tmp:
                stage = Path(tmp) / "runtime"
                stage.mkdir()
                grant(stage, sid)
                for pattern in ("python.exe", "*.dll", "LICENSE.txt"):
                    for f in base.glob(pattern):
                        shutil.copyfile(f, stage / f.name)
                ignore = shutil.ignore_patterns("__pycache__", "site-packages", "test", "tests", "idlelib")
                for sub, src in (("DLLs", base / "DLLs"), ("Lib", base / "Lib"), ("packages", APP / "lib")):
                    shutil.copytree(src, stage / sub, ignore=ignore, copy_function=shutil.copyfile)
                shutil.copyfile(Path(__file__).with_name("program.py"), stage / "program.py")
                shutil.copyfile(Path(__file__).with_name("suite.py"), stage / "suite.py")
                stage.rename(dest)
    return dest


def snapshot(root, dest):
    # Resolve only regular files and real directories. Never follow junctions.
    manifest = {}
    total = 0
    for folder, dirs, names in os.walk(root):
        parent = Path(folder)
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__") and not d.startswith(".brick")]
        for name in list(dirs) + names:
            path = parent / name
            relative = path.relative_to(root)
            if (
                (path.is_relative_to(DATA) and not root.is_relative_to(DATA))
                or path.is_relative_to(APP)
                or path.lstat().st_file_attributes & 1024
            ):
                if name in dirs:
                    dirs.remove(name)
                continue
            if name in dirs:
                (dest / relative).mkdir()
                continue
            total += path.stat().st_size
            if total > 512 * 1024**2 or len(manifest) >= 20000:
                raise Fault("workspace_too_large")
            shutil.copyfile(path, dest / relative)
            manifest[relative] = signature(dest / relative)
    return manifest


def signature(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


class Child:
    def __init__(self, args, cwd, env, pipes, *, suite=None, input_handle=None):
        self.stack = stack = contextlib.ExitStack()
        self.proc = H()
        self.job = H()
        self.pipes = pipes
        self.input_handle = input_handle
        try:
            self.suite = suite is not None
            sid, text = sandbox_sid(NAME + ".Unittest" if self.suite else NAME)
            stack.callback(adv.FreeSid, sid)
            runtime_dir = runtime(text)
            self.source = Path(cwd)
            if self.source.resolve() != self.source:
                raise PermissionError()
            self.work = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=DATA)))
            grant(self.work, text, True)
            target = self.work / "cwd"
            target.mkdir()
            self.target = target
            if self.suite:
                suite(self.source, target)
                self.source = None
                self.warning = b"Failed to find real location of " + str(runtime_dir / "python.exe").encode()
                self.launch(runtime_dir, args[0], args[1:], sid, env)
                return
            script = Path(args[0])
            checked_stat(script)
            if script.resolve() != script or script.suffix.casefold() != ".py":
                raise PermissionError()
            if (
                self.source == Path(self.source.anchor)
                or self.source in DATA.parents
                or (self.source.name == "tree" and self.source.parent.parent == DATA)
            ):
                self.before = {}
                self.source = None
            else:
                self.before = snapshot(self.source, target)
            # A virtual root may receive newly created output without staging
            # its protected system tree or the contents of an entire drive.
            if self.source is None and Path(cwd).parent.parent == DATA and Path(cwd).name == "tree":
                self.source = Path(cwd)
            if (
                self.source
                and script.is_relative_to(self.source)
                and script.relative_to(self.source) in self.before
            ):
                program = target / script.relative_to(self.source)
            else:
                home = self.work / "source"
                home.mkdir()
                if script.parent == Path(script.anchor):
                    shutil.copyfile(script, home / script.name)
                else:
                    snapshot(script.parent, home)
                program = home / script.name
            packages = self.work / "packages"
            packages.mkdir()
            from .packages import packages as active_packages

            private = active_packages()
            if private.exists():
                snapshot(private, packages)
            self.warning = b"Failed to find real location of " + str(runtime_dir / "python.exe").encode()
            self.launch(runtime_dir, program, args[1:], sid, env)
        except BaseException:
            stack.close()
            raise

    def launch(self, base, program, args, sid, env):
        streams = []
        with contextlib.ExitStack() as temp:
            for ix, name in enumerate(("stdin", "stdout", "stderr")):
                if ix == 0 and self.input_handle is not None:
                    # The session owns the writer. Close the worker's copy after
                    # creation so EOF and a child's early exit reach both ends.
                    streams.append(self.input_handle)
                    temp.callback(k.CloseHandle, H(self.input_handle))
                    continue
                if self.pipes or (ix == 2 and not sys.stderr.isatty()):
                    a, b = os.pipe()
                    local, remote = (b, a) if ix == 0 else (a, b)
                    temp.callback(os.close, remote)
                    stream = os.fdopen(local, "wb" if ix == 0 else "rb", buffering=0)
                    self.stack.callback(stream.close)
                    setattr(self, name, stream)
                    handle = msvcrt.get_osfhandle(remote)
                else:
                    handle = msvcrt.get_osfhandle(ix)
                old = os.get_handle_inheritable(handle)
                os.set_handle_inheritable(handle, True)
                temp.callback(os.set_handle_inheritable, handle, old)
                streams.append(handle)
            handles = (H * 3)(*streams)
            security = (H * 3)(sid, None, None)
            size = c.c_size_t()
            k.InitializeProcThreadAttributeList(None, 2, 0, c.byref(size))
            attrs = c.create_string_buffer(size.value)
            checked(k.InitializeProcThreadAttributeList(attrs, 2, 0, c.byref(size)))
            temp.callback(k.DeleteProcThreadAttributeList, attrs)
            for kind, value in ((0x20009, security), (0x20002, handles)):
                checked(k.UpdateProcThreadAttribute(attrs, 0, kind, value, c.sizeof(value), None, None))
            si = Startup()
            si.cb = c.sizeof(si)
            si.display[7] = 0x100
            si.stdin, si.stdout, si.stderr = streams
            si.attributes = c.addressof(attrs)
            proc = Process()
            k.CreateJobObjectW.restype = H
            self.job = H(k.CreateJobObjectW(None, None))
            checked(self.job)
            self.stack.callback(k.CloseHandle, self.job)
            limits = (c.c_uint * 36)()
            limits[4] = 0x2000
            if self.suite:
                # JOBOBJECT_EXTENDED_LIMIT_INFORMATION, Windows x64.
                limits[4] |= 0x8 | 0x200
                limits[10] = 8
                limits[30] = 1024 * 1024 * 1024
            checked(k.SetInformationJobObject(self.job, 9, limits, c.sizeof(limits)))
            exe = base / "python.exe"
            line = c.create_unicode_buffer(
                subprocess.list2cmdline(
                    [
                        str(exe),
                        "-I",
                        "-S",
                        "-B",
                        "-u",
                        "-X",
                        "utf8",
                        str(base / ("suite.py" if self.suite else "program.py")),
                        str(program),
                        *args,
                    ]
                )
            )
            env = {
                **{
                    key: os.environ[key]
                    for key in (
                        "SystemRoot",
                        "USERPROFILE",
                        "APPDATA",
                        "LOCALAPPDATA",
                        "USERNAME",
                        "USERDOMAIN",
                        "ProgramData",
                        "ProgramFiles",
                        "SystemDrive",
                    )
                    if key in os.environ and (not self.suite or key in ("SystemRoot", "SystemDrive"))
                },
                "PATH": str(base),
                "TEMP": str(self.work),
                "TMP": str(self.work),
                "HOME": str(self.target),
                **({key: str(self.work) for key in ("USERPROFILE", "APPDATA", "LOCALAPPDATA", "LINTEL_TEST_WORK")}
                   if self.suite else {}),
                **env,
            }
            values = c.create_unicode_buffer("".join(f"{k}={v}\0" for k, v in sorted(env.items())) + "\0")
            flags = 0x80404
            if self.pipes:
                # A Runner worker already has a hidden console. Give only its
                # child a distinct group for a directed Ctrl+Break.
                flags |= subprocess.CREATE_NO_WINDOW if self.suite else subprocess.CREATE_NEW_PROCESS_GROUP
            if not self.pipes and sys.stdin.isatty() and sys.stdout.isatty() and sys.stderr.isatty():
                self.terminal = ConsoleJob(
                    exe,
                    ["-I", "-S", "-B", "-u", "-X", "utf8", str(base / "program.py"), str(program), *args],
                    self.target,
                    600,
                    os.get_terminal_size(),
                    security=security,
                    environment=values,
                )
                self.stack.callback(self.terminal.stop)
                return
            checked(
                k.CreateProcessW(
                    str(exe), line, None, None, 1, flags, values, str(self.target), c.byref(si), c.byref(proc)
                )
            )
            self.proc = H(proc.process)
            self.pid = proc.pid
            self.stack.callback(k.CloseHandle, self.proc)
            thread = H(proc.thread)
            try:
                checked(k.AssignProcessToJobObject(self.job, self.proc))
                checked(k.ResumeThread(thread) != -1)
            except BaseException:
                k.TerminateProcess(self.proc, 1)
                raise
            finally:
                k.CloseHandle(thread)

    def poll(self):
        if k.WaitForSingleObject(self.proc, 0) == 258:
            return None
        return self.wait()

    def wait(self):
        while k.WaitForSingleObject(self.proc, 40) == 258:
            pass
        code = c.c_ulong()
        checked(k.GetExitCodeProcess(self.proc, c.byref(code)))
        return code.value

    def close_job(self):
        k.TerminateJobObject(self.job, 1)

    def finish(self, console=None, root_id=None, publish=True):
        try:
            self.close_job()
            if self.target.resolve() != self.target or checked_stat(self.target).st_file_attributes & 1024:
                raise PermissionError()
            transcript = self.work / "transcript"
            if console and console.screen:
                if transcript.exists() and not checked_stat(transcript).st_file_attributes & 1024:
                    from .screen import safe

                    with transcript.open("rb") as f:
                        for line in f.read(4 * 1024**2).decode("utf8", "replace").splitlines():
                            console.screen.add(safe(line))
                console.screen.previous = None
                console.redraw()
            if publish and not self.suite:
                self.publish(console, root_id)
        finally:
            self.stack.close()

    def publish(self, console, root_id):
        # Only verified ordinary-file changes leave the AppContainer. Retain a
        # before-image and the ordinary Brick permission checks for each path.
        import copy
        import windows_brick as brick

        updates = {}
        missing = set(self.before)

        def inaccessible(error):
            raise error

        for folder, dirs, names in os.walk(self.target, onerror=inaccessible):
            for d in dirs:
                checked_stat(Path(folder) / d)
            for name in names:
                src = Path(folder) / name
                rel = src.relative_to(self.target)
                info = checked_stat(src)
                if info.st_nlink != 1 or src.resolve() != src or os.path.isreserved(name):
                    raise PermissionError()
                missing.discard(rel)
                if signature(src) == self.before.get(rel):
                    continue
                if info.st_size > brick.LIMITS["file"] or len(updates) >= brick.LIMITS["changes"]:
                    raise Fault("change_too_large")
                updates[rel] = src
        # Only propagate verified removals of files present at launch.
        # Missing copies caused by a failed walk never reach this point.
        for rel in sorted(missing):
            if (self.target / rel).exists():
                raise Fault("type_mismatch")
            updates[rel] = None
        if not updates:
            return
        if self.source is None:
            raise Fault("working_tier_required")
        if console:
            ctx = copy.copy(console.ctx)
        else:
            from .host import Host
            from .volumes import LintelContext

            descriptors = discover(["--local"] if root_id == "local" else ["--usb"])
            drives = mount(descriptors)
            if drives[1]["uuid"] != root_id:
                raise Fault("drive_changed")
            host = Host(drives, {"version": "native"}, shared=True)
            ctx = LintelContext(host=host, language=language())
        ctx.cwd = ctx.authorize(self.source)
        ctx.begin()
        tx = brick.Change(ctx, "run")
        for rel, src in updates.items():
            dest = self.source / rel
            ctx.authorize(dest, write=True)
            for parent in reversed(rel.parents):
                path = self.source / parent
                if not path.exists() and path not in tx.changes:
                    tx.put(path, brick.DIRECTORY)
            old = self.before.get(rel)
            if dest.exists():
                if old is None or checked_stat(dest).st_nlink != 1 or signature(dest) != old:
                    raise Fault("stale_revision")
                ctx.record(dest)
                if signature(dest) != old:
                    raise Fault("stale_revision")
            elif old is not None:
                raise Fault("stale_revision")
            tx.put(dest, src.read_bytes() if src is not None else None, replace=old is not None)
        tx.finish()


def spawn(arguments, cwd, environment, pipes):
    return Child(arguments, cwd, environment, pipes)


def foreground(arguments, cwd, environment, console):
    child = spawn(arguments, cwd, environment, False)
    succeeded = False
    try:
        if hasattr(child, "terminal"):
            from .terminal import raw, read_input, emit
            import base64, codecs

            decoder = codecs.getincrementaldecoder("utf8")("replace")
            with raw():
                while True:
                    key = read_input(0.001)
                    reply = child.terminal.exchange(
                        base64.b64encode(key.encode()).decode(), os.get_terminal_size()
                    )
                    emit(decoder.decode(base64.b64decode(reply["output"])))
                    if reply["done"]:
                        succeeded = reply["exit"] == 0
                        return reply["exit"]
        if hasattr(child, "stderr"):
            with child.stderr:
                first = child.stderr.readline(4096)
                if first.rstrip() != child.warning:
                    sys.stderr.buffer.write(first)
                shutil.copyfileobj(child.stderr, sys.stderr.buffer)
        code = child.wait()
        succeeded = code == 0
        return code
    finally:
        child.finish(console, publish=succeeded)


# Background Python jobs


KEY = re.compile(r"J[0-9a-f]{16}")


def worker_identity(pid):
    import psutil

    try:
        return psutil.Process(pid).create_time()
    except psutil.Error:
        return None


def checkpoint(folder, status):
    for attempt in range(10):
        try:
            persist(folder / "status", status)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.01)


def read(folder):
    for attempt in range(10):
        try:
            return read_once(folder)
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.01)


def read_once(folder):
    try:
        record = json.loads((folder / "status").read_bytes())
    except (ValueError, FileNotFoundError):
        return None
    if record["state"] == "running" and (
        not record.get("worker_identity") or worker_identity(record["worker"]) != record["worker_identity"]
    ):
        record["state"] = "lost"
    return record


def worker(folder):
    """This process owns the pipe ends, timeout and process group until exit."""
    spec = json.load(sys.stdin)
    payload = base64.b64decode(spec["input"], validate=True)
    with (
        (folder / "stdout").open("xb", buffering=0) as out,
        (folder / "stderr").open("xb", buffering=0) as err,
    ):
        child = Child(spec["arguments"], spec["cwd"], spec["environment"], pipes=True,
                      input_handle=spec.get("input_handle"))
        status = {
            "id": folder.name,
            "worker": os.getpid(),
            "worker_identity": worker_identity(os.getpid()),
            "pid": child.pid,
            "name": Path(spec["arguments"][0]).name,
            "started": time.time(),
            "state": "running",
            "exit": None,
            "dropped": {"stdout": 0, "stderr": 0},
            "stdout_bytes": 0,
            "stderr_bytes": 0,
            "owner": spec["owner"],
        }
        outputs = {"stdout": out, "stderr": err}
        end = time.monotonic() + spec["duration"]
        reason = None
        readers = []
        feed = None
        try:
            checkpoint(folder, status)

            def pump(name):
                stream = getattr(child, name)
                with stream:
                    first = name == "stderr"
                    while block := (stream.readline(4096) if first else stream.read(32768)):
                        if first:
                            first = False
                            if block.rstrip() == child.warning:
                                continue
                        free = MAX_LOG - status[name + "_bytes"]
                        written = outputs[name].write(block[:free])
                        status[name + "_bytes"] += written
                        status["dropped"][name] += len(block) - written

            readers = [threading.Thread(target=pump, args=(key,)) for key in outputs]
            for thread in readers:
                thread.start()
            feed = None if child.input_handle else InputPipe(child.stdin, payload, False)
            while child.poll() is None:
                if (folder / "interrupt").exists():
                    (folder / "interrupt").unlink(missing_ok=True)
                    if child.poll() is None:
                        k.GenerateConsoleCtrlEvent(1, child.pid)
                if time.monotonic() >= end or (folder / "cancel").exists():
                    reason = "timed_out" if time.monotonic() >= end else "cancelled"
                    break
                time.sleep(0.015)
        finally:
            child.close_job()
            if feed:
                feed.finish()
                if feed.incomplete:
                    status["unsent_bytes"] = feed.pending
            for thread in readers:
                thread.join()
            code = child.wait()
            try:
                child.finish(root_id=folder.parent.parent.name, publish=not reason and code == 0 and not status.get("unsent_bytes"))
            except Exception:
                reason = "failed"
                code = 1
            status.update(state=reason or "exited", exit=code, finished=time.time())
            checkpoint(folder, status)


def public(record):
    return {k: v for k, v in record.items() if k not in ("worker", "worker_identity", "owner")}


class Operations:
    def __init__(self, data, *, shared):
        self.folder = data / "jobs"
        self.folder.mkdir(exist_ok=True, mode=0o700)
        self.owner = "command" if shared else ident("S")
        self.workers = {}
        self.inputs = {}

    def records(self, all_sessions=False):
        found = []
        for path in self.folder.iterdir():
            if not KEY.fullmatch(path.name) or path.is_symlink():
                continue
            record = read(path)
            if record and (all_sessions or record["owner"] == self.owner):
                found.append(record)
        return sorted(found, key=lambda job: job["started"])

    def start(self, frame):
        data = base64.b64decode(frame["input"], validate=True)
        if len(data) > brick.LIMITS["input"] or not frame["environment"].keys() <= set(ENVIRONMENT):
            raise Fault("invalid_arguments")
        with (self.folder / "lock").open("ab") as lock:
            exclusive(lock)
            jobs = self.records(all_sessions=True)
            if sum(j["state"] == "running" for j in jobs) >= MAX_LIVE:
                raise Fault("operation_limit")
            count = len(jobs)
            for job in jobs:
                if job["state"] == "running" or (
                    count < MAX_JOBS and time.time() - job["started"] < RETENTION
                ):
                    continue
                old = self.folder / job["id"]
                if KEY.fullmatch(old.name) and not old.is_symlink():
                    for name in ("status", "cancel", "interrupt", "stdout", "stderr"):
                        (old / name).unlink(missing_ok=True)
                    with contextlib.suppress(OSError):
                        old.rmdir()
                    count -= 1
            folder = self.folder / ident("J")
            folder.mkdir(mode=0o700)
            with contextlib.ExitStack() as clean:
                # Keep live stdin off disk and separate from the private job
                # request. Only this pipe end is inherited alongside stdio.
                startup = subprocess.STARTUPINFO()
                spec = {**frame, "owner": self.owner}
                if frame.get("open_input"):
                    if self.owner == "command":
                        raise Fault("session_required", "Use a persistent session for open input.")
                    reader, writer = os.pipe()
                    clean.callback(os.close, reader)
                    output = os.fdopen(writer, "wb", buffering=0)
                    clean.callback(lambda: folder.name not in self.inputs and output.close())
                    handle = msvcrt.get_osfhandle(reader)
                    os.set_handle_inheritable(handle, True)
                    startup.lpAttributeList = {"handle_list": [handle]}
                    spec.update(input_handle=handle, input="")
                process = subprocess.Popen(
                    [sys.executable, "-I", "-B", "-S", sys.argv[0], "--job-worker", str(folder)],
                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW, startupinfo=startup, close_fds=True,
                )
                self.workers[folder.name] = process
                with process.stdin:
                    process.stdin.write(json.dumps(spec).encode())
                if frame.get("open_input"):
                    self.inputs[folder.name] = InputPipe(output, data, True)
            deadline = time.monotonic() + 30
            while not (record := read(folder)):
                if process.poll() is not None:
                    raise Fault("launch_failed")
                if time.monotonic() > deadline:
                    (folder / "cancel").touch()
                    raise Fault("outcome_unknown")
                time.sleep(0.005)
        return self.report(record)

    def report(self, record):
        row = public(record)
        if row["state"] == "running":
            for stream in ("stdout", "stderr"):
                row[stream + "_bytes"] = (self.folder / row["id"] / stream).stat().st_size
        feed = self.inputs.get(row["id"])
        if feed:
            if row["state"] != "running":
                feed.finish()
            row["input"] = "closed" if feed.closed else "open"
            if feed.incomplete:
                row["unsent_bytes"] = feed.pending
        return row

    def request(self, frame, **_):
        self.workers = {key: p for key, p in self.workers.items() if p.poll() is None}
        for key in list(self.inputs):
            if key not in self.workers:
                self.inputs[key].finish()
                if not (self.folder / key / "status").exists():
                    del self.inputs[key]
        method = frame["method"]
        if method == "start":
            return {"status": "ok", "job": self.start(frame)}
        if method == "list":
            return {"status": "ok", "jobs": list(map(self.report, self.records()))}
        key = frame["job"]
        if not KEY.fullmatch(key):
            raise Fault("job_unavailable")
        folder = self.folder / key
        deadline = time.monotonic() + frame.get("wait_ms", 0) / 1000
        while True:
            row = read(folder)
            if not row or row["owner"] != self.owner:
                raise Fault("job_unavailable")
            if row["state"] != "running" or time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        if method in ("interrupt", "send", "eof"):
            if row["state"] != "running":
                raise Fault("operation_finished")
            if method == "interrupt":
                (folder / "interrupt").touch(exist_ok=True)
            elif key not in self.inputs:
                raise Fault("input_closed", "Run with open input in a persistent session.")
            elif method == "eof":
                self.inputs[key].eof()
            else:
                self.inputs[key].send(base64.b64decode(frame["input"], validate=True))
        if method == "stop" and row["state"] == "running":
            (folder / "cancel").touch(exist_ok=True)
        answer = {"status": "ok", "job": self.report(row)}
        if method == "log":
            stream = frame["stream"]
            if stream not in ("stdout", "stderr"):
                raise Fault("invalid_stream")
            with (folder / stream).open("rb") as handle:
                handle.seek(frame["offset"])
                answer["data"] = base64.b64encode(handle.read(32768)).decode()
        return answer

    def close(self):
        if self.owner != "command":
            for job in self.records():
                if job["state"] == "running":
                    (self.folder / job["id"] / "cancel").touch()
        for feed in self.inputs.values():
            feed.finish()
        for proc in self.workers.values():
            if self.owner != "command":
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=0.4)
            else:
                proc.poll()


# Unittest snapshots


GIT = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git/cmd/git.exe"


@contextlib.contextmanager
def local_reads(exe, root):
    """Pin ordinary local metadata. Do not load project-defined helpers."""
    meta = root / ".git"
    if not meta.is_dir():
        raise brick.Fault("unsupported_repository", "Use an ordinary local checkout.")
    with pinned(meta), contextlib.ExitStack() as stack:
        for key in ("commondir", "config.worktree", "objects/info/alternates", "objects/info/http-alternates"):
            if os.path.lexists(meta / key):
                raise brick.Fault("unsupported_repository", "External or shared Git metadata is unsupported.")
        for key in ("objects", "refs", "HEAD", "index", "packed-refs"):
            if os.path.lexists(meta / key):
                stack.enter_context(pinned(meta / key))
        config = meta / "config"
        h = handle(config, 0x80, share=1)
        stack.callback(k.CloseHandle, h)
        check_handle(h)
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="",
                   GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1")
        keys = subprocess.run([str(exe), "config", "--file", str(config), "--no-includes",
                               "--name-only", "--list", "-z"], cwd=root, env=env, timeout=10,
                              stdin=subprocess.DEVNULL, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        if keys.returncode or any(key.startswith((b"include.", b"includeif.", b"filter.", b"core.worktree",
                b"core.attributesfile", b"core.excludesfile", b"extensions.worktreeconfig", b"diff.external"))
                for key in keys.stdout.lower().split(b"\0")):
            raise brick.Fault("unsupported_repository", "Check Git configuration for external helpers or paths.")
        yield env


def walk(root, folder, tick):
    def fail(error):
        raise error
    for directory, dirs, names in os.walk(folder, onerror=fail):
        tick()
        for d in dirs[:]:
            if d.startswith(".") or d in ("__pycache__", "node_modules", "venv"):
                dirs.remove(d)
            else:
                checked_stat(Path(directory) / d)
        for name in names:
            yield (Path(directory) / name).relative_to(root)


def project_files(root, folder, tick):
    if (root / ".git").exists():
        if not GIT.is_file():
            raise brick.Fault("provider_unavailable", "Git is required to select project inputs.")
        with local_reads(GIT, root) as env:
            listing = subprocess.run(
                [str(GIT), "--no-pager", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=NUL",
                 "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
                cwd=root, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                timeout=15, creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if listing.returncode or len(listing.stdout) > 4 * 1024**2:
                raise brick.Fault("test_inputs_unavailable")
        for item in listing.stdout.split(b"\0"):
            if not item:
                continue
            name = item.decode("utf8")
            rel = Path(name)
            if rel.anchor or ".." in rel.parts or ":" in name:
                raise PermissionError()
            yield rel
        # Include an explicitly selected local suite even when Git ignores it.
        # Only the host may add ignored inputs from elsewhere in this checkout.
        if folder != root:
            with pinned(folder):
                yield from walk(root, folder, tick)
        else:
            for file in root.glob("*.py"):
                if file.name.startswith("test") or file.name.endswith("_test.py"):
                    yield file.relative_to(root)
        for name in os.environ.get("LINTEL_TEST_INPUTS", "").split(os.pathsep):
            if not name:
                continue
            path = Path(name)
            if not path.is_absolute() or ".." in path.parts or ":" in str(path)[2:]:
                raise brick.Fault("invalid_test_input")
            if path == root or not path.is_relative_to(root):
                continue
            with pinned(path):
                if path.is_dir():
                    yield from walk(root, path, tick)
                else:
                    yield path.relative_to(root)
    else:
        yield from walk(root, root, tick)


def stage(ctx, root, target, folder, end):
    def tick():
        ctx.tick()
        if time.monotonic() >= end:
            raise brick.Fault("timed_out", status="timed_out")

    (target / folder.relative_to(root)).mkdir(parents=True, exist_ok=True)
    total = 0
    seen = set()
    for rel in project_files(root, folder, tick):
        tick()
        if rel in seen:
            continue
        seen.add(rel)
        if len(seen) > 20000:
            raise brick.Fault("workspace_too_large")
        if (any(p.startswith(".") for p in rel.parts) or rel.suffix.lower() in (".pyc", ".pem", ".key", ".pfx", ".p12")
                or "credentials" in rel.name.casefold()):
            continue
        path = root / rel
        if path.is_relative_to(DATA) or path.is_relative_to(APP):
            raise PermissionError()
        try:
            with pinned(path):
                info = checked_stat(path)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
                    raise brick.Fault("unsupported_test_input", path=rel.as_posix())
                total += info.st_size
                if total > 512 * 1024**2:
                    raise brick.Fault("workspace_too_large")
                dest = target / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                with path.open("rb") as src, dest.open("xb") as out:
                    remaining = info.st_size
                    while remaining:
                        tick()
                        part = src.read(min(remaining, 1024**2))
                        if not part:
                            raise brick.Fault("stale_revision")
                        out.write(part)
                        remaining -= len(part)
                    if src.read(1) or path.stat().st_mtime_ns != info.st_mtime_ns:
                        raise brick.Fault("stale_revision")
        except FileNotFoundError:
            if path.exists():
                raise
            # A tracked deletion is absent in the working tree.
            continue


def capture(ctx, child, end):
    output = [bytearray(), bytearray()]
    truncated = threading.Event()

    def drain(stream, buf):
        while data := stream.read(16384):
            buf.extend(data)
            if len(buf) > 256 * 1024:
                del buf[:-256 * 1024]
                truncated.set()

    threads = []
    try:
        child.stdin.close()
        for stream, buf in zip((child.stdout, child.stderr), output):
            t = threading.Thread(target=drain, args=(stream, buf))
            t.start()
            threads.append(t)
        while child.poll() is None:
            ctx.tick()
            if time.monotonic() >= end:
                raise brick.Fault("timed_out", status="timed_out")
            time.sleep(0.025)
        code = child.wait()
    finally:
        child.close_job()
        for t in threads:
            t.join()
        child.finish(publish=False)
    stdout, stderr = (b.decode("utf8", "replace") for b in output)
    stderr = stderr.removeprefix(child.warning.decode() + "\n")
    log, marker, raw = stdout.rpartition("\n@unittest ")
    if not marker or code not in (0, 1, 5):
        raise brick.Fault("test_runner_failed", (stderr or stdout or "No test receipt.")[-1500:], exit=code)
    try:
        report = json.loads(raw.strip())
        counts = ("tests", "passed", "failed", "errors", "expected_failures", "unexpected_successes", "skipped")
        if (not all(type(report[k]) is int and report[k] >= 0 for k in counts)
                or not isinstance(report["problems"], list) or not isinstance(report["skips"], list)
                or not all(isinstance(row, dict) for row in report["problems"] + report["skips"])):
            raise ValueError()
    except (ValueError, KeyError, TypeError, RecursionError):
        raise brick.Fault("test_runner_failed", "Invalid unittest result.", exit=code) from None
    if truncated.is_set():
        report["output_truncated"] = True
    if len(log) + len(stderr) > 1500:
        report["output_truncated"] = True
    if log or stderr:
        report["output"] = (log + stderr)[-1500:]
    return code, report


def run_suite(ctx, args):
    ctx.failures = []
    target = ctx.resolve(args["path"])
    folder = target.parent if target.is_file() else target
    root = getattr(ctx, "workspace", getattr(ctx, "test_root", ctx.cwd))
    if hasattr(ctx, "test_root") and not folder.is_relative_to(root):
        root = ctx.cwd if folder.is_relative_to(ctx.cwd) else folder
    if (not folder.is_relative_to(root) or not folder.is_dir()
            or any(part.startswith(".") for part in folder.relative_to(root).parts)):
        raise brick.Fault("test_directory_required", "Use a test directory or a Python test file.")
    if target != folder:
        if (target.suffix != ".py" or not (target.name.startswith("test") or target.name.endswith("_test.py"))
                or target.name.startswith(".")):
            raise brick.Fault("invalid_test_file", "Choose test*.py or *_test.py.")
        if "matching" in args:
            raise brick.Fault("conflicting_clauses", "Use matching with a directory or specify a single file.")
    matching = args.get("matching", "*.py")
    if not matching or any(c in matching for c in "/\\:"):
        raise brick.Fault("invalid_test_pattern", "Match Python test file names only.")
    if not any(c in matching for c in "*?["):
        matching = "*" + matching + "*"
    duration = brick.seconds(args, 120)
    end = time.monotonic() + duration
    child = Child([target.relative_to(root).as_posix(), matching], root, {}, True,
                  suite=lambda source, target: stage(ctx, source, target, folder, end))
    code, report = capture(ctx, child, end)
    if report["skipped"] and not any(report[k] for k in (
            "passed", "failed", "errors", "expected_failures", "unexpected_successes")):
        return brick.result([report], "tests_skipped", status="partial", schema="test")
    if not report["tests"] and not report["errors"]:
        raise brick.Fault("no_tests", "No unittest cases discovered.")
    ctx.failures = report["problems"]
    failed = bool(code or report["errors"] or report["failed"] or report["unexpected_successes"])
    return brick.result([report], "tests_failed" if failed else "tests_passed",
                        status="failed" if failed else "ok", schema="test")
