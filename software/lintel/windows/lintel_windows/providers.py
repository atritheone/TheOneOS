"""Dispatch Windows operations in the calling Brick process."""

import ctypes as c
import json
import os
import re
import socket
import subprocess
import sys
import time
import uuid
import winreg
from contextlib import ExitStack
from pathlib import Path

import windows_brick as brick
from . import files
from .execution import CONTROLS, Budget, ConsoleJob, Job, Resolver, result, verified
from .files import pinned, translate
from .storage import SYSTEM, k

CLASSES = {
    "system": ("Win32_OperatingSystem", "Caption Version BuildNumber OSArchitecture LastBootUpTime"),
    "computer": ("Win32_ComputerSystem", "Manufacturer Model TotalPhysicalMemory NumberOfLogicalProcessors"),
    "processors": ("Win32_Processor", "DeviceID Name NumberOfCores NumberOfLogicalProcessors"),
    "memory": (
        "Win32_OperatingSystem",
        "TotalVisibleMemorySize FreePhysicalMemory TotalVirtualMemorySize FreeVirtualMemory",
    ),
    "connections": (
        "MSFT_NetTCPConnection",
        "LocalAddress LocalPort RemoteAddress RemotePort State OwningProcess",
    ),
}
PTR = c.c_void_p


def cim(kind):
    """Use IWbemServices directly. No user-provided WQL, remoting or method calls."""
    if kind not in CLASSES:
        raise brick.Fault("invalid_class")
    ole, auto = c.OleDLL("ole32"), c.WinDLL("oleaut32")
    auto.SysAllocString.restype = PTR

    def method(obj, slot, *types, result=c.HRESULT):
        table = c.cast(obj, c.POINTER(c.POINTER(PTR)))[0]
        return c.WINFUNCTYPE(result, PTR, *types)(table[slot])

    def release(obj):
        method(obj, 2, result=c.c_ulong)(obj)

    def guid(text):
        return c.create_string_buffer(uuid.UUID(text).bytes_le)

    with ExitStack() as stack:
        ole.CoInitializeEx(None, 0)
        stack.callback(c.WinDLL("ole32").CoUninitialize)

        def string(text):
            value = PTR(auto.SysAllocString(c.c_wchar_p(text)))
            if not value:
                raise MemoryError()
            stack.callback(auto.SysFreeString, value)
            return value

        locator, services, rows = PTR(), PTR(), PTR()
        ole.CoCreateInstance(
            guid("4590f811-1d3a-11d0-891f-00aa004b2e24"),
            None,
            1,
            guid("dc12a687-737f-11cf-884d-00aa004b2e24"),
            c.byref(locator),
        )
        stack.callback(release, locator)
        namespace = r"ROOT\StandardCimv2" if kind == "connections" else r"ROOT\CIMV2"
        method(locator, 3, PTR, PTR, PTR, PTR, c.c_long, PTR, PTR, PTR)(
            locator, string(namespace), None, None, None, 128, None, None, c.byref(services)
        )
        stack.callback(release, services)
        ole.CoSetProxyBlanket(services, 10, 0, None, 3, 3, None, 0)
        name, fields = CLASSES[kind]
        query = "SELECT " + fields.replace(" ", ",") + " FROM " + name
        method(services, 20, PTR, PTR, c.c_long, PTR, PTR)(
            services, string("WQL"), string(query), 0x30, None, c.byref(rows)
        )
        stack.callback(release, rows)
        advance = method(rows, 4, c.c_long, c.c_ulong, PTR, PTR, result=c.c_long)
        for _ in range(8193):
            obj, count = PTR(), c.c_ulong()
            code = advance(rows, 3000, 1, c.byref(obj), c.byref(count))
            if code == 1 and not count.value:
                return
            if code != 0 or count.value != 1:
                raise brick.Fault("timed_out" if code == 0x40004 else "cim_failed")
            record = {}
            try:
                get = method(obj, 4, c.c_wchar_p, c.c_long, PTR, PTR, PTR)
                for field in fields.split():
                    value, dtype = c.create_string_buffer(24), c.c_long()
                    get(obj, field, 0, value, c.byref(dtype), None)
                    try:
                        vt = c.c_ushort.from_buffer(value).value
                        if vt in (0, 1):
                            v = None
                        elif vt == 8:
                            v = c.wstring_at(PTR.from_buffer(value, 8))
                            if dtype.value in (20, 21):
                                v = int(v)
                        elif vt in (2, 3, 17, 18, 19):
                            v = (
                                {2: c.c_short, 3: c.c_long, 17: c.c_ubyte, 18: c.c_ushort, 19: c.c_ulong}[vt]
                                .from_buffer(value, 8)
                                .value
                            )
                            if dtype.value == 19:
                                v &= 0xFFFFFFFF
                        else:
                            raise brick.Fault("unsupported_cim_type")
                        record[field] = v
                    finally:
                        auto.VariantClear(value)
            finally:
                release(obj)
            if _ >= 8192:
                raise brick.Fault("limit_exceeded")
            yield record


