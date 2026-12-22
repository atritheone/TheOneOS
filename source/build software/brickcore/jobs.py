"""Typed Runner jobs. Every private operation goes back through the broker."""

import base64
import contextlib
import time

from .broker import ENVIRONMENT, MAX_INPUT
from .context import Fault, result, seconds


def request(ctx, method, **fields):
    if not ctx.host:
        raise Fault("provider_unavailable", provider="operations")
    response = ctx.host.opsrequest(dict(op="BRICK_JOB", method=method, **fields), timeout=6.0)
    if not response:
        raise Fault("broker_unavailable" if method != "start" else "outcome_unknown")
    if response.get("status") != "ok":
        code = response.get("code", "job_unavailable")
        raise Fault(
            code,
            response.get("message", ""),
            status="denied" if code == "permission_denied" else "failed",
            correlation=response.get("correlation"),
        )
    return response


def lookup(ctx, key):
    if key in ctx.jobs:
        return key
    matches = [k for k, row in ctx.jobs.items() if key in (str(row["pid"]), row["name"], row["order"])]
    if len(matches) > 1:
        raise Fault("ambiguous_operation", choices=matches)
    if not matches:
        raise Fault("job_unavailable")
    return matches[0]


def start(ctx, path, args, cwd, data=b"", duration=600):
    if len(data) > MAX_INPUT:
        raise Fault("input_too_large", maximum=MAX_INPUT)
    if not ctx.host:
        raise Fault("provider_unavailable", provider="operations")
    roots = ("/master/", "/software/", "/.ephemeral/volumes/")
    allowed = getattr(ctx, "program_allowed", None)
    location = allowed(path) if allowed else str(path).startswith(roots)
    if not location or not str(path).lower().endswith(".py"):
        raise Fault("catalogue_denied", status="denied")
    if not path.is_file():
        raise Fault("not_found", path=ctx.display(path))
    if len(args) > 6 or any(len(x.encode()) > 256 or "\n" in x or "\r" in x for x in args):
        raise Fault("invalid_arguments")
    ctx.verify()
    response = request(
        ctx,
        "start",
        arguments=[str(path), *args],
        environment=ctx.environment,
        cwd=str(cwd),
        input=base64.b64encode(data).decode("ascii"),
        duration=duration,
    )
    job = response["job"]
    job["order"] = "%" + str(len(ctx.jobs) + 1)
    ctx.jobs[job["id"]] = job
    return job


def wait(ctx, key, duration, *, owning=False):
    end = time.monotonic() + duration
    try:
        while True:
            ctx.tick()
            remaining = end - time.monotonic()
            row = request(ctx, "get", job=key, wait_ms=max(0, min(150, int(remaining * 1000))))["job"]
            if row["state"] != "running":
                return row
            if remaining <= 0:
                raise Fault("wait_timed_out", status="timed_out", job=key)
    except Fault as e:
        if owning and e.status in ("cancelled", "timed_out"):
            request(ctx, "stop", job=key)
            for _ in range(8):
                if request(ctx, "get", job=key, wait_ms=150)["job"]["state"] != "running":
                    break
        raise


def log(ctx, key, stream):
    disk = bytearray()
    while True:
        ctx.tick()
        response = request(ctx, "log", job=key, stream=stream, offset=len(disk))
        disk.extend(base64.b64decode(response["data"], validate=True))
        job = response["job"]
        if len(disk) >= job[stream + "_bytes"]:
            return bytes(disk), job


def captured(ctx, key, last=None):
    values, data = [], {}
    for stream in ("stdout", "stderr"):
        raw, job = log(ctx, key, stream)
        data[stream] = raw
        if not raw:
            continue
        try:
            text = raw.decode()
            if last:
                text = "".join(text.splitlines(True)[-last:])
            values.append({"stream": stream, "text": text})
        except UnicodeError:
            values.append({"stream": stream, "base64": base64.b64encode(raw).decode("ascii")})
    return values, job, data


def completion(job, rows=None):
    state, code = job["state"], job.get("exit")
    status = {"cancelled": "cancelled", "timed_out": "timed_out", "lost": "failed"}.get(state)
    status = status or ("failed" if code else "ok")
    if any(job["dropped"].values()) and rows is not None and status == "ok":
        status = "partial"
    return result(
        [job] if rows is None else rows,
        state if not code or state != "exited" else "nonzero_exit",
        status=status,
        job=job["id"],
        exit=code,
        dropped=job["dropped"],
        schema="operation",
    )


