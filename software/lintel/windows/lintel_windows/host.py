"""Windows service bindings and command line for the shared Brick engine."""

import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import socket
import stat
import sys
import time
from pathlib import Path

BOOT = time.monotonic()

import windows_brick as brick
from windows_brick import Engine, Fault, available, ident, inside, persist, quote, result
from . import packages
from .execution import MODES, uses_input
from .files import language as windows_language
from .programs import Operations, foreground
from .storage import DATA, checked_stat, exclusive
from .volumes import LintelContext, translate

STARTUP = {"add startup operation", "change startup operation", "remove startup operation"}


class Services:
    def __init__(self, host):
        self.host = host
        self.path = host.data / "startup.json"
        self.log = host.data / "brick.log"

    def message(self, event):
        # Record only lifecycle events. Do not log directives or file data.
        now = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")
        with contextlib.suppress(OSError), self.log.open("a+", encoding="utf-8") as out:
            exclusive(out)
            if out.tell() >= 128 * 1024:
                out.seek(0)
                tail = out.readlines()[-256:]
                out.seek(0)
                out.truncate()
                out.writelines(tail)
            out.write(f"{now}  {os.getpid()}  {event}\n")
            out.flush()

    def read(self, args):
        if args["name"].casefold() != "brick":
            raise Fault("service_unavailable")
        lines = self.log.read_text(encoding="utf-8").splitlines()
        count = args.get("last", 30)
        return result(
            [{"line": n, "text": line} for n, line in enumerate(lines, 1) if n > len(lines) - count],
            "read",
            schema="line",
        )

    def registrations(self):
        try:
            return json.loads(self.path.read_bytes())
        except FileNotFoundError:
            return []

    def startup(self, ctx, directive, args):
        ctx.verify()
        name = args[0]
        key = name.casefold()
        if key == "brick":
            raise Fault("required_software", status="denied")
        with (self.host.data / "startup.lock").open("ab") as lock:
            exclusive(lock)
            items = self.registrations()
            existing = next((e for e in items if e["software"].casefold() == key), None)
            if directive.startswith("add"):
                if existing:
                    raise Fault("already_exists")
                apps = [row for row in self.host.softwarecatalogue() if row["name"].casefold() == key]
                if len(apps) != 1 or apps[0]["handler"] != "python":
                    raise Fault("ambiguous_software" if apps else "not_found")
                if len(items) >= 16:
                    raise Fault("operation_limit")
                path = apps[0]["path"]
                entry = {
                    "software": apps[0]["name"],
                    "path": path,
                    "mode": args[1].casefold(),
                    "sha256": hashlib.sha256(ctx.read(ctx.resolve(path))).hexdigest(),
                }
                items.append(entry)
            elif not existing:
                raise Fault("not_found")
            elif directive.startswith("change"):
                existing["mode"] = args[1].casefold()
            else:
                items.remove(existing)
            persist(self.path, items)
        return result([{"software": name, "startup": not directive.startswith("remove")}], "updated")

    def start(self, console):
        # Only interactive Lintel launches run registrations. Removable media
        # cannot supply a startup list, and changing a program invalidates it.
        for entry in self.registrations():
            try:
                ctx = console.ctx
                ctx.begin()
                name = entry["path"]
                path = ctx.resolve(name)
                if (
                    path.parent != ctx.drives[1] / "software"
                    or path.suffix.lower() != ".py"
                    or hashlib.sha256(ctx.read(path)).hexdigest() != entry["sha256"]
                ):
                    raise Fault("changed_program", "The registered program has changed.")
                mode = entry["mode"]
                if mode not in ("front", "behind"):
                    raise Fault("invalid_arguments")
                console.submit("run " + quote(name) + " " + mode)
            except (OSError, Fault, ValueError, KeyError) as error:
                console.write("> startup skipped  " + str(error), colour=self.host.ERRORCOLOUR)