def started(handle):
    values = (c.c_ulonglong * 4)()
    if not k.GetProcessTimes(handle, *(c.byref(values, i * 8) for i in range(4))):
        raise c.WinError(c.get_last_error())
    return str(values[0])


def creation(pid):
    k.OpenProcess.restype = PTR
    handle = PTR(k.OpenProcess(0x1000, 0, pid))
    if handle:
        try:
            return started(handle)
        except OSError:
            return None
        finally:
            k.CloseHandle(handle)


def apply(host, name, args):
    preview = args.get("preview", False)

    def approve(target):
        grant, host.action = host.action, {}
        if not grant or grant != {"action": name, **target}:
            raise brick.Fault("approval_required", status="denied")

    if name == "stop windows process":
        pid = args["pid"]
        if not 4 < pid < 2**32 or pid in (os.getpid(), os.getppid()):
            raise PermissionError()
        k.OpenProcess.restype = PTR
        handle = PTR(k.OpenProcess(0x101000 | (0 if preview else 1), 0, pid))
        if not handle:
            raise c.WinError(c.get_last_error())
        try:
            target = dict(pid=pid, started=started(handle))
            if args["started"] != target["started"]:
                raise brick.Fault("stale_process")
            if preview:
                return result([target], "preview")
            approve(target)
            critical = c.c_int()
            if not k.IsProcessCritical(handle, c.byref(critical)) or critical.value:
                raise PermissionError()
            if not k.TerminateProcess(handle, 1):
                raise c.WinError(c.get_last_error())
            if k.WaitForSingleObject(handle, 5000):
                raise brick.Fault("outcome_unknown", status="partial")
            return result([target], "stopped")
        finally:
            k.CloseHandle(handle)

    key, field, value = args["key"], args["field"], args["value"]
    if (
        not re.fullmatch(r"HKCU/Software/(?:[\w .-]+/)*[\w .-]+", key)
        or any(s.casefold() in {"microsoft", "policies", "classes", ".", ".."} for s in key.split("/"))
        or not re.fullmatch(r"[\w .-]{1,128}", field)
        or len(value) > 4096
        or "\0" in value
    ):
        raise PermissionError()
    access = winreg.KEY_QUERY_VALUE | (0 if preview else winreg.KEY_SET_VALUE)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key[5:].replace("/", "\\"), 0, access) as h:
        def state():
            try:
                old, kind = winreg.QueryValueEx(h, field)
            except FileNotFoundError:
                return "absent"
            if kind != winreg.REG_SZ:
                raise brick.Fault("type_mismatch")
            return brick.digest(old.encode())

        target = dict(key=key, field=field, before=state(), after=brick.digest(value.encode()))
        if preview:
            return result([target], "preview")
        approve(target)
        if state() != target["before"]:
            raise brick.Fault("stale_revision")
        winreg.SetValueEx(h, field, 0, winreg.REG_SZ, value)
        if state() != target["after"]:
            raise brick.Fault("outcome_unknown", status="partial")
        return result([target], "updated")


