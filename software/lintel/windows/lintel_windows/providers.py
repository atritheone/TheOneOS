"""Windows-specific effects are restricted to a caller's explicit launch grants."""

import ctypes as c
import json
import os
import re
import socket
import subprocess
import threading
import uuid
import winreg
from pathlib import Path

import windows_brick as brick

from .drives import SYSTEM, k
from . import administration
from .files import pinned, translate

GIT = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git/cmd/git.exe"
MAX = 2**20


def result(rows=(), code="done", **meta):
    return dict(items=list(rows), code=code, data=meta)


def inventory(name, a):
    if name == "list windows processes":

        class Entry(c.Structure):
            _fields_ = [
                ("size", c.c_uint),
                ("usage", c.c_uint),
                ("pid", c.c_uint),
                ("heap", c.c_size_t),
                ("module", c.c_uint),
                ("threads", c.c_uint),
                ("parent", c.c_uint),
                ("priority", c.c_long),
                ("flags", c.c_uint),
                ("name", c.c_wchar * 260),
            ]

        k.CreateToolhelp32Snapshot.restype = c.c_void_p
        h = c.c_void_p(k.CreateToolhelp32Snapshot(2, 0))
        try:
            entry = Entry(c.sizeof(Entry))
            ok = k.Process32FirstW(h, c.byref(entry))
            while ok:
                yield dict(
                    pid=entry.pid,
                    parent=entry.parent,
                    name=entry.name,
                    threads=entry.threads,
                    started=administration.creation(entry.pid),
                )
                ok = k.Process32NextW(h, c.byref(entry))
            if c.get_last_error() != 18:
                raise c.WinError(c.get_last_error())
        finally:
            k.CloseHandle(h)
    elif name in ("list windows connections", "read windows system"):
        yield from administration.cim("connections" if name == "list windows connections" else a.get("kind", "system"))
    elif name == "list windows services":
        adv = c.WinDLL("advapi32", use_last_error=True)
        adv.OpenSCManagerW.restype = c.c_void_p
        h = c.c_void_p(adv.OpenSCManagerW(None, None, 4))
        if not h:
            raise c.WinError(c.get_last_error())
        try:

            class Service(c.Structure):
                _fields_ = [
                    ("name", c.c_wchar_p),
                    ("label", c.c_wchar_p),
                    ("status", c.c_uint * 9),
                ]

            buf = c.create_string_buffer(256 * 1024)
            count, resume, need = c.c_uint(), c.c_uint(), c.c_uint()
            while True:
                ok = adv.EnumServicesStatusExW(
                    h,
                    0,
                    0x30,
                    3,
                    buf,
                    len(buf),
                    c.byref(need),
                    c.byref(count),
                    c.byref(resume),
                    None,
                )
                if not ok and (c.get_last_error() != 234 or not count.value):
                    raise c.WinError(c.get_last_error())
                for row in (Service * count.value).from_buffer(buf):
                    state = (
                        "unknown",
                        "stopped",
                        "starting",
                        "stopping",
                        "running",
                        "resuming",
                        "pausing",
                        "paused",
                    )[row.status[1]]
                    yield dict(
                        name=row.name, display=row.label, state=state, pid=row.status[7]
                    )
                if ok:
                    break
        finally:
            adv.CloseServiceHandle(h)
    elif name == "list windows interfaces":
        for index, label in socket.if_nameindex():
            yield dict(index=index, name=label)
    elif name == "list windows disks":
        import shutil

        for root in os.listdrives():
            if k.GetDriveTypeW(root) == 3:
                total, used, free = shutil.disk_usage(root)
                yield dict(drive=root[:2], total=total, used=used, free=free)
    elif name == "read windows registry":
        hive, _, key = a["key"].replace("\\", "/").partition("/")
        if hive not in ("HKCU", "HKLM") or not key:
            raise brick.Fault("invalid_key")
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER if hive == "HKCU" else winreg.HKEY_LOCAL_MACHINE,
            key.replace("/", "\\"),
        ) as h:
            count = winreg.QueryInfoKey(h)[1]
            if count > 2048:
                raise brick.Fault("limit_exceeded")
            for i in range(count):
                field, value, kind = winreg.EnumValue(h, i)
                if re.search(
                    "pass|secret|token|credential|private|key|auth|cookie", field, re.I
                ):
                    value = "[redacted]"
                if isinstance(value, bytes):
                    value = f"[{len(value)} bytes]"
                yield dict(name=field, value=value, type=kind)
    elif name == "read windows events from":
        import xml.etree.ElementTree as xml

        count = a.get("last", 20)
        if not 1 <= count <= 100 or a["channel"] not in (
            "System",
            "Application",
            "Setup",
        ):
            raise brick.Fault("invalid_arguments")
        data = subprocess.check_output(
            [
                SYSTEM / "wevtutil.exe",
                "qe",
                a["channel"],
                "/rd:true",
                "/f:xml",
                "/e:Events",
                f"/c:{count}",
            ],
            stdin=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=15,
        )
        for event in xml.fromstring(data):
            row = event.find("{*}System")
            yield dict(
                id=int(row.findtext("{*}EventID")),
                level=row.findtext("{*}Level"),
                provider=row.find("{*}Provider").get("Name"),
                time=row.find("{*}TimeCreated").get("SystemTime"),
            )
    else:
        raise brick.Fault("provider_unavailable")