# Brick host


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
        packages.configure()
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

    def supports(self, spec, ctx):
        if spec.family == "windows":
            return bool(getattr(self, "windows", None))
        if spec.name in UNSUPPORTED:
            return False
        if spec.family == "legacy":
            return spec.name in LEGACY or spec.name in packages.MUTATIONS or spec.name in STARTUP
        return True

    def reason(self, spec):
        if spec.name in ("restart", "shut down"):
            return "To stop only Lintel, run lintel --shutdown from Windows."
        return f"“{spec.name}” requires a desktop or system service running on The One OS outside Lintel."

    def provide(self, ctx, step, a, incoming):
        if step.name == "check syntax" and a.get("path", "").casefold().endswith(".bpl"):
            from .bpl import check_syntax

            return check_syntax(ctx, a["path"])
        if step.name in ("help", "show requirements for") and a.get("topic"):
            topic = a["topic"].casefold()
            if topic in ("bpl", ".bpl"):
                from .bpl import guide

                return guide(ctx)
            spec = ctx.language.by_name.get(topic)
            if spec and spec.name in ("run", "check syntax"):
                answer = brick.explain(ctx, step.name, a)
                info = answer.items[0]
                if spec.name == "run":
                    info["description"] += " Run FILE.bpl starts a fresh Brick session. See help bpl."
                    info["examples"] = [*info["examples"], "run build.bpl with 'release'"]
                else:
                    info["description"] += " For a .bpl file, check every script branch without execution."
                    info["examples"] = [*info["examples"], "check syntax build.bpl"]
                return answer
        if step.name == "run tests in" and (hasattr(ctx, "connector_policy") or a.get("unittest")):
            from .programs import run_suite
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

    pythoncall = staticmethod(packages.query)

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
        if name in packages.MUTATIONS:
            return packages.change(ctx, name, args)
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


# Command line


HERE = Path(__file__).parent

HELP = """Lintel    The One OS on Windows

  lintel                                   Open Brick at 1/
  lintel tier                              Run a directive in the Windows working tier
  lintel --cd 1/ 'list drives'             Choose a starting tier
  lintel build.bpl [args...]               Run a UTF-8 Brick script in the current tier
  lintel --file FILE.bpl [args...]         Explicit script path
  lintel --check FILE.bpl [args...]        Check all branches without running the script
  lintel --describe FILE.bpl               List BPL 2 parameters and procedures
  lintel --plan FILE.bpl                   Preview BPL 2 package changes
  lintel --desktop FILE.bpl                Run BPL 2 with Windows controls
  lintel --help bpl                        Script syntax, examples and exit codes
  lintel -e 'read 2/Users/example/a.txt'    Write plain text to stdout
  lintel execute 'list drives'             Return a Brick JSON receipt
  lintel session --jsonl                    Keep a Brick session open over stdin/stdout
  lintel --status                          Show the system, mounted drives and providers
  lintel 'list windows tools'              Show explicitly granted Windows programs
  lintel --exec=native run python with '--version'   Run a Windows program
  lintel run script.py with 'argument'     Run an isolated copy
  lintel --exec=native run script.py native   Run the original with Windows Python
  lintel --exec=native run node with '-' with input from script.js
  lintel --version                         Show versions of The One OS and Python
  lintel --shutdown                        Stop only Lintel workers

Use --local first to ignore media containing The One OS, or --usb [D:] to require it.
Use --here for the caller's current directory. --json is an alias for execute.
  lintel --codex                           Register Brick and the Lintel skill (--help for options)
  lintel --local --mcp [--auto|--compact] [--host-managed|--allow-writes] [--allow-tests] [--exec=off|granted|native] [--background-seconds=N] [--max-jobs=N] [--aliases] [--inline-panel]
  lintel --aliases help search            Prefer the shortest Brick aliases (normally off)
  lintel --no-aliases                     Use full names for this session
  lintel --codex --aliases                Save aliases for Codex. Use --no-aliases to switch back.
  lintel --codex --inline-panel           Inline history is the plugin default. Use --no-inline-panel for normal calls.
  --exec=MODE precedes standalone directives. Default granted for local use, off for MCP.

Use with input to read piped stdin as data for one run. Use from input for a file edit.
With piped stdin and no directive, each line is a Brick directive.
Inside Brick, enter help, list drives or help run. Press Ctrl+D to leave."""


def sentence(words):
    if len(words) == 1:
        return words[0]
    return " ".join(quote(s) if not s or any(c.isspace() or c in """'";""" for c in s) else s for s in words)


def configure(args, current, drives):
    start = None
    if args[:1] == ["--cd"]:
        if len(args) < 2:
            raise Fault("missing_tier")
        start, args = translate(drives, args[1]), args[2:]
    elif args[:1] == ["--here"]:
        start, args = translate(drives, current), args[1:]
    if args[:1] in (["--jsonl"], ["session"]):
        if args not in (["--jsonl"], ["session"], ["session", "--jsonl"]):
            raise Fault("invalid_arguments", "Use lintel session --jsonl")
        return "session", start or "1/", []
    if args[:1] in (["execute"], ["--json"]):
        if len(args) < 2:
            raise Fault("missing_directive")
        return "json", start or "1/", args[1:]
    if args[:1] in (["--file"], ["--check"]):
        if len(args) < 2 or not args[1].casefold().endswith(".bpl"):
            raise Fault("invalid_arguments", "Choose a .bpl file. See lintel --help bpl.")
        mode = "check-script" if args[0] == "--check" else "script"
        return mode, start or translate(drives, current), args[1:]
    if args and not args[0].startswith("-") and args[0].casefold().endswith(".bpl"):
        # A whole quoted directive such as 'read build.bpl' must remain a
        # directive. Use --file to disambiguate a filename beginning with one.
        if len(args) == 1 and any(c.isspace() for c in args[0]):
            with contextlib.suppress(Fault):
                if windows_language().head(list(brick.tokens(args[0], comparisons=True)))[0]:
                    return "plain", start or translate(drives, current), args
        return "script", start or translate(drives, current), args
    if args[:1] in (["-e"], ["--exec"], ["--"]):
        args = args[1:]
        if not args:
            raise Fault("missing_directive")
    elif args and args[0].startswith("-"):
        raise Fault("unknown_option", "Unknown Lintel option. Use lintel --help.")
    if not args and sys.stdin.isatty() and sys.stdout.isatty():
        return "interactive", start or "1/", []
    return "plain", start or translate(drives, current), args


