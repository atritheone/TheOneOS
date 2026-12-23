"""Private RPC for the Windows Python host. Neither terminal stream carries RPC."""

import hashlib
import hmac
import json
import os
import re
import select
import socket
import struct
import threading
import time

from brick import brick

MAX = 40 * 1024 * 1024


def address(token):
    if not re.fullmatch("[a-f0-9]{64}", token):
        raise ValueError("invalid channel")
    return "\0lintel-" + hashlib.sha256(token.encode()).hexdigest()


def relay(token):
    # Child of the launcher, in a separate WSL session. Its pipes are inherited
    # only by this relay. A foreground program can freely borrow all three fds.
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(address(token))
        sock.listen(1)
        sock.settimeout(12)
        with sock.accept()[0] as conn:
            if (
                struct.unpack(
                    "3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
                )[1]
                != os.getuid()
            ):
                raise PermissionError()
            conn.settimeout(5)
            proof = bytearray()
            while len(proof) < 64:
                part = conn.recv(64 - len(proof))
                if not part:
                    raise ConnectionError("Incomplete Windows handshake")
                proof.extend(part)
            if not hmac.compare_digest(proof, token.encode()):
                raise PermissionError()
            conn.settimeout(None)
            while True:
                ready = select.select([0, conn], [], [])[0]
                if 0 in ready:
                    block = os.read(0, 65536)
                    if not block:
                        return 0
                    conn.sendall(block)
                if conn in ready:
                    block = memoryview(conn.recv(65536))
                    if not block:
                        return 0
                    while block:
                        block = block[os.write(1, block) :]