class Job:
    """Drain both pipes continuously. Keep at most a MiB per stream."""

    def __init__(self, exe, args, path, timeout):
        self.id = "WIN" + uuid.uuid4().hex[:16]
        self.log = {"stdout": bytearray(), "stderr": bytearray()}
        self.truncated = self.timedout = False
        self.done = threading.Event()
        self.proc = subprocess.Popen(
            [str(exe), *args],
            executable=str(exe),
            cwd=path,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW,
            close_fds=True,
        )
        self.job = None
        try:
            k.CreateJobObjectW.restype = c.c_void_p
            self.job = c.c_void_p(k.CreateJobObjectW(None, None))
            # Kill any descendants if the launcher disappears before watch() can drain them.
            limits = (c.c_uint * 36)()
            limits[4] = 0x2000
            if (not self.job or not k.SetInformationJobObject(self.job, 9, c.byref(limits), c.sizeof(limits))
                    or not k.AssignProcessToJobObject(
                self.job, c.c_void_p(int(self.proc._handle))
            )):
                raise c.WinError(c.get_last_error())
        except Exception:
            self.proc.kill()
            self.proc.wait()
            if self.job:
                k.CloseHandle(self.job)
            raise
        self.lock = threading.Lock()
        threading.Thread(target=self.watch, args=(timeout,), daemon=True).start()

    def drain(self, key):
        with getattr(self.proc, key) as stream:
            while block := stream.read1(65536):
                log = self.log[key]
                remaining = MAX - len(log)
                log.extend(block[:remaining])
                if len(block) > remaining:
                    self.truncated = True

    def stop(self):
        with self.lock:
            if self.job:
                k.TerminateJobObject(self.job, 1)

    def watch(self, timeout):
        threads = [
            threading.Thread(target=self.drain, args=(key,), daemon=True)
            for key in self.log
        ]
        try:
            for thread in threads:
                thread.start()
            try:
                self.proc.wait(timeout)
            except subprocess.TimeoutExpired:
                self.timedout = True
                self.stop()
                self.proc.wait()
        finally:
            with self.lock:
                k.TerminateJobObject(self.job, 1)
                k.CloseHandle(self.job)
                self.job = None
            for thread in threads:
                thread.join()
            self.done.set()

    def report(self, wait=False):
        if wait:
            self.done.wait()
        code = self.proc.returncode
        state = (
            "running"
            if not self.done.is_set()
            else "timed_out"
            if self.timedout
            else "exited"
        )
        row = dict(
            id=self.id,
            state=state,
            exit=code,
            truncated=self.truncated,
            **{k: bytes(v).decode("utf-8", "replace") for k, v in self.log.items()},
        )
        import base64
        for key, raw in self.log.items():
            if b"\0" in raw or row[key].encode("utf8") != raw:
                row[key + "_base64"] = base64.b64encode(raw).decode()
                row[key] = "[binary output]"
        reply = result([row], state, operation=self.id)
        if wait and code:
            reply.update(
                status="timed_out" if self.timedout else "failed",
                code="timed_out" if self.timedout else "nonzero_exit",
            )
        return reply


