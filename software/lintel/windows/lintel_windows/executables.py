"""Native executable selection. Authorisation comes only from the Windows caller."""

import contextlib
import os
from pathlib import Path
import re
import subprocess
import time

import windows_brick as brick

from .files import pinned, handle, check_handle, k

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
                brick.seconds(args, 60)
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
