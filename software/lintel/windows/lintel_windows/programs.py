"""Run ordinary Brick Python files in a Windows AppContainer with a private work tree."""

import contextlib
import ctypes as c
import hashlib
import msvcrt
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from windows_brick import Fault
from .console import Startup, Process, H, checked, k
from .roots import APP, DATA, checked_stat
from .locks import exclusive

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
    from .peer import identity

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
    def __init__(self, args, cwd, env, pipes, *, suite=None):
        self.stack = stack = contextlib.ExitStack()
        self.proc = H()
        self.job = H()
        self.pipes = pipes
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
            flags = 0x80404 | (0x08000000 if self.pipes else 0)
            if not self.pipes and sys.stdin.isatty() and sys.stdout.isatty() and sys.stderr.isatty():
                from .console import ConsoleJob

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
            from .drives import discover
            from .files import language
            from .host import Host
            from .roots import mount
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
