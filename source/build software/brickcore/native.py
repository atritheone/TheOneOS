"""Read native T1OS state through existing APIs without scraping a displayed table."""

from pathlib import Path

from .context import Fault, result

PYTHON = {
    "python status": ("status", None),
    "check python": ("check_modules", None),
    "python history": ("history", "history"),
    "list python modules": ("list_modules", "modules"),
    "show python module": ("show_module", "modules"),
    "find python module": ("find_module", None),
    "list python updates": ("list_updates", "updates"),
}


def python(ctx, name, args):
    host = ctx.host
    operation, key = PYTHON[name]
    fields = {"limit": 50} if operation == "history" else {}
    if "module" in args:
        fields["name"] = args["module"]
    if operation == "check_modules":
        status = host.pythoncall("status", quiet=True)
        if not status.get("ok"):
            raise Fault(status.get("code", "python_unavailable"), status.get("message", ""))
    response = host.pythoncall(
        operation, fields, timeout=120 if operation in ("check_modules", "list_updates") else 30, quiet=True
    )
    if not response.get("ok"):
        raise Fault(response.get("code", "python_unavailable"), response.get("message", ""))
    data = response.get("data", {})
    # Keep large module lists in the paged item stream only.
    meta = {k: v for k, v in data.items() if k != key and isinstance(v, (str, bool, int, float))}
    return result(data.get(key, []) if key else [data], response.get("code", "ok"), data=meta)


def read_drives(ctx, a):
    host = ctx.host
    host.loaddrives(force=True)
    ctx.refresh()
    if "drive" in a and a["drive"] not in ctx.drives:
        raise Fault("drive_unavailable", drive=a["drive"])
    for number, root in sorted(ctx.drives.items()):
        if "drive" in a and a["drive"] != number:
            continue
        mount = host.drivemountinformation(str(root)) or {}
        info = host.DRIVES[number]
        total, available = host.drivespace(str(root))
        yield {
            "number": number,
            "path": f"{number}/",
            "label": info.get("label"),
            "total": total,
            "free": available,
            "read_only": bool(info.get("read_only") or mount.get("read_only")),
            "removable": bool(info.get("removable")),
            "filesystem": mount.get("filesystem") or info.get("filesystem"),
        }


def rubbish(ctx, a):
    ctx.verify()
    rows = []
    for entry in ctx.host.rubbishrecords():
        if entry["user"] != ctx.principal[0] or ("target" in a and a["target"] != entry["id"]):
            continue
        where = Path(entry["origpath"])
        ctx.authorize(where)
        rows.append(
            {
                "id": entry["id"],
                "name": entry["name"],
                "original": ctx.display(where),
                "size": int(entry["size"]),
                "deleted": int(entry["deletedts"]),
                "kind": "tier" if entry["isdir"] == "1" else "file",
            }
        )
    if not rows and "target" in a:
        raise Fault("not_found")
    return result(rows, "rubbish")


def drivers(ctx, a):
    host = ctx.host
    state = host.driverstate()
    skipped, failed = state.get("skipped", {}), state.get("failed", {})
    registered = set(state.get("loaded", ())) | set(skipped) | set(failed)
    # A kernel with built-in drivers may have an empty load manifest. Its
    # exported module tiers also include built-ins. Do not label them loaded.
    names = registered
    if not names:
        import os
        import re

        with os.scandir(host.BRICKDRIVEMODULESTATE) as modules:
            names = {
                item.name
                for item in modules
                if item.is_dir(follow_symlinks=False)
                and re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", item.name)
            }
    names = sorted(names, key=str.casefold)
    if "driver" in a:
        names = [key for key in names if key.casefold() == a["driver"].casefold()]
    if not names:
        raise Fault("not_found" if "driver" in a else "driver_state_unavailable")
    for key in names:
        ctx.tick()
        condition = (
            "failed"
            if key in failed
            else "skipped"
            if key in skipped
            else "loaded"
            if registered
            else "present"
        )
        devices = host.driverdevices(key, state)
        row = {
            "name": key,
            "version": host.driverversion(key) or "kernel",
            "state": condition,
            "source": "driver_manager" if registered else "kernel",
            "device_count": len(devices),
            "detail": failed.get(key) or skipped.get(key),
        }
        if "driver" in a:
            row["devices"] = devices
        yield row


