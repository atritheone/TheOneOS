"""Windows-specific effects are restricted to a caller's explicit launch grants."""

import ctypes as c
import json
import os
import re
import socket
import subprocess
import time
import winreg

import windows_brick as brick

from .drives import SYSTEM, k
from . import administration
from .files import pinned, translate
from .executables import Resolver, verified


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
        yield from administration.cim(
            "connections" if name == "list windows connections" else a.get("kind", "system")
        )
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
                    yield dict(name=row.name, display=row.label, state=state, pid=row.status[7])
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
                if re.search("pass|secret|token|credential|private|key|auth|cookie", field, re.I):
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


class Host:
    def __init__(self, volumes):
        self.volumes = volumes
        self.action = json.loads(os.environ.get("LINTEL_ACTION_GRANT", "{}"))
        self.console = False
        from .native_jobs import Budget

        self.resolver = Resolver()
        self.budget = Budget()
        self.jobs = {}

    def prune(self, reserve=False):
        now = time.monotonic()
        for key, job in list(self.jobs.items()):
            if job.done.is_set() and hasattr(job, "finished") and (
                now - job.finished >= brick.LIMITS["retention"] or reserve and len(self.jobs) >= 64
            ):
                self.jobs.pop(key).close()

    def page(self, ctx, data, cursor):
        self.prune()
        job = self.jobs.get(data["items"][0]["id"])
        if not job:
            raise brick.Fault("stale_cursor")
        return job.page(ctx, data, cursor)

    def close(self):
        for job in self.jobs.values():
            job.stop()
            if job.done.wait(3) and hasattr(job, "close"):
                job.close()

    def invoke(self, name, a):
        if name in ("stop windows process", "set windows registry"):
            return administration.apply(self, name, a)
        if name == "list windows tools":
            if self.resolver.mode == "off":
                raise brick.Fault("execution_disabled", status="denied")
            return result([dict(name=tool, path=str(path)) for tool, path in self.resolver.grants.items()],
                          mode=self.resolver.mode)
        if name == "launch windows":
            from .native_jobs import Job

            exe, expected = a["_resolved"]
            _, _, path = translate(self.volumes, a["path"])
            self.prune(reserve=True)
            if sum(not j.done.is_set() for j in self.jobs.values()) >= 4:
                raise brick.Fault("job_limit")
            front = a.get("front", False)
            if front and (not self.console or a.get("behind")):
                raise brick.Fault("interactive_console_required")
            with pinned(path), verified(exe, expected):
                if not path.is_dir():
                    raise brick.Fault("not_a_tier")
                if front:
                    from .console import ConsoleJob

                    job = ConsoleJob(exe, a.get("arguments", []), path, brick.seconds(a, 60), a["size"])
                    self.jobs[job.id] = job
                    return job.report()
                try:
                    job = Job(exe, a.get("arguments", []), path, brick.seconds(a, 60),
                              self.resolver.env, self.budget)
                except OSError as exc:
                    code = {740: "elevation_required", 5: "access_denied", 193: "unsupported_executable_type"}
                    raise brick.Fault(code.get(exc.winerror, "launch_failed"), str(exc)) from exc
            self.jobs[job.id] = job
            # Even an immediately completed background launch must return its operation ID.
            return job.report(not a.get("behind"), details=bool(a.get("behind")))
        if name == "stop operation":
            self.jobs[a["target"]].stop()
            return result()
        if name == "control windows service":
            service, action = a["service"], a["action"]
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", service) or action not in (
                "start",
                "stop",
                "restart",
            ):
                raise brick.Fault("invalid_arguments")
            state = next(
                (r for r in inventory("list windows services", {}) if r["name"] == service),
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
                    state = next(r for r in inventory("list windows services", {}) if r["name"] == service)
                    if state["state"] == ("running" if op == "start" else "stopped"):
                        break
                    time.sleep(0.2)
                else:
                    raise brick.Fault("timed_out", status="timed_out")
            return result([state])
        return result(inventory(name, a))
