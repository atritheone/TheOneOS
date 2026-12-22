"""Read-only system providers and T1OS network reads with explicit destinations."""

import base64
import contextlib
import datetime
import os
import shutil
import stat
import time

from .context import LIMITS, Fault, result, seconds
from .journal import Change


def fetch(ctx, url, duration, connect_only=False, helpers=None):
    from http.client import HTTPException, HTTPResponse
    from urllib.parse import urljoin, urlsplit

    if helpers is None:
        if not ctx.host:
            raise Fault("provider_unavailable", provider="network")
        from network import network as helpers
    deadline = min(ctx.deadline, time.monotonic() + duration)

    def remaining():
        ctx.tick()
        timeout = deadline - time.monotonic()
        if timeout <= 0:
            raise Fault("timed_out", status="timed_out")
        return timeout

    def target(value):
        if any(ord(ch) <= 32 or ord(ch) >= 127 for ch in value) or "\\" in value:
            raise Fault("invalid_url")
        parsed = urlsplit(value)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
            or len(value) > 2048
        ):
            raise Fault("invalid_url")
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        return parsed, (parsed.scheme, parsed.hostname, port)

    url = url if "://" in url else "http://" + url
    _, origin = target(url)
    try:
        for count in range(4):
            parsed, current = target(url)
            if current != origin:
                raise Fault("redirect_denied", "Request the new origin explicitly.", status="denied")
            scheme, host, port = current
            address = helpers.resolvename(host)
            with contextlib.ExitStack() as stack:
                socket = helpers.opentcp(address, port, timeout=remaining())
                if socket is None:
                    raise Fault("connection_failed")
                stack.callback(socket.close)
                if scheme == "https":
                    socket = helpers.opentls(socket, host)
                    if socket is None:
                        raise Fault("tls_failed")
                    stack.callback(socket.close)
                if connect_only:
                    return b"", {"host": host, "port": port, "scheme": scheme, "connected": True}
                path = (parsed.path or "/") + ("?" + parsed.query if parsed.query else "")
                socket.settimeout(remaining())
                socket.sendall(
                    (
                        f"GET {path} HTTP/1.1\r\nHost: {parsed.netloc}\r\nUser-Agent: T1OS-Brick/2\r\n"
                        "Accept-Encoding: identity\r\nConnection: close\r\n\r\n"
                    ).encode("ascii")
                )
                response = stack.enter_context(HTTPResponse(socket))
                response.begin()
                if response.status in (301, 302, 303, 307, 308):
                    if not response.getheader("Location"):
                        raise Fault("invalid_redirect")
                    url = urljoin(url, response.getheader("Location"))
                    continue
                if response.status < 200 or response.status >= 300:
                    raise Fault("http_error", http_status=response.status)
                headers = {
                    k.lower(): v[:512]
                    for k, v in response.getheaders()
                    if k.lower() in ("content-type", "content-length", "date", "last-modified", "etag")
                }
                if response.getheader("Content-Encoding", "identity").casefold() != "identity":
                    raise Fault("unsupported_content_encoding")
                length = response.length
                if length is not None and length > LIMITS["file"]:
                    raise Fault("response_too_large")
                data = bytearray()
                while True:
                    socket.settimeout(remaining())
                    block = response.read1(65536)
                    if not block:
                        break
                    ctx.tick(len(block))
                    if len(data) + len(block) > LIMITS["file"]:
                        raise Fault("response_too_large")
                    data.extend(block)
                if length is not None and length != len(data):
                    raise Fault("incomplete_response")
                return bytes(data), {
                    "http_status": response.status,
                    "headers": headers,
                    "redirects": count,
                    "bytes": len(data),
                }
        raise Fault("redirect_limit")
    except TimeoutError:
        raise Fault("timed_out", status="timed_out") from None
    except HTTPException:
        raise Fault("invalid_response") from None


def network(ctx, name, a):
    path = None
    if name == "download":
        path = ctx.resolve(a["path"], write=True)
        if ctx.record(path):
            raise Fault("already_exists")
    data, metadata = fetch(
        ctx,
        a["url"],
        seconds(a),
        connect_only=name == "check connection to",
        helpers=getattr(ctx, "network", None),
    )
    if name == "check connection to":
        return result([metadata], "connected")
    if path:
        tx = Change(ctx, name)
        tx.put(path, data)
        answer = tx.finish()
        answer.data.update(metadata)
        return answer
    fmt = a.get("format", "text").casefold()
    if fmt == "bytes":
        items = [{"base64": base64.b64encode(data).decode(), "byte": 1, "length": len(data)}]
    else:
        from .records import parse_data

        items = parse_data(data, fmt, None)
    return result(items, "received", schema=fmt, **metadata)