class Host:
    def __init__(self, volumes):
        self.volumes = volumes
        self.action = json.loads(os.environ.get("LINTEL_ACTION_GRANT", "{}"))
        self.console = False
        self.tools = {}
        self.approval = json.loads(os.environ.get("LINTEL_GIT_APPROVAL", "{}"))
        if not isinstance(self.approval, dict):
            raise ValueError("Invalid Git approval.")
        self.jobs = {}
        self.git_reads = (
            (
                "show history of",
                "show branches in",
                "show changes in",
                "show staged changes in",
                "show conflicts in",
                "show difference in",
            )
            if GIT.is_file()
            else ()
        )
        # Only explicitly granted executables can run. Never search the
        # working directory, take grants from a guest or interpret a shell line.
        for name in os.environ.get("LINTEL_WINDOWS_TOOLS", "").split(";"):
            if name:
                path = Path(name)
                if (
                    path.is_absolute()
                    and path.suffix.lower() == ".exe"
                    and path.is_file()
                ):
                    self.tools[path.stem.casefold()] = path.resolve(strict=True)

    def close(self):
        for job in self.jobs.values():
            job.stop()
            job.done.wait(3)

    def invoke(self, name, a):
        if name in ("stop windows process", "set windows registry"):
            return administration.apply(self, name, a)
        if name == "list windows tools":
            return result(
                [dict(name=tool, path=str(path)) for tool, path in self.tools.items()]
            )
        if name == "launch windows":
            exe = self.tools.get(a["tool"].casefold())
            if not exe:
                raise brick.Fault(
                    "tool_not_granted",
                    "Register the program in LINTEL_WINDOWS_TOOLS first.",
                    status="denied",
                )
            _, _, path = translate(self.volumes, a["path"])
            if len(self.jobs) >= 64:
                self.jobs = {j.id: j for j in self.jobs.values() if not j.done.is_set()}
            if sum(not j.done.is_set() for j in self.jobs.values()) >= 4:
                raise brick.Fault("job_limit")
            front = a.get("front", False)
            if front and (not self.console or a.get("behind")):
                raise brick.Fault("interactive_console_required")
            with pinned(path):
                if not path.is_dir():
                    raise brick.Fault("not_a_tier")
                if front:
                    from .console import ConsoleJob
                    job = ConsoleJob(exe, a.get("arguments", []), path, brick.seconds(a, 60), a["size"])
                    self.jobs[job.id] = job
                    return job.report()
                job = Job(exe, a.get("arguments", []), path, brick.seconds(a, 60))
            self.jobs[job.id] = job
            return job.report(not a.get("behind"))
        if name in (
            "read log",
            "follow log",
            "operation details",
            "stop operation",
            "wait for",
        ):
            job = self.jobs.get(a["target"])
            if not job:
                raise brick.Fault("unknown_operation")
            if name == "stop operation":
                job.stop()
            if name in ("follow log", "wait for", "stop operation"):
                job.done.wait(brick.seconds(a, 30))
            if name in ("follow log", "read log"):
                rows = [
                    dict(stream=k, text=line)
                    for k, v in job.log.items()
                    for line in bytes(v).decode("utf8", "replace").splitlines()
                ]
                return result(rows[-a.get("last", 1000) :], "log")
            return job.report()
        if name == "control windows service":
            service, action = a["service"], a["action"]
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", service) or action not in (
                "start",
                "stop",
                "restart",
            ):
                raise brick.Fault("invalid_arguments")
            state = next(
                (
                    r
                    for r in inventory("list windows services", {})
                    if r["name"] == service
                ),
                None,
            )
            if not state:
                raise brick.Fault("not_found")
            if a.get("preview"):
                return result([{**state, "action": action}], "preview")
            if f"{service}/{action}" != os.getenv("LINTEL_SERVICE_GRANT"):
                raise brick.Fault("approval_required", status="denied")
            import time

            for op in ["stop", "start"] if action == "restart" else [action]:
                subprocess.run(
                    [SYSTEM / "sc.exe", op, service],
                    capture_output=True,
                    timeout=20,
                    check=True,
                )
                for _ in range(100):
                    state = next(
                        r
                        for r in inventory("list windows services", {})
                        if r["name"] == service
                    )
                    if state["state"] == ("running" if op == "start" else "stopped"):
                        break
                    time.sleep(0.2)
                else:
                    raise brick.Fault("timed_out", status="timed_out")
            return result([state])
        return result(inventory(name, a))

    def repository(self, request):
        from .repositories import inspect

        if request["name"] in ("stage", "unstage", "create branch", "switch to branch", "commit staged changes in"):
            from .repositories import mutate
            approval, self.approval = self.approval, {}
            return mutate(GIT, self.volumes, request, approval)
        if request["name"] in ("fetch updates for", "publish branch"):
            from .repositories import transfer

            approval = self.approval
            if not request["args"].get("preview"):
                self.approval = {}
            return transfer(GIT, self.volumes, request, approval)
        if request["name"] not in self.git_reads:
            raise PermissionError()
        return inspect(GIT, self.volumes, request)
