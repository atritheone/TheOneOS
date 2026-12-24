"""Direct provider dispatch within the calling Brick process."""

import time
import windows_brick as brick
from . import files, providers, transactions
import os
import sys
from pathlib import Path

from .drives import k
from .executables import CONTROLS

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
        self.host = providers.Host(mapping(descriptors))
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
                elif op == "prepare_tree":
                    cost["bytes"] += sum(len(data) for _, data, _ in args["entries"] if data is not None)

    def invoke(self, op, args):
        host = self.host
        volumes = host.volumes
        limit = os.getenv("LINTEL_WINDOWS_ROOT")
        if limit:
            limit = Path(limit).resolve(strict=True)
        if limit:
            paths = [args[f] for f in ("path", "target", "scratch") if f in args]
            paths.extend(args.get("records", {}))
            if op == "windows" and args.get("name") == "launch windows":
                paths.append(args["args"]["path"])
            for name in paths:
                if not files.translate(volumes, name)[2].is_relative_to(limit):
                    raise PermissionError()
        if op == "hello":
            value = dict(
                protocol=1,
                readers=max(1, min(4, int(os.environ.get("LINTEL_READERS", "4")))),
                writers=False,
                batch_reads=os.getenv("LINTEL_READERS") in ("2", "4"),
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
            value = files.pipeline(volumes, cancel=self.ctx.cancel, **args)
        elif op == "files":
            value = files.run(volumes, args)
        elif op == "prepare_tree":
            self.reserved, value = transactions.prepare(volumes, held=self.held, **args)
        elif op == "publish_tree":
            if not self.reserved or self.reserved[:2] != (args["target"], args["scratch"]):
                raise PermissionError()
            owned, self.reserved = self.reserved, None
            value = transactions.publish(volumes, owned, self.held)
        elif op == "stage":
            value = transactions.stage_file(volumes, self.reservations, self.held, **args)
        elif op == "commit_file":
            value = transactions.commit_file(volumes, self.reservations, self.held, **args)
        elif op == "verify":
            value = files.verify(volumes, args["records"])
        elif op == "windows":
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
            job = self.call("windows", name="launch windows", args=request)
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
        if name == "stop operation":
            job.stop()
        if name in ("wait for", "follow log", "stop operation"):
            end = time.monotonic() + brick.seconds(args)
            while not job.done.is_set() and time.monotonic() < end:
                ctx.tick()
                if name == "follow log" and job.length != job.offset:
                    break
                job.done.wait(0.04)
        if name in ("read its log", "read log", "follow log"):
            return job.logs(ctx, args, follow=name == "follow log")
        return brick.Result(**job.report(details=name == "operation details"))

    def provide(self, ctx, step, args, incoming):
        name = step.name
        ctx.native_page = self.host.page
        if name == "find windows tool":
            exe, _, _ = self.host.resolver.prepare(ctx, args)
            return brick.result([dict(name=exe.stem, path=str(exe))], "resolved")
        if step.spec.family == "windows":
            request = dict(args)
            if name == "launch windows":
                if hasattr(ctx, "connector_policy"):
                    prepared = getattr(ctx, "prepared_launch", None)
                    if not prepared or prepared[0] is not step or getattr(ctx, "disconnected", False):
                        raise brick.Fault("launch_not_authorised", status="denied")
                    exe, cwd, expected = prepared[1]
                    ctx.prepared_launch = None
                else:
                    exe, cwd, expected = self.host.resolver.prepare(ctx, args)
                request["_resolved"] = (exe, expected)
                if args.get("front") and (not ctx.gui or args.get("behind")):
                    raise brick.Fault("interactive_console_required")
                request["path"] = ctx.display(cwd)
                if args.get("front"):
                    return self.console_job(ctx, request)
                if not args.get("behind"):
                    launched = self.call("windows", name=name, args={**request, "behind": True})
                    target = launched["items"][0]["id"]
                    try:
                        while True:
                            ctx.tick()
                            job = self.call("poll_job", target=target)
                            if job is not None:
                                return brick.Result(**job)
                    except brick.Fault:
                        self.host.jobs[target].stop("cancelled")
                        raise
            return brick.Result(**self.call("windows", name=name, args=request))
        if name == "session operations" and (hasattr(ctx, "connector_policy") or self.host.jobs):
            self.host.prune()
            rows = [j.report(details=True)["items"][0] for j in self.host.jobs.values() if hasattr(j, "finished")]
            if not hasattr(ctx, "connector_policy"):
                rows.extend(brick.job_request(ctx, "list")["jobs"])
            return brick.result(rows, "operations")
        if name in CONTROLS or name == "read its log":
            target = args.get("target")
            if name == "read its log" or args.get("it"):
                if len(incoming) == 1:
                    target = incoming[0].get("id")
            if str(target).startswith("WIN") or hasattr(ctx, "connector_policy"):
                return self.operation(ctx, name, target, args)
        if "complete_lines" in args:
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
