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
from .execution import (CONTROLS, INPUT_CONTROLS, LAUNCH, Budget, ConsoleJob, Job, Resolver, native_step,
                        detached, environment_block, identity, private_utf8, restore_console, result, verified)
from .files import pinned
from .storage import SYSTEM, k

CLASSES = {
    "system": ("Win32_OperatingSystem", "Caption Version BuildNumber OSArchitecture LastBootUpTime"),
    "computer": ("Win32_ComputerSystem", "Manufacturer Model TotalPhysicalMemory NumberOfLogicalProcessors"),
    "processors": ("Win32_Processor", "DeviceID Name NumberOfCores NumberOfLogicalProcessors"),
    "memory": (
        "Win32_OperatingSystem",
        "TotalVisibleMemorySize FreePhysicalMemory TotalVirtualMemorySize FreeVirtualMemory",
    ),
    "graphics": ("Win32_VideoController", "Name AdapterRAM DriverVersion CurrentHorizontalResolution CurrentVerticalResolution"),
    "startup": ("Win32_StartupCommand", "Name Location User"),
    "tasks": ("MSFT_ScheduledTask", "TaskName TaskPath State"),
    "users": ("Win32_UserAccount", "Name Domain SID Disabled Lockout"),
    "routes": ("MSFT_NetRoute", "InterfaceIndex DestinationPrefix NextHop RouteMetric AddressFamily"),
    "neighbors": ("MSFT_NetNeighbor", "InterfaceIndex IPAddress LinkLayerAddress State"),
    "profiles": ("MSFT_NetConnectionProfile", "Name InterfaceAlias InterfaceIndex NetworkCategory IPv4Connectivity IPv6Connectivity"),
    "firewall": ("MSFT_NetFirewallProfile", "Name Enabled DefaultInboundAction DefaultOutboundAction"),
    "volumes": ("MSFT_Volume", "DriveLetter FileSystem FileSystemLabel Size SizeRemaining HealthStatus"),
    "partitions": ("MSFT_Partition", "DiskNumber PartitionNumber DriveLetter Size Offset IsBoot IsSystem"),
    "adapters": ("MSFT_NetAdapter", "Name InterfaceDescription InterfaceIndex InterfaceOperationalStatus ReceiveLinkSpeed TransmitLinkSpeed"),
    "addresses": ("MSFT_NetIPAddress", "InterfaceIndex InterfaceAlias IPAddress AddressFamily PrefixLength"),
    "udp": ("MSFT_NetUDPEndpoint", "LocalAddress LocalPort OwningProcess"),
    "connections": (
        "MSFT_NetTCPConnection",
        "LocalAddress LocalPort RemoteAddress RemotePort State OwningProcess",
    ),
}
PTR = c.c_void_p


NAMESPACES = {
    "tasks": r"ROOT\Microsoft\Windows\TaskScheduler",
    "partitions": r"ROOT\Microsoft\Windows\Storage",
    "volumes": r"ROOT\Microsoft\Windows\Storage",
    **dict.fromkeys(("adapters", "addresses", "connections", "udp", "routes", "neighbors", "profiles", "firewall"),
                    r"ROOT\StandardCimv2"),
}


def cim_value(auto, value, dtype):
    """Copy a scalar or one-dimensional SAFEARRAY before VariantClear."""
    vt = c.c_ushort.from_buffer(value).value
    if vt in (0, 1):
        return None
    tag = vt & ~0x2000
    scalar = {2: c.c_short, 3: c.c_long, 4: c.c_float, 5: c.c_double, 8: PTR, 11: c.c_short,
              16: c.c_byte, 17: c.c_ubyte, 18: c.c_ushort, 19: c.c_ulong, 20: c.c_longlong, 21: c.c_ulonglong}
    item = scalar.get(tag)
    if item is None:
        raise brick.Fault("unsupported_cim_type", "Select scalar properties or arrays of scalar values.")

    def convert(raw):
        if tag == 8:
            if not raw:
                return ""
            raw = c.wstring_at(raw)
            if dtype & 0xfff in (20, 21):
                return int(raw)
        if tag == 11:
            return bool(raw)
        if dtype & 0xfff == 19:
            return raw & 0xffffffff
        return raw

    if not vt & 0x2000:
        return convert(item.from_buffer(value, 8).value)
    array = PTR.from_buffer(value, 8)
    if not array:
        return []
    if auto.SafeArrayGetDim(array) != 1 or auto.SafeArrayGetElemsize(array) != c.sizeof(item):
        raise brick.Fault("unsupported_cim_type")
    low, high = c.c_long(), c.c_long()
    if auto.SafeArrayGetLBound(array, 1, c.byref(low)) or auto.SafeArrayGetUBound(array, 1, c.byref(high)):
        raise brick.Fault("cim_failed")
    length = high.value - low.value + 1
    if not 0 <= length <= 65536:
        raise brick.Fault("limit_exceeded")
    data = c.POINTER(item)()
    if auto.SafeArrayAccessData(array, c.byref(data)):
        raise brick.Fault("cim_failed")
    try:
        return [convert(data[i]) for i in range(length)]
    finally:
        auto.SafeArrayUnaccessData(array)