# Windows information and actions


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
                    started=creation(entry.pid),
                )
                ok = k.Process32NextW(h, c.byref(entry))
            if c.get_last_error() != 18:
                raise c.WinError(c.get_last_error())
        finally:
            k.CloseHandle(h)
    elif name in ("list windows connections", "read windows system"):
        yield from cim(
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
            return apply(self, name, a)
        if name == "list windows tools":
            if self.resolver.mode == "off":
                raise brick.Fault("execution_disabled", status="denied")
            return result([dict(name=tool, path=str(path)) for tool, path in self.resolver.grants.items()],
                          mode=self.resolver.mode)
        if name == "launch windows":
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
                    job = ConsoleJob(exe, a.get("arguments", []), path, brick.seconds(a, 60), a["size"])
                    self.jobs[job.id] = job
                    return job.report()
                try:
                    duration = brick.seconds(a, 60, maximum=brick.duration_limit(self, name, a))
                    job = Job(exe, a.get("arguments", []), path, duration,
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


# Native provider dispatch


MAX = 40 * 1024 * 1024


def mapping(descriptors):
    volumes = {}
    extra = 3
    for desc, _, fs in descriptors:
        if desc[1] == "T":
            continue
        number = 2 if desc[1] == "W" else extra
        extra += desc[1] == "D"
        root = Path(desc[0] + ":\\")
        if fs.upper() == "NTFS" and k.GetDriveTypeW(str(root)) == 3:
            volumes[number] = root, desc[4:]
    return volumes


class Native:
    transferred = 0
    metrics = None
    reserved = None

    def __init__(self, descriptors):
        self.host = Host(mapping(descriptors))
        self.host.console = sys.stdout.isatty()
        self.reservations = {}
        self.held = {}
        self.features = self.call("hello")

    def call(self, op, **args):
        before = time.perf_counter()
        try:
            return self.invoke(op, args)
        finally:
            if self.metrics is not None:
                cost = self.metrics.setdefault(op, dict(calls=0, ms=0, bytes=0))
                cost["calls"] += 1
                cost["ms"] += (time.perf_counter() - before) * 1000
                if op == "stage":
                    cost["bytes"] += len(args["payload"])
                elif op == "prepare_tree":
                    cost["bytes"] += sum(len(data) for _, data, _ in args["entries"] if data is not None)

    def invoke(self, op, args):
        host = self.host
        volumes = host.volumes
        limit = os.getenv("LINTEL_WINDOWS_ROOT")
        if limit:
            limit = Path(limit).resolve(strict=True)
        if limit:
            paths = [args[f] for f in ("path", "target", "scratch") if f in args]
            paths.extend(args.get("records", {}))
            if op == "windows" and args.get("name") == "launch windows":
                paths.append(args["args"]["path"])
            for name in paths:
                if not files.translate(volumes, name)[2].is_relative_to(limit):
                    raise PermissionError()
        if op == "hello":
            value = dict(
                protocol=1,
                readers=max(1, min(4, int(os.environ.get("LINTEL_READERS", "4")))),
                writers=False,
                batch_reads=os.getenv("LINTEL_READERS") in ("2", "4"),
                routes={1: "native root", **{n: "native fixed NTFS" for n in volumes}},
                worker_idle_seconds=300,
                worker_limit=1,
                journal_versions=[1, 2, 3],
                limited=bool(limit),
                measure=os.getenv("LINTEL_MEASURE_IO") == "1",
                python=sys.version.split()[0],
                drives=list(volumes),
                staging=True,
                files=files.FILES,
                pipeline=files.PIPELINE,
                pack=True,
                copy_files=True,
                edit_source=True,
                reducers=files.REDUCERS,
                tools=sorted(host.resolver.grants),
            )
        elif op == "console_io" and host.console:
            job = host.jobs[args["target"]]
            value = job.exchange(args["data"], args["size"])
            if value["done"]:
                del host.jobs[job.id]
        elif op == "poll_job":
            job = host.jobs[args["target"]]
            value = job.report(True) if job.done.wait(0.04) else None
        elif op == "edit_source":
            value = files.edit_source(volumes, **args)
        elif op == "copy_files":
            value = files.copy_files(volumes, **args)
        elif op == "pack":
            value = files.pack(volumes, **args)
        elif op == "pipeline":
            value = files.pipeline(volumes, cancel=self.ctx.cancel, **args)
        elif op == "files":
            value = files.run(volumes, args)
        elif op == "prepare_tree":
            self.reserved, value = files.prepare(volumes, held=self.held, **args)
        elif op == "publish_tree":
            if not self.reserved or self.reserved[:2] != (args["target"], args["scratch"]):
                raise PermissionError()
            owned, self.reserved = self.reserved, None
            value = files.publish(volumes, owned, self.held)
        elif op == "stage":
            value = files.stage_file(volumes, self.reservations, self.held, **args)
        elif op == "commit_file":
            value = files.commit_file(volumes, self.reservations, self.held, **args)
        elif op == "verify":
            value = files.verify(volumes, args["records"])
        elif op == "windows":
            value = host.invoke(args["name"], args["args"])
        else:
            raise ValueError("unsupported operation")
        return value

    def console_job(self, ctx, request):
        import base64
        from .terminal import ENTER, LEAVE, emit, raw, read_input

        target = None
        old = raw()
        old.__enter__()
        try:
            emit(LEAVE)
            request["size"] = list(os.get_terminal_size())
            job = self.call("windows", name="launch windows", args=request)
            target = job["items"][0]["id"]
            while True:
                ctx.tick()
                chunk = read_input(0).encode("utf8")
                reply = self.call(
                    "console_io",
                    target=target,
                    size=list(os.get_terminal_size()),
                    data=base64.b64encode(chunk).decode(),
                )
                view = memoryview(base64.b64decode(reply["output"], validate=True))
                while view:
                    view = view[os.write(1, view) :]
                if reply["done"]:
                    target = None
                    if reply["timedout"]:
                        raise brick.Fault("timed_out", status="timed_out")
                    code = reply["exit"]
                    return brick.result(
                        [], "nonzero_exit" if code else "exited", status="failed" if code else "ok", exit=code
                    )
        finally:
            old.__exit__(None, None, None)
            emit(ENTER)
            if ctx.host.console and ctx.host.console.screen:
                ctx.host.console.screen.previous = None
                ctx.host.console.redraw()
            if target:
                self.call("windows", name="stop operation", args={"target": target})

    def operation(self, ctx, name, target, args):
        self.host.prune()
        job = self.host.jobs.get(target)
        if not job or not hasattr(job, "finished"):
            raise brick.Fault("unknown_operation")
        if name == "stop operation":
            job.stop()
        if name in ("wait for", "follow log", "stop operation"):
            end = time.monotonic() + brick.seconds(args)
            while not job.done.is_set() and time.monotonic() < end:
                ctx.tick()
                if name == "follow log" and job.length != job.offset:
                    break
                if (name != "stop operation" and getattr(ctx, "yield_foreground", None)
                        and ctx.yield_foreground()):
                    return brick.Result(**job.report(details=True))
                job.done.wait(0.04)
        if name in ("read its log", "read log", "follow log"):
            return job.logs(ctx, args, follow=name == "follow log")
        return brick.Result(**job.report(details=name == "operation details"))

    def provide(self, ctx, step, args, incoming):
        name = step.name
        ctx.native_page = self.host.page
        if name == "find windows tool":
            exe, _, _ = self.host.resolver.prepare(ctx, args)
            return brick.result([dict(name=exe.stem, path=str(exe))], "resolved")
        if step.spec.family == "windows":
            request = dict(args)
            if name == "launch windows":
                if hasattr(ctx, "connector_policy"):
                    prepared = getattr(ctx, "prepared_launch", None)
                    if not prepared or prepared[0] is not step or getattr(ctx, "disconnected", False):
                        raise brick.Fault("launch_not_authorised", status="denied")
                    exe, cwd, expected = prepared[1]
                    ctx.prepared_launch = None
                else:
                    exe, cwd, expected = self.host.resolver.prepare(ctx, args)
                request["_resolved"] = (exe, expected)
                if args.get("front") and (not ctx.gui or args.get("behind")):
                    raise brick.Fault("interactive_console_required")
                request["path"] = ctx.display(cwd)
                if args.get("front"):
                    return self.console_job(ctx, request)
                if not args.get("behind"):
                    launched = self.call("windows", name=name, args={**request, "behind": True})
                    target = launched["items"][0]["id"]
                    try:
                        while True:
                            ctx.tick()
                            job = self.call("poll_job", target=target)
                            if job is not None:
                                return brick.Result(**job)
                            if getattr(ctx, "yield_foreground", None) and ctx.yield_foreground():
                                return brick.Result(**self.host.jobs[target].report(details=True))
                    except brick.Fault:
                        self.host.jobs[target].stop("cancelled")
                        raise
            return brick.Result(**self.call("windows", name=name, args=request))
        if name == "session operations" and (hasattr(ctx, "connector_policy") or self.host.jobs):
            self.host.prune()
            rows = [j.report(details=True)["items"][0] for j in self.host.jobs.values() if hasattr(j, "finished")]
            if not hasattr(ctx, "connector_policy"):
                rows.extend(brick.job_request(ctx, "list")["jobs"])
            return brick.result(rows, "operations")
        if name in CONTROLS or name == "read its log":
            target = args.get("target")
            if name == "read its log" or args.get("it"):
                if len(incoming) == 1:
                    target = incoming[0].get("id")
            if str(target).startswith("WIN") or hasattr(ctx, "connector_policy"):
                return self.operation(ctx, name, target, args)
        if "complete_lines" in args:
            return NotImplemented
        if (
            not getattr(ctx, "read_to_value", False)
            or hasattr(ctx, "workspace")
            or (getattr(ctx, "project_batch", False) and step.spec.family == "files")
            or incoming
            or ctx.versions
            or ctx.demand
        ):
            return NotImplemented
        if (
            name not in self.features["files"]
            or args.get("each")
            or args.get("streaming")
            or name == "read"
            and (args.get("format") in ("json", "jsonl", "toml", "records") or args.get("rows"))
        ):
            return NotImplemented
        path = ctx.lexical_path(args.get("path", "."))
        number = ctx.drive(path)
        if number not in self.features["drives"]:
            return NotImplemented
        ctx._scope(path, metadata=True)
        started = time.monotonic()
        before = self.transferred
        data = self.call(
            "files",
            name=name,
            args=args,
            path=ctx.display(path),
            fields=None if ctx.path_fields is None else sorted(ctx.path_fields),
            hidden=getattr(ctx, "revealed", False),
            cwd=ctx.display(),
        )
        counters = data.pop("counters", None)
        if ctx.metrics is not None:
            ctx.metrics.update(counters or {})
            ctx.metrics.update(
                route="windows",
                provider_ms=round((time.monotonic() - started) * 1000, 3),
                provider_bytes=self.transferred - before,
                provider_batches=1,
            )
        if data.pop("shared_required", False):
            return NotImplemented
        for key, stamp in data.pop("observations", {}).items():
            drive, _, rel = key.partition("/")
            ctx.record(ctx.drives[int(drive)] / rel, ("win", *stamp))
        ctx.tick(data.pop("bytes", 0), data.pop("entries", 0))
        ctx.tick()
        return brick.Result(**data)