def networks(host, name):
    if name == "list network interfaces":
        return host.networkinterfacesdata()
    if name == "list wifi networks":
        state = host.networkreadjson(host.BRICKWIRELESSSTATE, {"networks": []})
        rows, seen = [], set()
        for row in state.get("networks", []):
            ssid = row.get("ssid") if isinstance(row, dict) else None
            if not isinstance(ssid, str) or not ssid or ssid in seen or not ssid.isprintable():
                continue
            seen.add(ssid)
            rows.append({"name": ssid, "security": row.get("security"), "signal": row.get("signal")})
        return rows
    config = host.networkreadconfig()
    if name == "dns status":
        return [{"mode": config.get("dns", "automatic"), "servers": host.networkdnsservers()}]
    if name == "firewall status":
        state = host.networkreadjson(host.BRICKFIREWALLSTATE)
        return [
            {
                "profile": state.get("profile") or config.get("firewall", "protected"),
                "active": bool(state.get("active")),
            }
        ]
    state = host.networkreadjson(host.BRICKNETWORKSTATE)
    summary = {
        "connected": bool(state.get("connected")),
        "interface": state.get("interface") or config.get("interface"),
        "type": state.get("type"),
        "name": state.get("name"),
    }
    if name == "network details":
        summary.update({k: state.get(k) for k in ("address", "gateway", "server", "mac")})
        summary["automatic"] = str(config.get("dhcp", "true")).casefold() == "true"
    return [summary]


def perform(ctx, name, a, incoming):
    host = ctx.host
    if not host:
        raise Fault("provider_unavailable")
    host.loadbrickservices()
    if name in PYTHON:
        return python(ctx, name, a)
    if name in ("list drives", "drive details"):
        return result(read_drives(ctx, a), "drives")
    if name in ("list rubbish", "rubbish details"):
        return rubbish(ctx, a)
    if name in ("list system drivers", "system driver details"):
        return result(drivers(ctx, a), "drivers")
    if name in (
        "network",
        "network details",
        "list network interfaces",
        "dns status",
        "firewall status",
        "list wifi networks",
    ):
        return result(networks(host, name), "network")
    if name == "version":
        return result([{"version": host.OSVERSION}])
    if name == "role":
        return result([{"role": host.arch.loadrole()}])
    if name == "terminal name":
        return result([{"name": host.readsmallsetting(host.BRICKTERMINALNAMEFILE, "t1os")}])
    if name == "system performance":
        response = host.opslistrequest(resources=True)
        if not response:
            raise Fault("broker_unavailable")
        return result(
            [{**response["system"], "sampled": response["sampled"], "processes": len(response["operations"])}]
        )
    if name == "startup operations":
        entries = host.startupoperations(timeout=3.0).get("operations", [])
        return result(
            [
                {"order": n, "mode": row.get("mode"), "software": row.get("software")}
                for n, row in enumerate(entries, 1)
            ]
        )
    if name in ("list software", "software details"):
        apps = host.softwarecatalogue()
        if apps is None:
            raise Fault("broker_unavailable")
        if "software" in a:
            key = a["software"].casefold()
            apps = [app for app in apps if app["name"].casefold() == key] or [
                app for app in apps if key in app["name"].casefold()
            ]
            if len(apps) > 1:
                raise Fault("ambiguous_software", choices=[app["name"] for app in apps])
            if not apps:
                raise Fault("not_found")
        fields = ("name", "handler", "profile", "startup", "running", "path")
        return result([{key: app.get(key) for key in fields} for app in apps], "software")
    raise Fault("provider_unavailable")