def cim(kind, fields=None, namespace=None):
    """Read local WMI properties. Accept identifiers, never WQL text, methods or remote hosts."""
    local_users = fields is None and kind.casefold() == "users"
    if fields is None:
        kind = kind.casefold()
        if kind not in CLASSES:
            raise brick.Fault("invalid_class", "Use help 'read windows system' for available views.")
        name, columns = CLASSES[kind]
        namespace = NAMESPACES.get(kind, r"ROOT\CIMV2")
        fields = columns.split()
    else:
        name = kind
        namespace = (namespace or r"ROOT\CIMV2").replace("/", "\\")
        fields = [key for f in fields for key in re.split(r"[\s,]+", f.strip()) if key]
        if (not re.fullmatch(r"[A-Za-z][A-Za-z_0-9]{0,127}", name)
                or not re.fullmatch(r"(?i)root(?:\\[a-z0-9_]{1,64}){1,8}", namespace)):
            raise brick.Fault("invalid_class", "Use a local class name and a namespace such as ROOT/CIMV2.")
        # Enumerating this provider can start MSI repair operations.
        if name.casefold() == "win32_product":
            raise brick.Fault("unsupported_class", "Use the uninstall registry keys to list installed products.")
        if (not 1 <= len(fields) <= 64 or len({key.casefold() for key in fields}) != len(fields)
                or any(not re.fullmatch(r"[A-Za-z][A-Za-z_0-9]{0,127}", key) for key in fields)):
            raise brick.Fault("invalid_field", "Select up to 64 distinct CIM property names.")
    try:
        yield from cim_rows(name, fields, namespace, local_users=local_users)
    except OSError as exc:
        code = (getattr(exc, "winerror", 0) or 0) & 0xffffffff
        reason = {0x80041010: "invalid_class", 0x8004100e: "invalid_namespace", 0x80041017: "invalid_field",
                  0x80041002: "invalid_field", 0x80041003: "access_denied", 0x80070005: "access_denied"}
        raise brick.Fault(reason.get(code, "cim_failed"), f"{name} in {namespace} - 0x{code:08X}") from None


def cim_rows(name, fields, namespace, *, local_users=False):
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
        method(locator, 3, PTR, PTR, PTR, PTR, c.c_long, PTR, PTR, PTR)(
            locator, string(namespace), None, None, None, 128, None, None, c.byref(services)
        )
        stack.callback(release, services)
        ole.CoSetProxyBlanket(services, 10, 0, None, 3, 3, None, 0)
        query = "SELECT " + ",".join(fields) + " FROM " + name
        if local_users:
            query += " WHERE LocalAccount = TRUE"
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
            if code == 0x40004:
                raise brick.Fault("timed_out", status="timed_out")
            if code < 0:
                raise c.WinError(code)
            if code or count.value != 1:
                raise brick.Fault("cim_failed", f"{name} - 0x{code:08X}")
            record = {}
            try:
                get = method(obj, 4, c.c_wchar_p, c.c_long, PTR, PTR, PTR)
                for field in fields:
                    value, dtype = c.create_string_buffer(24), c.c_long()
                    get(obj, field, 0, value, c.byref(dtype), None)
                    try:
                        record[field] = cim_value(auto, value, dtype.value)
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