def run(ctx, a):
    if ctx.host and a["path"] in ctx.host.RUNAPPLICATIONALIASES:
        if len(a.get("arguments", ())) > 8 or set(a) - {"path", "arguments", "front", "behind"}:
            raise Fault("invalid_arguments")
        return ctx.legacy("run", [a["path"], *a.get("arguments", []), "behind"])
    path = ctx.resolve(a["path"])
    if ctx.gui and not a.get("behind") and not set(a) - {"path", "front", "arguments"}:
        if not ctx.host:
            raise Fault("graphical_only")
        if not path.is_file():
            raise Fault("not_found")
        # A change tier earlier in this chain has only moved the context.
        ctx.verify()
        with contextlib.chdir(ctx.cwd):
            pid = ctx.host.startconsole(
                str(path), a.get("arguments", []), path.name, "-", ctx.principal[0], str(path)
            )
        return result([{"pid": pid, "name": path.name, "state": "interactive"}], "console_opened")
    cwd = ctx.resolve(a["cwd"]) if "cwd" in a else ctx.cwd
    input_data = ctx.read(ctx.resolve(a["input"]), MAX_INPUT) if "input" in a else b""
    targets = {k: ctx.resolve(a[k], write=True) for k in ("output", "errors") if k in a}
    if len(set(targets.values())) != len(targets):
        raise Fault("duplicate_destination")
    for target in targets.values():
        if ctx.record(target):
            raise Fault("already_exists")
    duration = seconds(a, 600 if a.get("behind") else 30)
    job = start(ctx, path, a.get("arguments", []), cwd, input_data, duration)
    key = job["id"]
    if a.get("behind"):
        return result([job], "launched", job=key, pid=job["pid"], schema="operation")
    wait(ctx, key, duration + 2, owning=True)
    rows, job, data = captured(ctx, key)
    receipt = completion(job, rows)
    if targets and not any(job["dropped"].values()):
        from .journal import Change

        tx = Change(ctx, "run")
        for k, target in targets.items():
            tx.put(target, data["stdout" if k == "output" else "stderr"])
        receipt.data["saved"] = tx.finish().data
    return receipt


def perform(ctx, name, a, incoming):
    if name.endswith("environment"):
        key = a["name"]
        if key not in ENVIRONMENT:
            raise Fault("environment_denied", status="denied")
        if name == "set environment":
            value = a["value"]
            if len(value.encode()) > 256 or "\n" in value or "\r" in value:
                raise Fault("invalid_environment")
            ctx.environment[key] = value
            return result(code="set")
        if key not in ctx.environment:
            raise Fault("unknown_variable")
        if name == "forget environment":
            del ctx.environment[key]
            return result(code="forgotten")
        return result([{"name": key, "value": ctx.environment[key]}], "environment")
    if name == "run":
        return run(ctx, a)
    if name in ("list operations", "session operations"):
        if a.get("here") or name == "session operations":
            return result(request(ctx, "list")["jobs"], "operations")
        if not ctx.host:
            raise Fault("provider_unavailable")
        response = ctx.host.opslistrequest()
        if not response:
            raise Fault("broker_unavailable")
        selected = a.get("filter")
        table = response["completed" if selected == "completed" else "operations"]
        rows = [
            {
                "id": row.get("identity") or str(pid),
                "pid": int(pid),
                "name": row.get("name"),
                "state": row.get("state"),
                "mode": row.get("mode"),
                "exit": row.get("exitcode"),
            }
            for pid, row in table.items()
            if not selected or selected in ("completed", row.get("name"), row.get("mode"))
        ]
        return result(rows, "operations")
    if name == "cancel request":
        raise Fault("control_frame_required", "Send a cancel control frame while the request is active.")
    if a.get("it") or name == "read its log":
        if len(incoming) != 1 or "id" not in incoming[0]:
            raise Fault("operation_required")
        key = lookup(ctx, incoming[0]["id"])
    else:
        try:
            key = lookup(ctx, a["target"])
        except Fault as e:
            if ctx.host and name == "operation details" and e.code == "job_unavailable":
                return ctx.legacy(name, [a["target"]])
            raise
    if name == "wait for":
        return completion(wait(ctx, key, seconds(a)))
    if name == "stop operation":
        request(ctx, "stop", job=key)
        job = wait(ctx, key, 2)
        return result([job], "stopped", job=key, exit=job["exit"])
    if name in ("read its log", "read log", "follow log"):
        if name == "follow log":
            try:
                wait(ctx, key, seconds(a))
            except Fault as error:
                if error.code != "wait_timed_out":
                    raise
        rows, job, _ = captured(ctx, key, a.get("last"))
        return result(
            rows,
            "log",
            job=key,
            exit=job["exit"],
            dropped=job["dropped"],
            status="partial" if any(job["dropped"].values()) else "ok",
            schema="log",
        )
    return result([request(ctx, "get", job=key)["job"]], "operation")