def services(ctx, name, a):
    if not ctx.host:
        raise Fault("provider_unavailable")
    response = ctx.host.opslistrequest()
    if not response:
        raise Fault("broker_unavailable")
    entries = []
    for pid, row in response["operations"].items():
        label = str(row.get("name", "")).casefold().removesuffix(" server")
        if not label or row.get("user") == "desktop":
            continue
        if "name" not in a or a["name"].casefold() == label:
            entries.append(
                {"name": label, "pid": int(pid), "state": row.get("state"), "started": row.get("started")}
            )
    if name == "show services":
        return result(entries, "services")
    if not entries:
        raise Fault("service_unavailable")
    if len(entries) != 1:
        raise Fault("ambiguous_service")
    if name == "show service":
        return result(entries, "service")
    row = response["operations"][str(entries[0]["pid"])]
    location = row.get("log") or ""
    if not location.startswith("/the one/logs/") or "/" in location[len("/the one/logs/") :]:
        raise Fault("log_unavailable")
    from .files import read

    return read(ctx, {"path": "1" + location, "last": a.get("last", 30)}, ())


def perform(ctx, name, a, incoming):
    if name in ("receive", "download", "check connection to"):
        return network(ctx, name, a)
    if name in ("show services", "show service", "read service log"):
        return services(ctx, name, a)
    if name == "watch system performance":
        if not ctx.host:
            raise Fault("provider_unavailable")
        end = time.monotonic() + seconds(a)
        rows = []
        while time.monotonic() < end:
            response = ctx.host.opslistrequest(resources=True)
            if not response:
                raise Fault("broker_unavailable")
            rows.append(
                dict(response["system"], sampled=response["sampled"], processes=len(response["operations"]))
            )
            ctx.pause(min(a["interval"], end - time.monotonic()))
        return result(rows, "samples")
    if name == "show space on drive":
        if a["drive"] not in ctx.drives:
            raise Fault("drive_unavailable")
        total, used, free = shutil.disk_usage(ctx.drives[a["drive"]])
        return result([{"drive": a["drive"], "total": total, "used": used, "free": free}])
    if name in ("show permissions for", "explain access to"):
        path = ctx.resolve(a["path"])
        try:
            ctx.authorize(path, write=True)
            policy = True
        except Fault:
            policy = False
        info = path.stat()
        return result(
            [
                {
                    "path": ctx.display(path),
                    "mode": stat.filemode(info.st_mode),
                    "read": os.access(path, os.R_OK),
                    "policy_permits_write": policy,
                    "write": policy and os.access(path, os.W_OK),
                    "execute": os.access(path, os.X_OK),
                    "advisory": True,
                }
            ],
            "permissions",
        )
    if name == "show current session":
        return result(
            [
                {
                    "user": ctx.principal[0],
                    "tier": ctx.display(),
                    "language": 2,
                    "graphical": ctx.gui,
                    "authenticated": ctx.principal[1] is not None,
                }
            ],
            "session",
        )
    if name == "show time":
        zone = a.get("zone") or (ctx.host.configuredtimezone() if ctx.host else "UTC")
        if zone.casefold() == "utc":
            tz = datetime.UTC
        elif ctx.host:
            tz = ctx.host.timezoneobject(zone)
        else:
            raise Fault("timezone_unavailable")
        epoch = time.time()
        now = datetime.datetime.fromtimestamp(epoch, tz)
        return result(
            [
                {
                    "time": now.isoformat(),
                    "unix": epoch,
                    "zone": zone,
                    "local": ctx.host.displaytimestamp(epoch) if ctx.host else now.isoformat(),
                }
            ]
        )
    if name == "calculate":
        from GODDESS.calculation import evaluate, format_value

        try:
            value = evaluate(a["expression"])
        except (SyntaxError, ArithmeticError, ValueError):
            raise Fault("invalid_expression") from None
        return result(
            [
                {
                    "value": value.numerator if value.denominator == 1 else format_value(value),
                    "numerator": value.numerator,
                    "denominator": value.denominator,
                }
            ],
            "calculated",
        )
    raise Fault("provider_unavailable")