def permissions(ctx, value, entries):
    """Read security from the pinned object. Do not resolve SIDs over a network."""
    adv = c.WinDLL("advapi32", use_last_error=True)
    path = ctx.resolve(value)
    owner, group, acl, descriptor = (PTR() for _ in range(4))

    def converted(fn, *args, length=False):
        text = c.c_wchar_p()
        if not fn(*args, c.byref(text), *([None] if length else [])):
            raise c.WinError(c.get_last_error())
        try:
            return text.value
        finally:
            k.LocalFree(c.cast(text, PTR))

    def sid(pointer):
        return converted(adv.ConvertSidToStringSidW, pointer) if pointer else None

    with ExitStack() as stack:
        stack.enter_context(pinned(path))
        handle = files.handle(path, 0x20000 | 0x80)  # READ_CONTROL | FILE_READ_ATTRIBUTES
        stack.callback(k.CloseHandle, handle)
        files.check_handle(handle)
        code = adv.GetSecurityInfo(PTR(handle), 1, 7, c.byref(owner), c.byref(group), c.byref(acl), None,
                                   c.byref(descriptor))
        if code:
            raise c.WinError(code)
        stack.callback(k.LocalFree, descriptor)
        info = (c.c_ulong * 3)()
        if acl and not adv.GetAclInformation(acl, info, c.sizeof(info), 2):
            raise c.WinError(c.get_last_error())
        if not entries:
            yield dict(path=ctx.display(path), owner=sid(owner), group=sid(group),
                       entries=info[0] if acl else None,
                       sddl=converted(adv.ConvertSecurityDescriptorToStringSecurityDescriptorW, descriptor, 1, 7, length=True))
            return
        if not acl:
            raise brick.Fault("null_acl", "This object has a null DACL. Read the security descriptor instead.")
        for index in range(info[0]):
            ace = PTR()
            if not adv.GetAce(acl, index, c.byref(ace)):
                raise c.WinError(c.get_last_error())
            kind, flags = c.string_at(ace, 2)
            size = c.c_ushort.from_address(ace.value + 2).value
            principal = None
            # Simple allow/deny entries store the trustee at byte 8. Object
            # and conditional entries have different layouts. Keep their type
            # and raw bytes so they cannot be mistaken for simple grants.
            if kind in (0, 1) and size >= 16 and 16 + 4 * c.c_ubyte.from_address(ace.value + 9).value <= size:
                principal = sid(PTR(ace.value + 8))
            yield dict(index=index, type={0: "allow", 1: "deny"}.get(kind, str(kind)),
                       inherited=bool(flags & 0x10), flags=flags, sid=principal,
                       mask=c.c_ulong.from_address(ace.value + 4).value if size >= 8 else None,
                       **({} if principal else {"raw": c.string_at(ace, size).hex()}))


PRIVATE_FIELD = re.compile("pass|secret|token|credential|private|key|auth|cookie|connection.?string|signature", re.I)


