"""Per-volume shell log and explicit, content-bound Brick startup registrations."""

import contextlib
import datetime
import fcntl
import hashlib
import json
import os

from brickcore.approvals import quote
from brickcore.context import Fault, result
from brickcore.journal import persist

STARTUP = {"add startup operation", "change startup operation", "remove startup operation"}


class Services:
    def __init__(self, host):
        self.host = host
        self.path = host.data / "startup.json"
        self.log = host.data / "brick.log"

    def message(self, event):
        # Record only lifecycle events. Do not log directives or file data.
        now = datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
        with contextlib.suppress(OSError), self.log.open("a+", encoding="utf-8") as out:
            fcntl.flock(out, fcntl.LOCK_EX)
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
            fcntl.flock(lock, fcntl.LOCK_EX)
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
