"""An explicit, read-only example of the BPL helper protocol. Receives a single scoped query."""
import ctypes
import json
import os
from pathlib import Path
import re
import sys
import winreg


def installed_value(key, name):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_QUERY_VALUE) as handle:
            return winreg.QueryValueEx(handle, name)[0]
    except FileNotFoundError:
        return None


def service_state(name):
    from ctypes import wintypes as wt
    api = ctypes.WinDLL("advapi32", use_last_error=True)
    for func, args, result in (
        (api.OpenSCManagerW, (wt.LPCWSTR, wt.LPCWSTR, wt.DWORD), wt.HANDLE),
        (api.OpenServiceW, (wt.HANDLE, wt.LPCWSTR, wt.DWORD), wt.HANDLE),
        (api.QueryServiceStatus, (wt.HANDLE, ctypes.POINTER(wt.DWORD)), wt.BOOL),
        (api.CloseServiceHandle, (wt.HANDLE,), wt.BOOL),
    ):
        func.argtypes, func.restype = args, result
    manager = api.OpenSCManagerW(None, None, 1)
    if not manager:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        service = api.OpenServiceW(manager, name, 4)
        if not service:
            code = ctypes.get_last_error()
            if code == 1060:
                return "absent"
            raise ctypes.WinError(code)
        try:
            status = (wt.DWORD * 7)()
            if not api.QueryServiceStatus(service, status):
                raise ctypes.WinError(ctypes.get_last_error())
            return {1: "stopped", 2: "starting", 3: "stopping", 4: "running", 5: "resuming",
                    6: "pausing", 7: "paused"}.get(status[1], "unknown")
        finally:
            api.CloseServiceHandle(service)
    finally:
        api.CloseServiceHandle(manager)


def query(request):
    if not isinstance(request, dict) or set(request) != {"kind", "name"}:
        raise ValueError()
    kind, name = request["kind"], request["name"]
    if not isinstance(name, str) or not 1 <= len(name) <= 260 or "\0" in name:
        raise ValueError()
    if kind == "path":
        def normal(value):
            return os.path.normcase(os.path.normpath(os.path.expandvars(value.strip('"'))))
        paths = installed_value("Environment", "Path") or ""
        state = any(normal(item) == normal(name) for item in paths.split(";") if item)
    elif kind == "shortcut":
        if Path(name).suffix.lower() != ".lnk" or not re.fullmatch(r"[A-Za-z0-9_ -]+\.lnk", name, re.I):
            raise ValueError()
        state = (Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs" / name).is_file()
    elif kind == "setting":
        state = installed_value(r"Software\Lintel", name) is not None
    elif kind == "service" and re.fullmatch(r"[A-Za-z0-9_. -]+", name):
        state = service_state(name)
    else:
        raise ValueError()
    return dict(kind=kind, state=state, effect="read", undo="unnecessary")


def main():
    try:
        data = sys.stdin.buffer.read(16385)
        if len(data) > 16384:
            raise ValueError()
        envelope = json.loads(data)
        if (not isinstance(envelope, dict) or set(envelope) != {"version", "input"}
                or type(envelope["version"]) is not int or envelope["version"] != 1):
            raise ValueError()
        print(json.dumps(dict(version=1, rows=[query(envelope["input"])])))
    except (OSError, KeyError, TypeError, ValueError, RecursionError):
        print("Unsupported, unavailable or denied Windows query.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
