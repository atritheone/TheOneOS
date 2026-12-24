"""The One OS service bindings for the Lintel distribution.

The engine retains its parser, preflight, journal, capabilities and receipts.
Never call an offline USB's code or change Windows settings on its behalf.
"""

import datetime as dt
import json
import os
import re
import shutil
import socket
import stat
import time
from pathlib import Path

from . import modules
import windows_brick as brick
from windows_brick import Fault, ident, inside, persist, result
from .operations import Operations
from .programs import foreground
from .services import STARTUP, Services
from .volumes import DATA, checked_stat

MODULES = DATA / "drivers"
LEGACY = {
    "history",
    "clear history",
    "check system",
    "time",
    "clear",
    "set timezone",
    "set terminal name",
    "exit",
    "log out",
    "kill",
    "ping",
    "restore",
    "test",
    "reveal",
    "view",
}
UNSUPPORTED = {"list wifi networks", "firewall status"}


class Host:
    ERRORCOLOUR = "#ff0000"
    TEXTCOLOUR = "#efefef"
    RUNAPPLICATIONALIASES = ()
    BRICKDRIVEMODULESTATE = str(MODULES)

    def __init__(self, drives, release, *, shared):
        modules.configure()
        self.DRIVES = drives
        self.release = release
        self.OSVERSION = release["version"]
        self.data = DATA / drives[1]["uuid"]
        self.data.mkdir(exist_ok=True, mode=0o700)
        (self.data / ".rubbish").mkdir(exist_ok=True, mode=0o700)
        self.HISTFILE = str(self.data / "history")
        self.rubbishapi = self.arch = self
        self.operations = Operations(self.data, shared=shared)
        self.opsrequest = self.operations.request
        self.services = Services(self)
        self.started = time.time()
        self.exit = False
        self.console = None
        self.foreground = False
        self.settings = self.data / "settings.json"
        self.BRICKTERMINALNAMEFILE = "name"
        try:
            self.config = json.loads(self.settings.read_bytes())
        except FileNotFoundError:
            self.config = {}

    def remote_available(self, spec):
        return bool(getattr(self, "windows", None) and self.windows.features.get("remote") == spec.name)

    def supports(self, spec, ctx):
        if spec.family == "windows":
            return bool(getattr(self, "windows", None))
        if spec.effect == "remote":
            return self.remote_available(spec)
        if spec.name in UNSUPPORTED:
            return False
        if spec.family == "legacy":
            return spec.name in LEGACY or spec.name in modules.MUTATIONS or spec.name in STARTUP
        return True

    def reason(self, spec):
        if spec.effect == "remote":
            return "This requires a configured remote repository provider."
        if spec.name in ("restart", "shut down"):
            return "To stop only Lintel, run lintel --shutdown from Windows."
        return f"“{spec.name}” requires a desktop or system service running on The One OS outside Lintel."

    def provide(self, ctx, step, a, incoming):
        if step.name == "run tests in" and (hasattr(ctx, "connector_policy") or a.get("unittest")):
            from .unittest_runner import run_suite
            return run_suite(ctx, a)
        if hasattr(ctx, "inspections"):
            value = ctx.inspections.provide(ctx, step, a, incoming)
            if value is not NotImplemented:
                return value
        if getattr(self, "windows", None):
            value = self.windows.provide(ctx, step, a, incoming)
            if value is not NotImplemented:
                return value
        name = step.name
        if name == "read service log":
            return self.services.read(a)
        if name in ("list drives", "drive details"):
            rows = list(brick.read_drives(ctx, a))
            for row in rows:
                letter = self.DRIVES[row["number"]]["letter"]
                row["windows"] = letter + ":" if letter else None
                row["local_edits"] = bool(self.DRIVES[row["number"]].get("overlay"))
                row["source"] = "local" if not letter else "usb" if row["number"] == 1 else "windows"
            return result(rows, "drives")
        if name in ("network", "network details", "list network interfaces", "dns status"):
            return self.network(name)
        if name in (
            "wait for",
            "stop operation",
            "read log",
            "follow log",
            "operation details",
            "read its log",
        ):
            self.restore_jobs(ctx)
        if (
            name == "run"
            and (ctx.gui or self.foreground)
            and not a.get("behind")
            and set(a) <= {"path", "front", "arguments"}
        ):
            path = ctx.resolve(a["path"])
            args = a.get("arguments", [])
            if not path.is_file():
                raise Fault("not_found")
            if not ctx.program_allowed(path) or path.suffix.casefold() != ".py":
                raise Fault("catalogue_denied", status="denied")
            if len(args) > 6 or any(len(v.encode()) > 256 or "\n" in v or "\r" in v for v in args):
                raise Fault("invalid_arguments")
            ctx.verify()
            code = foreground([str(path), *args], ctx.cwd, ctx.environment, self.console)
            return result(
                code="exited" if not code else "nonzero_exit",
                status="ok" if not code else "failed",
                exit=code,
            )
        return NotImplemented

    def restore_jobs(self, ctx):
        if self.operations.owner == "command":
            for row in self.operations.records():
                if row["id"] not in ctx.jobs:
                    ctx.jobs[row["id"]] = {**row, "order": "%" + str(len(ctx.jobs) + 1)}

    def loaddrives(self, force=False):
        # A session's mount namespace and numbers never change underneath it.
        pass

    def loadbrickservices(self):
        pass

    def drivemountinformation(self, root):
        return next(d for d in self.DRIVES.values() if str(d["root"]) == root)

    def drivespace(self, path):
        usage = shutil.disk_usage(path)
        return usage.total, usage.free

    def bricklsmmutationallowed(self, path):
        # Check the closest
        # existing parent for staged nested tier creation; Windows enforces ACLs.
        entry = Path(path).parent
        while True:
            try:
                info = checked_stat(entry)
                return stat.S_ISDIR(info.st_mode) and os.access(entry, os.W_OK | os.X_OK)
            except FileNotFoundError:
                if entry == entry.parent:
                    return False
                entry = entry.parent

    def check(self, path):
        target = Path(path)
        if not target.is_absolute() or ".." in target.parts:
            return False
        try:
            return not stat.S_ISLNK(checked_stat(target).st_mode)
        except FileNotFoundError:
            return True
        except (Fault, OSError):
            return False

    def exset(self, text):
        if not self.console or not self.console.terminal:
            raise Fault("graphical_only")
        self.console.copy(text)

    def loadrole(self):
        return "lintel"

    def readsmallsetting(self, name, default):
        return self.config.get(name, default)

    def configuredtimezone(self):
        return self.config.get("timezone", "Australia/Sydney")

    def timezoneobject(self, zone):
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            return ZoneInfo(zone)
        except (ZoneInfoNotFoundError, ValueError):
            raise Fault("timezone_unavailable") from None

    def displaytimestamp(self, epoch):
        zone = self.configuredtimezone()
        tz = dt.UTC if zone.casefold() == "utc" else self.timezoneobject(zone)
        return dt.datetime.fromtimestamp(epoch, tz).isoformat()

    def makeid(self):
        return ident("R")

    def rubbishrecords(self):
        index = self.data / ".rubbish" / "index.txt"
        if not index.is_file():
            return []
        lines = index.read_text().splitlines()
        keys = ["id", "name", "origpath", "isdir", "size", "deletedts", "user"]
        if not lines or lines[0].split("\t") != keys:
            raise Fault("invalid_rubbish_index")
        return [dict(zip(keys, line.split("\t"), strict=True)) for line in lines[1:]]

    def link(self, path):
        try:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or not 10 < info.st_size <= 16384:
                return None
            with path.open("rb") as file:
                if file.read(10) != b"T1OS link\n":
                    return None
                body = json.loads(file.read(16384))
            if isinstance(body, dict) and body.get("version") == 1:
                target = body.get("target")
                if isinstance(target, str) and target and "\x00" not in target:
                    return target
        except (OSError, ValueError, RecursionError):
            return None

    def isarraylink(self, path):
        return self.link(Path(path)) is not None

    def resolvearraylink(self, path):
        current = Path(path)
        root = max(
            (d["root"] for d in self.DRIVES.values() if inside(current, d["root"])),
            key=lambda p: len(p.parts),
        )
        seen = set()
        for _ in range(17):
            target = self.link(current)
            if not target:
                return str(current), None
            if current in seen:
                return None, "link target contains a loop"
            seen.add(current)
            base = root if target.startswith("/") else current.parent
            current = Path(os.path.normpath(base / target.lstrip("/")))
            if not inside(current, root) or current.resolve(strict=False) != current:
                return None, "link leaves its drive"
            parts = current.relative_to(root).parts
            if parts and parts[0].casefold() in {".ephemeral", ".rubbish", "etc", "dev"}:
                return None, "link enters a protected tier"
        return None, "link chain is too long"

    def opslistrequest(self, resources=False):
        live = {
            str(os.getpid()): {
                "name": "Brick",
                "state": "running",
                "user": "lintel",
                "mode": "shell",
                "started": self.started,
            }
        }
        completed = {}
        for row in self.operations.records():
            table = live if row["state"] == "running" else completed
            table[str(row["pid"])] = dict(
                **row, identity=row["id"], exitcode=row["exit"], user="desktop", mode="python"
            )
        stats = {}
        if resources:
            import psutil

            mem = psutil.virtual_memory()
            stats = dict(
                memory=mem.total,
                available=mem.available,
                cpus=os.cpu_count(),
                load=psutil.cpu_percent(),
                uptime=time.time() - psutil.boot_time(),
                scope="Windows",
            )
        return {"operations": live, "completed": completed, "system": stats, "sampled": time.time()}

    def startupoperations(self, timeout):
        return {"operations": [{"mode": "shell", "software": "Brick"}, *self.services.registrations()]}

    def softwarecatalogue(self):
        apps = [
            {
                "name": "Brick",
                "handler": "lintel",
                "profile": "shell",
                "startup": True,
                "running": True,
                "path": "1/the one/build/brick/brick.py" if not self.DRIVES[1]["letter"] else None,
            }
        ]
        startup = {e["software"].casefold() for e in self.services.registrations()}
        running = {row["name"] for row in self.operations.records() if row["state"] == "running"}
        root = self.DRIVES[1]["root"] / "software"
        if root.is_dir() and not root.is_symlink():
            for path in sorted(root.glob("*.py")):
                if not path.is_symlink() and path.is_file():
                    apps.append(
                        {
                            "name": path.stem,
                            "handler": "python",
                            "path": "1/software/" + path.name,
                            "profile": "user",
                            "running": path.name in running,
                            "startup": path.stem.casefold() in startup,
                        }
                    )
        return apps

    def driverstate(self):
        import ctypes as c

        api = c.WinDLL("psapi")
        addresses = (c.c_void_p * 4096)()
        needed = c.c_ulong()
        names = []
        if api.EnumDeviceDrivers(addresses, c.sizeof(addresses), c.byref(needed)):
            for address in addresses[: needed.value // c.sizeof(c.c_void_p)]:
                name = c.create_unicode_buffer(260)
                if address and api.GetDeviceDriverBaseNameW(c.c_void_p(address), name, len(name)):
                    names.append(name.value)
        if not names:
            raise Fault("driver_state_unavailable")
        return {"loaded": names}

    def driverversion(self, key):
        return None

    def driverdevices(self, key, state):
        return []

    def network(self, name):
        import psutil

        if name == "dns status":
            import ctypes as c

            size = c.c_ulong()
            api = c.WinDLL("dnsapi").DnsQueryConfig
            api(6, 0, None, None, None, c.byref(size))
            buf = c.create_string_buffer(size.value)
            if api(6, 0, None, None, buf, c.byref(size)):
                raise Fault("dns_unavailable")
            servers = [socket.inet_ntoa(buf.raw[i : i + 4]) for i in range(4, size.value, 4)]
            return result([{"mode": "Windows", "servers": servers}], "network")
        stats = psutil.net_if_stats()
        rows = []
        for i, (interface, addresses) in enumerate(psutil.net_if_addrs().items(), 1):
            mac = next((a.address for a in addresses if a.family == psutil.AF_LINK), "")
            rows.append(
                dict(
                    interface=interface,
                    index=i,
                    mac=mac,
                    state="up" if interface in stats and stats[interface].isup else "down",
                )
            )
        if name == "list network interfaces":
            return result(rows, "network")
        active = next((row for row in rows if row["state"] == "up" and row["interface"] != "lo"), None)
        info = {"connected": bool(active), "interface": active and active["interface"], "type": "Windows"}
        if name == "network details" and active:
            info.update(active)
        return result([info], "network")

    def resolvename(self, host):
        return socket.gethostbyname(host)

    def opentcp(self, address, port, timeout):
        return socket.create_connection((address, port), timeout=timeout)

    def opentls(self, connection, host):
        import ssl

        return ssl.create_default_context().wrap_socket(connection, server_hostname=host)

    pythoncall = staticmethod(modules.query)

    def service(self, ctx, name, args):
        key = " ".join(args)
        if name in ("exit", "log out"):
            self.exit = True
            return result(code="closed")
        if name == "clear":
            if self.console:
                self.console.clear()
            return result(code="cleared")
        if name == "reveal":
            ctx.revealed = not getattr(ctx, "revealed", False)
            return result([{"hidden": ctx.revealed}], "visibility")
        if name == "history":
            lines = self.console.history if self.console else history(Path(self.HISTFILE))
            return result([{"text": line} for line in lines], "history", schema="text")
        if name == "clear history":
            Path(self.HISTFILE).unlink(missing_ok=True)
            if self.console:
                self.console.history.clear()
            return result(code="cleared")
        if name == "time":
            return brick.perform_system(ctx, "show time", {}, ())
        if name in ("set terminal name", "set timezone"):
            if not key or len(key) > 128 or not key.isprintable():
                raise Fault("invalid_arguments")
            if name == "set timezone" and key.casefold() != "utc":
                self.timezoneobject(key)
            self.config["name" if name == "set terminal name" else "timezone"] = key
            persist(self.settings, self.config)
            return result(code="set")
        if name == "ping":
            if not key or "/" in key or ":" in key:
                raise Fault("invalid_arguments")
            started = time.monotonic()
            _, data = brick.fetch(ctx, "https://" + key, 6, connect_only=True, helpers=self)
            return result(
                [dict(**data, elapsed_ms=round((time.monotonic() - started) * 1000, 2))], "connected"
            )
        if name == "check system":
            ctx.verify()
            for volume in self.DRIVES.values():
                volume["root"].stat()
            return result(
                [
                    {
                        "shell": "Brick",
                        "runtime": self.release["python"],
                        "system": self.OSVERSION,
                        "catalogue": ctx.language.digest,
                        "drives": len(self.DRIVES),
                    }
                ],
                "checked",
            )
        if name == "test":
            if key.casefold() not in ("parsing", "directives", "brick"):
                raise Fault(
                    "provider_unavailable", "Use test parsing, test directives or test brick in Lintel."
                )
            for example in ("tier", 'create "a test.txt"', "run software.py behind"):
                ctx.language.parse(example)
            if self.release["catalogue"] != ctx.language.digest:
                raise Fault("catalogue_mismatch")
            return result([{"test": key, "directives": len(ctx.language.specs), "examples": 3}], "passed")
        if name == "kill":
            self.restore_jobs(ctx)
            return brick.perform_jobs(ctx, "stop operation", {"target": key}, ())
        if name == "operation details":
            raise Fault("job_unavailable")
        if name == "restore":
            entries = [row for row in self.rubbishrecords() if row["name"] == key]
            if len(entries) != 1:
                raise Fault("ambiguous_target" if entries else "not_found")
            return brick.change_rubbish(ctx, "restore id", {"target": entries[0]["id"]})
        if name == "empty":
            folder = self.data / ".rubbish"
            for row in self.rubbishrecords():
                if not re.fullmatch(r"R[0-9a-f]{16}", row["id"]):
                    raise Fault("invalid_rubbish_index")
                target = folder / row["id"]
                if target.is_dir() and not target.is_symlink():
                    shutil.rmtree(target)
            (folder / "index.txt").unlink(missing_ok=True)
            ctx.deleted.clear()
            return result(code="emptied")
        if name in STARTUP:
            return self.services.startup(ctx, name, args)
        if name in modules.MUTATIONS:
            return modules.change(ctx, name, args)
        if name == "view" and self.console and ctx.gui:
            return self.console.view(ctx, key)
        if name == "write" and self.console:
            return self.console.edit(ctx, args[0])
        raise Fault("provider_unavailable", f"“{name}” requires a desktop service from The One OS.")


def history(path):
    try:
        return path.read_text(encoding="utf-8").splitlines()[-2000:]
    except FileNotFoundError:
        return []