class Channel:
    def __init__(self, token=None, pipes=None):
        self.lock = threading.Lock()
        self.pending = []
        self.batch_lock = threading.Lock()
        self.sequence = 0
        self.transferred = 0
        if pipes:
            self.src, self.dst = pipes
        else:
            sock = socket.socket(socket.AF_UNIX)
            until = time.monotonic() + 10
            while True:
                try:
                    sock.connect(address(token))
                    break
                except ConnectionRefusedError:
                    if time.monotonic() >= until:
                        raise
                    time.sleep(0.02)
            sock.sendall(token.encode())
            self.src = sock.makefile("rb")
            self.dst = sock.makefile("wb")
            sock.close()
        from pathlib import Path
        self.engine = json.loads(Path(__file__).with_name("release.json").read_bytes())["engine"]
        self.features = self.call("hello", engine=self.engine)
        self.key = self.features.pop("key")

    def call(self, op, **params):
        with self.lock:
            if op != "hello":
                params["key"] = self.key
            self.sequence += 1
            data = json.dumps(
                [1, self.sequence, op, params], separators=(",", ":")
            ).encode()
            if len(data) > MAX:
                raise brick.Fault("limit_exceeded")
            self.dst.write(struct.pack("<I", len(data)) + data)
            self.dst.flush()
            size = self.src.read(4)
            if (
                len(size) != 4
                or not 0 < (length := int.from_bytes(size, "little")) <= MAX
            ):
                raise brick.Fault("windows_disconnected")
            self.transferred += len(data) + length + 8
            version, seq, error, reply = json.loads(self.src.read(length))
            if version != 1 or seq != self.sequence:
                raise brick.Fault("windows_protocol_error")
            if error:
                raise brick.Fault(error, **reply)
            return reply

    def read_group(self, op, **params):
        # Coalesce only concurrent file reads. A branch using the guest never
        # needs to participate in a barrier. Every waiter gets its own outcome.
        from concurrent.futures import Future
        slot = Future()
        with self.batch_lock:
            leader = not self.pending
            self.pending.append((slot, params))
        if leader:
            time.sleep(0.001)
            with self.batch_lock:
                group, self.pending = self.pending, []
            try:
                replies = self.call("files_batch", requests=[p for _, p in group])
                if len(replies) != len(group):
                    raise brick.Fault("windows_protocol_error")
                for (future, _), (error, value) in zip(group, replies):
                    if error:
                        future.set_exception(brick.Fault(error, **value))
                    else:
                        future.set_result(value)
            except BaseException as exc:
                for future, _ in group:
                    if not future.done():
                        future.set_exception(exc)
        return slot.result()

    def console_job(self, ctx, request):
        import base64
        import termios
        import tty
        from terminal import ENTER, LEAVE, emit

        old, target = termios.tcgetattr(0), None
        try:
            emit(LEAVE)
            tty.setraw(0, termios.TCSANOW)
            request["size"] = list(os.get_terminal_size())
            job = self.call("windows", name="launch windows", args=request)
            target = job["items"][0]["id"]
            while True:
                ctx.tick()
                chunk = os.read(0, 4096) if select.select([0], [], [], 0)[0] else b""
                reply = self.call("console_io", target=target, size=list(os.get_terminal_size()),
                                  data=base64.b64encode(chunk).decode())
                view = memoryview(base64.b64decode(reply["output"], validate=True))
                while view:
                    view = view[os.write(1, view):]
                if reply["done"]:
                    target = None
                    if reply["timedout"]:
                        raise brick.Fault("timed_out", status="timed_out")
                    code = reply["exit"]
                    return brick.result([], "nonzero_exit" if code else "exited",
                                        status="failed" if code else "ok", exit=code)
        finally:
            termios.tcsetattr(0, termios.TCSANOW, old)
            emit(ENTER)
            if ctx.host.console and ctx.host.console.screen:
                ctx.host.console.screen.previous = None
                ctx.host.console.redraw()
            if target:
                self.call("windows", name="stop operation", args={"target": target})

    def provide(self, ctx, step, args, incoming):
        name = step.name
        if step.spec.family == "windows":
            request = dict(args)
            if name == "launch windows":
                if args.get("front") and (not ctx.gui or args.get("behind")):
                    raise brick.Fault("interactive_console_required")
                request["path"] = ctx.display(ctx.resolve(args.get("path", ".")))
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
                        self.call("windows", name="stop operation", args={"target": target})
                        raise
            return brick.Result(**self.call("windows", name=name, args=request))
        if name in (
            "wait for",
            "read log",
            "follow log",
            "operation details",
            "stop operation",
        ):
            if str(args.get("target", "")).startswith("WIN"):
                return brick.Result(**self.call("windows", name=name, args=args))
        if step.spec.family == "repositories" and self.features.get("remote") == name:
            path = ctx.resolve(args["path"], links=False)
            if not brick.inside(path, ctx.cwd):
                raise brick.Fault("outside_workspace", status="denied")
            return brick.Result(
                **self.call(
                    "git",
                    name=name,
                    args=args,
                    path=ctx.display(path),
                    cwd=ctx.display(),
                )
            )
        if (
            not getattr(ctx, "pure_read", False)
            or hasattr(ctx, "workspace")
            or incoming
            or ctx.versions
            or ctx.demand
        ):
            return NotImplemented
        repo = step.spec.family == "repositories" and name in self.features["git"]
        if not repo and (
            self.features.get("guest_reads")
            or name not in self.features["files"]
            or args.get("each")
            or args.get("streaming")
            or name == "read"
            and (
                args.get("format") in ("json", "jsonl", "toml", "records")
                or args.get("rows")
            )
        ):
            return NotImplemented
        path = ctx.lexical_path(args.get("path", "."))
        number = ctx.drive(path)
        if number not in self.features["drives"]:
            return NotImplemented
        ctx._scope(path, metadata=True)
        if repo and not brick.inside(path, ctx.cwd):
            raise brick.Fault("outside_workspace", status="denied")
        started = time.monotonic()
        before = self.transferred
        parallel = (not repo and getattr(ctx, "independent", False) and self.features.get("batch_reads"))
        data = (self.read_group if parallel else self.call)(
            "git" if repo else "files",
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
            ctx.metrics.update(route="windows", provider_ms=round((time.monotonic()-started)*1000,3),
                               provider_bytes=self.transferred-before, provider_batches=1)
        if data.pop("guest_required", False):
            return NotImplemented
        for key, stamp in data.pop("observations", {}).items():
            drive, _, rel = key.partition("/")
            ctx.record(ctx.drives[int(drive)] / rel, ("win", *stamp))
        ctx.tick(data.pop("bytes", 0), data.pop("entries", 0))
        ctx.tick()
        return brick.Result(**data)
