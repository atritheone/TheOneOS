"""Read-only CIM projections and one-use, exact-target user actions."""

import ctypes as c
import os
import re
import uuid
import winreg
from contextlib import ExitStack

import windows_brick as brick

from .drives import k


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
    from .providers import result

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