def inventory(name, a):
    if name == "read windows cim":
        yield from cim(a["kind"], a["fields"], a.get("namespace"))
    elif name == "list windows processes" and a.get("details"):
        fields = ("ProcessId ParentProcessId Name ThreadCount HandleCount WorkingSetSize PrivatePageCount "
                  "KernelModeTime UserModeTime ExecutablePath CreationDate").split()
        for row in cim("Win32_Process", fields):
            cpu = (row["UserModeTime"], row["KernelModeTime"])
            yield dict(pid=row["ProcessId"], parent=row["ParentProcessId"], name=row["Name"],
                       threads=row["ThreadCount"], handles=row["HandleCount"], working_bytes=row["WorkingSetSize"],
                       private_bytes=row["PrivatePageCount"], cpu_seconds=sum(cpu) / 10_000_000 if None not in cpu else None,
                       path=row["ExecutablePath"], created=row["CreationDate"])
    elif name == "list windows processes":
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
    elif name in ("read windows registry", "list windows registry keys in"):
        hive, _, key = a["key"].replace("\\", "/").partition("/")
        hive = hive.upper()
        if hive not in ("HKCU", "HKLM") or not key:
            raise brick.Fault("invalid_key")
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER if hive == "HKCU" else winreg.HKEY_LOCAL_MACHINE,
            key.replace("/", "\\"),
        ) as h:
            if name == "list windows registry keys in":
                count = winreg.QueryInfoKey(h)[0]
                if count > 8192:
                    raise brick.Fault("limit_exceeded")
                for i in range(count):
                    yield dict(name=winreg.EnumKey(h, i))
                return
            count = 1 if "value" in a else winreg.QueryInfoKey(h)[1]
            if count > 2048:
                raise brick.Fault("limit_exceeded")
            for i in range(count):
                if "value" in a:
                    field = a["value"]
                    value, kind = winreg.QueryValueEx(h, field)
                else:
                    field, value, kind = winreg.EnumValue(h, i)
                if PRIVATE_FIELD.search(field):
                    value = "[redacted]"
                if isinstance(value, bytes):
                    value = f"[{len(value)} bytes]"
                yield dict(name=field, value=value, type=kind)
    elif name == "read windows events from":
        import xml.etree.ElementTree as xml

        count = a.get("last", 20)
        if (not 1 <= count <= 1000 or a.get("event", 0) > 65535
                or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_. +\-]*(?:/[a-zA-Z0-9_. +\-]+)?", a["channel"])
                or len(a["channel"]) > 255):
            raise brick.Fault("invalid_arguments")
        filters = []
        if "event" in a:
            filters.append(f"EventID={a['event']}")
        if "provider" in a:
            if not re.fullmatch(r"[A-Za-z0-9_ .+()/:\-]{1,255}", a["provider"]):
                raise brick.Fault("invalid_provider")
            filters.append(f"Provider[@Name='{a['provider']}']")
        data = subprocess.check_output(
            [
                SYSTEM / "wevtutil.exe",
                "qe",
                a["channel"],
                "/rd:true",
                "/uni:true",
                *(["/q:*[System[" + " and ".join(filters) + "]]"] if filters else []),
                "/f:RenderedXml" if a.get("details") else "/f:xml",
                "/e:Events",
                f"/c:{count}",
            ],
            stdin=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        for event in xml.fromstring(data):
            row = event.find("{*}System")
            details = {}
            if a.get("details"):
                details = dict(record=row.findtext("{*}EventRecordID"), computer=row.findtext("{*}Computer"),
                               message=event.findtext("{*}RenderingInfo/{*}Message"),
                               data=[dict(name=item.get("Name"), value=item.text)
                                     for item in event.findall("{*}EventData/{*}Data")])
            yield dict(
                id=int(row.findtext("{*}EventID")),
                level=row.findtext("{*}Level"),
                provider=row.find("{*}Provider").get("Name"),
                time=row.find("{*}TimeCreated").get("SystemTime"),
                **details,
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
        self.max_jobs = 32
        self.background_seconds = 86400
        self.console_page = None
        self.jobs = {}

    def prune(self, reserve=False):
        if getattr(self, "observing", False):
            # A read-only view of the dispatcher-owned jobs. Pruning in a
            # worker could close the capture another reader is still using.
            return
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
        restore_console(self.console_page)
        self.console_page = None

    def invoke(self, name, a):
        if name in ("stop windows process", "set windows registry"):
            return apply(self, name, a)
        if name == "list windows tools":
            if self.resolver.mode == "off":
                raise brick.Fault("execution_disabled", status="denied")
            return result([dict(name=tool, path=str(path)) for tool, path in self.resolver.grants.items()],
                          mode=self.resolver.mode)
        if name in LAUNCH:
            plan = a["_resolved"]
            path = plan.cwd
            self.prune(reserve=True)
            if not a.get("detached") and sum(not j.done.is_set() for j in self.jobs.values()) >= self.max_jobs:
                raise brick.Fault("job_limit", f"All {self.max_jobs} job slots are occupied. Wait for an operation.")
            front = a.get("front", False)
            if front and (not self.console or a.get("behind")):
                raise brick.Fault("interactive_console_required")
            with ExitStack() as pins:
                pins.enter_context(pinned(path))
                for target, expected in plan.pins:
                    pins.enter_context(verified(target, expected))
                if not path.is_dir() or identity(path)[:2] != plan.cwd_key:
                    raise brick.Fault("invalid_working_directory", "The working directory changed. Resolve it again.")
                try:
                    if a.get("detached"):
                        return detached(plan)
                    if front:
                        job = ConsoleJob(plan.exe, plan.argv, path, brick.seconds(a, 60), a["size"],
                                         environment=environment_block(plan.env), line=plan.line)
                        self.jobs[job.id] = job
                        return job.report()
                    if self.console_page is None:
                        self.console_page = private_utf8()
                    maximum = brick.duration_limit(self, name, a)
                    duration = brick.seconds(a, maximum if a.get("behind") else 60, maximum=maximum)
                    job = Job(plan, duration, self.budget, data=a.get("_input", b""),
                              open_input=a.get("open_input", False), interactive=a.get("interactive", False),
                              encoding=a.get("encoding", "auto"), private_console=bool(self.console_page))
                except OSError as exc:
                    code = {740: "elevation_required", 5: "access_denied", 193: "unsupported_executable_type"}
                    raise brick.Fault(code.get(exc.winerror, "launch_failed"), str(exc)) from exc
            self.jobs[job.id] = job
            return job.report(details=True)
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
        self.file_indexes = files.FileIndexes(self.host.volumes)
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
                elif op == "stage_group":
                    cost["bytes"] += sum(len(row[3]) for row in args["entries"])
                elif op == "prepare_tree":
                    cost["bytes"] += sum(len(data) for _, data, _ in args["entries"] if data is not None)

    def invoke(self, op, args):
        host = self.host
        volumes = host.volumes
        limit = os.getenv("LINTEL_WINDOWS_ROOT")
        if limit:
            limit = Path(limit).resolve(strict=True)
        if limit:
            # The poll and terminal targets are operation IDs, not paths.
            fields = () if op in ("poll_job", "console_io") else ("path", "target", "scratch")
            paths = [args[f] for f in fields if f in args]
            if op in ("stage_group", "commit_group"):
                paths.extend(name for row in args["entries"] for name in row[:2])
            paths.extend(args.get("records", {}))
            if op == "windows" and args.get("name") in LAUNCH:
                if not args["args"]["_resolved"].cwd.is_relative_to(limit):
                    raise PermissionError()
            for name in paths:
                if not files.translate(volumes, name)[2].is_relative_to(limit):
                    raise PermissionError()
        if op == "hello":
            value = dict(
                protocol=1,
                readers=max(1, min(4, int(os.environ.get("LINTEL_READERS", "4")))),
                writers=False,
                batch_reads=True,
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
            value = files.pipeline(volumes, cancel=self.ctx.cancel, indexes=self.file_indexes, **args)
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
        elif op == "stage_group":
            value = files.stage_group(volumes, self.reservations, self.held, args["entries"], self.ctx.tick)
        elif op == "commit_file":
            value = files.commit_file(volumes, self.reservations, self.held, **args)
        elif op == "commit_group":
            value = files.commit_group(volumes, self.reservations, self.held, args["entries"], self.ctx.tick)
        elif op == "verify":
            value = files.verify(volumes, args["records"])
        elif op == "windows":
            if args["name"] in LAUNCH:
                # Re-authorise the mount, project and location. The optimised
                # file reader's fixed NTFS volumes do not include tier 1.
                request = args["args"]
                if self.ctx.resolve(request["path"]) != request["_resolved"].cwd:
                    raise brick.Fault("invalid_working_directory")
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
            job = self.call("windows", name="run", args=request)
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
        if name in INPUT_CONTROLS:
            data = brick.input_bytes(ctx, args.get("base64")) if name == "send input to" else b""
            return job.control(name, args, data)
        if name == "stop operation":
            job.stop()
        if name in ("wait for", "follow log", "stop operation"):
            end = time.monotonic() + brick.seconds(args)
            while not job.done.is_set() and time.monotonic() < end:
                ctx.tick()
                if name == "follow log" and job.has_output():
                    break
                if (name != "stop operation" and getattr(ctx, "yield_foreground", None)
                        and ctx.yield_foreground()):
                    return brick.Result(**job.report(details=True))
                job.done.wait(0.04)
        if name in ("read its log", "read log", "follow log"):
            return job.logs(ctx, args, follow=name == "follow log")
        return brick.Result(**job.report(details=name == "operation details"))

    def stdout(self, key):
        if not key.startswith("WIN"):
            return brick.job_output(self.ctx, brick.lookup_job(self.ctx, key))
        self.host.prune()
        job = self.host.jobs.get(key)
        if not job:
            raise brick.Fault("unknown_operation")
        if not job.done.is_set() or job.truncated or job.feed and job.feed.incomplete:
            raise brick.Fault("incomplete_output", "Wait for complete stdout before piping.")
        return job.read("stdout", 0, job.length["stdout"])

    def launch(self, ctx, step, args, incoming):
        if getattr(ctx, "one_shot", False) and args.get("behind"):
            raise brick.Fault("session_required", "Keep a session open for background jobs or use detached.")
        if hasattr(ctx, "connector_policy"):
            # Every program in a chain must have been authorised before the first
            # process starts. Never reuse a prepared launch for a different step.
            prepared = getattr(ctx, "prepared_launches", {}).pop(id(step), None)
            if not prepared or prepared[0] is not step or getattr(ctx, "disconnected", False):
                raise brick.Fault("launch_not_authorised", status="denied")
            plan = prepared[1]
        else:
            plan = self.host.resolver.prepare(ctx, step)
        request = dict(args, _resolved=plan, path=ctx.display(plan.cwd))
        if args.get("front"):
            if not ctx.gui:
                raise brick.Fault("interactive_console_required", "Use interactive for a managed terminal.")
            return self.console_job(ctx, request)
        if step.name == "pipe to":
            if ctx.incoming_job:
                request["_input"] = self.stdout(ctx.incoming_job)
            else:
                request["_input"] = brick.pipe_records(ctx, incoming, brick.LIMITS["output"])
        elif "source_job" in args:
            request["_input"] = self.stdout(args["source_job"])
        elif "input" in args:
            request["_input"] = ctx.read(ctx.resolve(args["input"]), brick.LIMITS["file"])
        elif args.get("attached"):
            data = brick.input_bytes(ctx, args.get("base64"))
            if args.get("interactive") and not args.get("base64"):
                data = data.replace(b"\r\n", b"\r").replace(b"\n", b"\r")
            request["_input"] = data
        targets = brick.job_targets(ctx, args)
        ctx.verify()
        launched = self.call("windows", name=step.name, args=request)
        if args.get("behind") or args.get("detached"):
            return brick.Result(**launched)
        target = launched["items"][0]["id"]
        try:
            while True:
                ctx.tick()
                if ui := getattr(ctx, "procedure_ui", None):
                    ui.tick()
                job = self.call("poll_job", target=target)
                if job is not None:
                    break
                if not targets and getattr(ctx, "yield_foreground", None) and ctx.yield_foreground():
                    return brick.Result(**self.host.jobs[target].report(details=True))
        except brick.Fault:
            self.host.jobs[target].stop("cancelled")
            raise
        result = brick.Result(**job)
        if targets and not result.data.get("truncated"):
            obj = self.host.jobs[target]
            brick.save_job_output(ctx, result, targets, lambda s: obj.read(s, 0, obj.length[s]), step.name)
        return result

    def provide(self, ctx, step, args, incoming):
        name = step.name
        ctx.native_page = self.host.page
        if name == "read windows permissions for":
            return brick.result(permissions(ctx, args["path"], args.get("entries")))
        if name == "list windows environment names":
            return brick.result(dict(name=key, inherited=key in self.host.resolver.env) for key in sorted(os.environ))
        if name == "read windows environment":
            key = args["variable"].upper()
            if not key or "=" in key or len(key) > 32767:
                raise brick.Fault("invalid_environment")
            value = os.environ.get(key)
            return brick.result([dict(name=key, defined=value is not None, inherited=key in self.host.resolver.env,
                                      value="[redacted]" if value and PRIVATE_FIELD.search(key) else value)])
        if name == "find windows tool":
            plan = self.host.resolver.prepare(ctx, step)
            row = dict(name=plan.tool.stem, path=str(plan.tool))
            if plan.exe != plan.tool:
                row["host"] = str(plan.exe)
            return brick.result([row], "resolved")
        if name in LAUNCH and not args.get("detached") and hasattr(ctx, "connector_policy"):
            # A session's job limit includes both Windows and isolated jobs.
            active = sum(not j.done.is_set() for j in self.host.jobs.values())
            if ctx.jobs:
                active += sum(r["state"] == "running" for r in ctx.host.operations.records())
            if active >= self.host.max_jobs:
                raise brick.Fault("job_limit", f"All {self.host.max_jobs} job slots are occupied. Wait for an operation.")
        if native_step(step):
            return self.launch(ctx, step, args, incoming)
        if step.spec.family == "windows" and name not in CONTROLS:
            if step.spec.effect == "read" and name not in ("list windows tools", "find windows tool"):
                # Pull only as many records as the query consumes. This also
                # allows cancellation while enumerating large CIM classes.
                return brick.result(inventory(name, args))
            return brick.Result(**self.call("windows", name=name, args=dict(args)))
        if name == "session operations" and (hasattr(ctx, "connector_policy") or self.host.jobs):
            self.host.prune()
            rows = [j.report(details=True)["items"][0] for j in self.host.jobs.values() if hasattr(j, "finished")]
            if not hasattr(ctx, "connector_policy") or ctx.jobs:
                rows.extend(brick.job_request(ctx, "list")["jobs"])
            return brick.result(rows, "operations")
        if name in CONTROLS or name == "read its log":
            target = args.get("target")
            if name == "read its log" or args.get("it"):
                target = ctx.incoming_job or (incoming[0].get("id") if len(incoming) == 1 else None)
            if str(target).startswith("WIN"):
                return self.operation(ctx, name, target, args)
            if hasattr(ctx, "connector_policy") and target not in ctx.jobs:
                raise brick.Fault("unknown_operation")
        if "complete_lines" in args or name == "search" and getattr(ctx, "subset_search", False):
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