def status(engine):
    ctx = engine.ctx
    host = ctx.host
    release = host.release
    reply = engine.run("list drives")
    if reply["status"] != "ok":
        raise Fault("drive_unavailable")
    unavailable = [s.name for s in ctx.language.specs.values() if not available(ctx, s)]
    return {
        "distribution": release["name"],
        "shell": "Brick",
        "windows": host.windows.features if host.windows else None,
        "execution": host.windows.host.resolver.mode,
        "aliases": bool(getattr(ctx, "aliases", None)),
        "one_os": host.OSVERSION,
        "python": release["python"],
        "runtime": "windows-native",
        "kernel": "Windows " + str(sys.getwindowsversion().build),
        "cwd": ctx.display(),
        "drives": reply["items"],
        "usb_conflicts": host.DRIVES[1].get("conflicts", []),
        "catalogue": ctx.language.digest,
        "directives": len(ctx.language.specs),
        "headless": len(ctx.language.specs) - len(unavailable),
        "unavailable": unavailable,
    }


def run(drives, current, args, channel, language=None):
    started = BOOT if language is None else time.monotonic()
    if args in (["--help"], ["-h"]):
        print(HELP)
        return 0
    if args in (["--help", "bpl"], ["-h", "bpl"]):
        from .bpl import HELP as script_help

        print(script_help)
        return 0
    release = json.loads((HERE / "release.json").read_bytes())
    if args == ["--version"]:
        print(f"Lintel · The One OS {release['version']} · Brick · Python {release['python']}")
        return 0
    # Only parse options in Lintel's own prefix. A program can take --aliases as a literal argument.
    selected = []
    prefix = []
    args = list(args)
    while args and (args[0] in ("--aliases", "--no-aliases") or args[0].startswith("--exec=")):
        flag = args.pop(0)
        (prefix if flag.startswith("--exec=") else selected).append(flag)
    mcp = args[:1] == ["--mcp"]
    if mcp:
        selected += [s for s in args if s in ("--aliases", "--no-aliases")]
        args = ["--mcp", *prefix, *(s for s in args[1:] if s not in ("--aliases", "--no-aliases"))]
    else:
        args = prefix + args
    if len(selected) > 1 or len(prefix) > 1:
        raise Fault("invalid_arguments", "Choose each option once.")
    aliases = selected == ["--aliases"] if selected else not mcp and release.get("aliases", False)
    execution = "off" if mcp else "granted"
    flags = [x for x in (args[1:] if mcp else args[:1]) if x.startswith("--exec=")]
    if flags:
        execution = flags[0].partition("=")[2]
        if len(flags) != 1 or execution not in MODES:
            raise Fault("invalid_arguments", "Choose --exec=off, --exec=granted or --exec=native.")
        args = args.copy()
        args.remove(flags[0])
    procedure_options = set()
    while args and (args[0] in ("--plan", "--events", "--plain", "--quiet", "--no-progress", "--remove",
                                "--unattended", "--desktop", "--trace", "--describe", "--debug", "--verbose")
                    or re.fullmatch(r"--approve-plan=[a-f0-9]{64}|--answers=.+|--budget=[1-9][0-9]{0,5}|--break=[1-9]\d{0,6}", args[0])):
        procedure_options.add(args[0][2:])
        args = args[1:]
    if procedure_options and (mcp or not args):
        raise Fault("invalid_arguments", "Use procedure options before --file FILE.bpl.")
    channel.host.resolver.mode = execution
    if mcp:
        host_managed = "--host-managed" in args
        if host_managed:
            if flags or "--allow-tests" in args or "--allow-writes" in args:
                raise Fault("invalid_arguments", "Use --host-managed without separate permission flags.")
            channel.host.resolver.mode = execution = "native"
        else:
            channel.host.background_seconds = 600
            channel.host.max_jobs = 4
        limits = [x for x in args[1:] if x.startswith("--background-seconds=")]
        if limits:
            value = limits[0].partition("=")[2]
            if (len(limits) != 1 or not value.isascii() or not value.isdecimal()
                    or len(value) > 5 or not 600 <= int(value) <= 86400):
                raise Fault("invalid_arguments", "Use --background-seconds=600 to 86400.")
            channel.host.background_seconds = int(value)
            args = [x for x in args if x not in limits]
        jobs = [x for x in args[1:] if x.startswith("--max-jobs=")]
        if jobs:
            value = jobs[0].partition("=")[2]
            if len(jobs) != 1 or not re.fullmatch(r"[0-9]{1,2}", value) or not 1 <= int(value) <= 64:
                raise Fault("invalid_arguments", "Use --max-jobs=1 to 64.")
            channel.host.max_jobs = int(value)
            args.remove(jobs[0])
        allow_writes = host_managed or "--allow-writes" in args
        allow_tests = host_managed or "--allow-tests" in args
        options = [x for x in args[1:] if x not in ("--allow-writes", "--allow-tests", "--host-managed",
                                                    "--inline-panel", "--plugin-settings")]
        if len(set(args)) != len(args) or options not in ([], ["--compact"], ["--auto"]):
            raise Fault("invalid_arguments", "Use --mcp [--auto|--compact] [--allow-writes] [--allow-tests] "
                        "[--exec=MODE] [--background-seconds=N] [--max-jobs=N] [--aliases] [--inline-panel]")
        mode, start, words = "mcp", translate(drives, current), []
    else:
        mode, start, words = ("status", "1/", []) if args == ["--status"] else configure(args, current, drives)
    script = mode in ("script", "check-script")
    if procedure_options and not script:
        raise Fault("invalid_arguments", "These options require a procedure.")
    one_shot = bool(words) and not script
    host = Host(drives, release, shared=one_shot)
    host.windows = channel
    lang = language or windows_language()
    if lang.digest != release["catalogue"]:
        raise Fault("catalogue_mismatch")
    ctx = LintelContext(host=host, language=lang, gui=mode == "interactive")
    if aliases:
        from .output import DirectiveAliases
        ctx.aliases = DirectiveAliases(lang)
    channel.ctx = ctx
    ctx.background_seconds = channel.host.background_seconds
    ctx.one_shot = one_shot
    ctx.job_stdout = channel.stdout
    ctx.job_input_limit = brick.LIMITS["input"]
    cwd = ctx.resolve(start)
    if not cwd.is_dir():
        raise Fault("not_a_tier", "Starting tier unavailable. Choose --cd 1/ or --here.")
    ctx.cwd = cwd
    engine = Engine(context=ctx)
    host.services.message("opened " + mode)
    try:
        if mode == "status":
            print(json.dumps(status(engine), ensure_ascii=True, separators=(",", ":")))
            return 0
        if mode == "mcp":
            from .mcp import serve

            return serve(engine, options[0][2:] if options else "brief",
                         allow_writes=allow_writes, allow_tests=allow_tests, execution=execution,
                         host_managed=host_managed, inline_panel="--inline-panel" in args,
                         plugin_settings="--plugin-settings" in args)
        if mode == "session":
            from .mcp import Session

            return Session(engine).run()
        if mode != "json":
            from .terminal import Console

            host.console = Console(engine)
            host.guiprint = host.console.write
        if script:
            from .bpl import run_file

            return run_file(engine, words[0], words[1:], check=mode == "check-script", options=procedure_options)
        if words:
            text = sentence(words)
            parsed = []
            with contextlib.suppress(Fault):
                parsed = lang.parse(text)
            # Only a standalone command can consume the input pipe. A session
            # uses its explicit attachment protocol and never borrows stdin.
            consumers = [s for s in parsed if uses_input(s)]
            if len(consumers) > 1:
                raise Fault("invalid_input", "Use a single input consumer per command.")
            data = None
            if consumers and not sys.stdin.isatty():
                data = sys.stdin.buffer.read(brick.LIMITS["input"] + 1)
                if len(data) > brick.LIMITS["input"]:
                    raise Fault("input_too_large", "Supply larger program input with input from FILE.")
            from .mcp import text_input

            with text_input(ctx, data) as fields:
                if mode == "json":
                    return brick.execute(engine, text, setup_ms=round(1000 * (time.monotonic() - started), 3), **fields)
                host.foreground = len(parsed) == 1 and parsed[0].name == "run"
                return host.console.submit(text, **fields)
        if mode == "interactive":
            return host.console.interact()
        code = 0
        for line in sys.stdin:
            if line.strip():
                code = host.console.submit(line.rstrip("\r\n")) or code
                if host.exit:
                    break
        return code
    finally:
        host.services.message("closed " + mode)
        engine.shutdown()
        host.operations.close()
