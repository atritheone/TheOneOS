"""Version 2 requests, exact pages, receipts and bounded JSON Lines output."""

import base64
import json
import re
import threading
import time

from .context import LIMITS, Context, Fault, digest, encode, failure, ident, result
from .executor import elapsed, sequence, validate

ID = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")
COMMON = {"id", "v", "op"}
SUBMIT = {"cwd", "route", "language", "key", "input", "upload", "timeout_ms", "page_rows"}
FIELDS = {
    "hello": set(),
    "submit": SUBMIT | {"text"},
    "call": SUBMIT | {"call"},
    "page": {"cursor", "page_rows"},
    "complete": {"text"},
    "upload": {"size", "sha256"},
    "chunk": {"upload", "index", "base64"},
    "finish": {"upload"},
    "cancel": {"target"},
    "close": set(),
}


def trim(ctx):
    now = time.monotonic()
    for collection in (ctx.uploads, ctx.cursors):
        for k in list(collection):
            if collection[k]["expires"] < now:
                del collection[k]
    for key in list(ctx.plans):
        if now - ctx.plans[key].created > LIMITS["plan_seconds"]:
            del ctx.plans[key]


def upload(ctx, op, frame):
    if op == "upload":
        size, sha = frame["size"], frame["sha256"]
        if type(size) is not int or not 0 <= size <= LIMITS["input"] or len(ctx.uploads) >= LIMITS["uploads"]:
            raise Fault("limit_exceeded")
        if not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{64}", sha):
            raise Fault("invalid_digest")
        key = ident("U")
        ctx.uploads[key] = {
            "data": bytearray(),
            "next": 0,
            "expires": time.monotonic() + 300,
            "size": size,
            "sha": sha,
            "ready": False,
        }
    else:
        key = frame["upload"]
        value = ctx.uploads.get(key) if isinstance(key, str) else None
        if value is None or value["ready"]:
            raise Fault("upload_unavailable")
        if op == "chunk":
            if type(frame["index"]) is not int or frame["index"] != value["next"]:
                raise Fault("out_of_order")
            if not isinstance(frame["base64"], str):
                raise Fault("invalid_chunk")
            try:
                block = base64.b64decode(frame["base64"], validate=True)
            except ValueError:
                raise Fault("invalid_chunk") from None
            if not block or len(value["data"]) + len(block) > value["size"]:
                raise Fault("invalid_chunk")
            value["data"].extend(block)
            value["next"] += 1
        else:
            if len(value["data"]) != value["size"] or digest(value["data"]) != value["sha"]:
                raise Fault("digest_mismatch")
            value["ready"] = True
    return {"status": "ok", "code": op, "upload": key, "index": ctx.uploads[key]["next"]}


def page(ctx, data, rows=200, cursor=None):
    items = data["items"]
    start = cursor["position"] if cursor else 0
    end, size = start, 0
    while end < len(items) and end - start < rows:
        length = len(encode(items[end])) + 1
        if end > start and size + length > LIMITS["page"]:
            break
        size += length
        end += 1
    key = None
    if end < len(items):
        if cursor is None:
            cursor = {
                "data": data,
                "cwd": ctx.cwd,
                "versions": dict(ctx.versions),
                "origin": ctx.id,
                "bytes": len(encode(items)),
                "expires": time.monotonic() + LIMITS["retention"],
            }
            while ctx.cursors and (
                len(ctx.cursors) >= LIMITS["cursors"]
                or sum(c["bytes"] for c in ctx.cursors.values()) + cursor["bytes"] > LIMITS["total"]
            ):
                ctx.cursors.popitem(last=False)
        key = ident("R")
        cursor["position"] = end
        ctx.cursors[key] = cursor
    return {
        **data,
        "items": items[start:end],
        "complete": end == len(items),
        "next": key,
        "offset": start,
        "rows": end - start,
        "total_rows": len(items),
        "page_bytes": size,
        "reason": "page_limit" if key else None,
    }


def resume(ctx, key, rows):
    saved = ctx.cursors.get(key) if isinstance(key, str) else None
    if not saved:
        saved = next((value for value in ctx.cursors.values() if value["origin"] == key), None)
        if saved:
            key = next(k for k, value in ctx.cursors.items() if value is saved)
    if not saved:
        raise Fault("unknown_cursor")
    if ctx.cwd != saved["cwd"]:
        raise Fault("stale_cursor")
    ctx.recheck(saved["versions"], "stale_cursor")
    del ctx.cursors[key]
    return page(ctx, saved["data"], rows, saved)


def key_path(ctx, key):
    if not isinstance(key, str) or not ID.fullmatch(key):
        raise Fault("invalid_key")
    return ctx.state / ("key-" + digest(key.encode()) + ".json")


def read_key(path):
    if path.is_symlink() or path.stat().st_size > LIMITS["output"]:
        raise Fault("invalid_journal")
    saved = json.loads(path.read_bytes())
    if (
        not isinstance(saved, dict)
        or "digest" not in saved
        or saved.get("phase") not in ("prepared", "complete")
    ):
        raise Fault("invalid_journal")
    return saved


def receipt(ctx, key, *, forget=False):
    from .journal import locked, syncdir

    path = key_path(ctx, key)
    with locked(ctx):
        if not path.exists():
            raise Fault("unknown_key")
        saved = read_key(path)
        if "receipt" not in saved:
            raise Fault("outcome_unknown", "Inspect list changes before retrying.")
        if forget:
            path.unlink()
            syncdir(ctx.state)
            return result(code="forgotten", reversible=False)
        info = {k: v for k, v in saved["receipt"].items() if k != "items"}
        return result([info], "receipt", recorded=saved["time"])


def reserve(ctx, key, steps):
    """Make an in-doubt write non-repeatable, even if the worker dies before replying."""
    from .journal import locked, persist

    path = key_path(ctx, key)
    if not any(s.spec.effect == "write" and not s.args.get("preview") for s in steps):
        raise Fault("key_requires_write")
    if any(s.spec.effect not in ("read", "write") for s in steps):
        raise Fault("key_requires_local_change")
    payload = {
        "cwd": ctx.display(),
        "steps": [s.typed() for s in steps],
        "input": {"bytes": digest(ctx.input)} if isinstance(ctx.input, bytes) else ctx.input,
    }
    token = digest(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())
    with locked(ctx):
        if path.exists():
            saved = read_key(path)
            if saved["digest"] != token:
                raise Fault("key_conflict")
            if "receipt" not in saved:
                raise Fault("outcome_unknown", "Inspect list changes before retrying.")
            return None, {**saved["receipt"], "replayed": True}
        files = list(ctx.state.glob("key-*.json"))
        if len(files) >= LIMITS["receipt_keys"] or sum(f.stat().st_size for f in files) >= LIMITS["output"]:
            raise Fault("key_limit")
        persist(path, {"digest": token, "phase": "prepared", "time": time.time()})
    return (path, token), None


class Engine:
    def __init__(self, context=None, **kwargs):
        self.ctx = context or Context(**kwargs)
        self.seen = set()
        self.active = None
        self.control_lock = threading.Lock()
        self.controls = {}
        self.recovery = []
        self.inspect_journal()

    def inspect_journal(self):
        """Surface unfinished changes on the first receipt without applying user data."""
        try:
            self.recovery = []
            if self.ctx.state.is_dir() and next(self.ctx.state.glob("C*.active"), None):
                from .journal import pending

                self.recovery = pending(self.ctx)
        except (Fault, OSError, ValueError, KeyError, TypeError):
            self.recovery = ["inspection_required"]

    def hello(self):
        ctx = self.ctx
        return {
            "status": "ok",
            "code": "ready",
            "language": 2,
            "links": ctx.language.links,
            "catalogue": ctx.language.digest,
            "directives": len(ctx.language.specs),
            "capabilities": list(FIELDS),
            "limits": LIMITS,
            "providers": sorted({s.family for s in ctx.language.specs.values()}),
            "remote": "remote" in ctx.language.services,
            "cwd": ctx.display(),
            "pending_changes": self.recovery,
        }

    def run(self, text=None, **fields):
        frame = dict(id=ident("Q"), v=2, op="submit", **({"text": text} if text is not None else {}))
        frame.update(fields)
        return self.request(frame)

    def interrupt(self, frame):
        """The sole input reader may signal an active request while dispatch is busy.

        Acknowledgement stays on the dispatch thread, after the target's receipt.
        Only a whole, unambiguous control request can reach this path.
        """
        identity = frame.get("id")
        if not isinstance(identity, str) or not ID.fullmatch(identity) or frame.get("v") != 2:
            return False
        op = frame.get("op")
        if op == "cancel" and set(frame) == COMMON | {"target"}:
            target = frame.get("target")
        elif op in ("submit", "call") and set(frame) == COMMON | ({"text"} if op == "submit" else {"call"}):
            try:
                steps = (
                    self.ctx.language.parse(frame.get("text"))
                    if op == "submit"
                    else self.ctx.language.call(frame.get("call"))
                )
            except (Fault, ValueError, TypeError):
                return False
            if len(steps) != 1 or steps[0].name != "cancel request":
                return False
            target = steps[0].args["target"]
        else:
            return False
        with self.control_lock:
            if (
                not self.active
                or target != self.active
                or identity in self.seen
                or identity in self.controls
                or len(self.seen) + len(self.controls) >= LIMITS["requests"]
            ):
                return False
            self.controls[identity] = frame
            self.ctx.cancel.set()
            return True

    def shutdown(self):
        self.ctx.stop.set()
        for entry in list(self.ctx.runs.values()):
            entry["runner"].ctx.cancel.set()
            if entry.get("thread"):
                entry["thread"].join(timeout=2)

    def request(self, frame, on_start=None, on_log=None):
        ctx = self.ctx
        started = time.perf_counter()
        cpu_start = time.process_time()
        request_id = frame.get("id") if isinstance(frame, dict) else None
        try:
            if not isinstance(request_id, str) or not ID.fullmatch(request_id):
                raise Fault("invalid_id")
            if request_id in self.seen:
                raise Fault("duplicate_id")
            if len(self.seen) >= LIMITS["requests"]:
                raise Fault("session_limit")
            with self.control_lock:
                self.seen.add(request_id)
                ctx.cancel.clear()
                self.active = ctx.id = request_id
            if on_start:
                on_start()
            ctx.begin()
            ctx.refresh()
            trim(ctx)
            if frame.get("op") != "close":
                ctx.drive(ctx.cwd)
            response = self._handle(frame, on_log)
        except Exception as error:  # noqa: BLE001 - isolate the provider at the request boundary
            f = failure(error)
            response = dict(status=f.status, code=f.code, **f.data)
        finally:
            with self.control_lock:
                self.active = None
            ctx.input = None
        # Do not lose a denial while trying to format an unavailable working
        # tier. No physical fallback path belongs in a protocol receipt.
        if "cwd" not in response:
            try:
                response["cwd"] = ctx.display()
            except Fault:
                response["cwd"] = None
        response = dict({"items": [], "steps": [], "complete": True, "next": None}, **response)
        if self.recovery or response.get("code") == "recovery_required":
            if response.get("code") in ("recovered", "recovery_required"):
                self.inspect_journal()
            response["pending_changes"] = self.recovery
        response.update(
            id=request_id,
            v=2,
            elapsed_ms=elapsed(started),
            cpu_ms=round(1000 * (time.process_time() - cpu_start), 3),
        )
        try:
            import resource
            import sys

            peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            response["peak_rss_bytes"] = peak * 1024 if sys.platform.startswith("linux") else peak
        except (ImportError, AttributeError, OSError):
            # Some hosts expose a namespace named resource, without getrusage.
            pass
        if (
            request_id
            and isinstance(request_id, str)
            and response["code"] not in ("duplicate_id", "invalid_id")
        ):
            ctx.last = {k: v for k, v in response.items() if k != "items"}
            ctx.receipts[request_id] = ctx.last
            while len(ctx.receipts) > LIMITS["receipts"]:
                ctx.receipts.popitem(last=False)
        return response

    def _handle(self, frame, on_log=None):
        ctx = self.ctx
        op = frame.get("op")
        if (
            type(frame.get("v")) is not int
            or frame["v"] != 2
            or not isinstance(op, str)
            or op not in FIELDS
            or frame.keys() - COMMON - FIELDS[op]
            or len(encode(frame)) > LIMITS["frame"]
        ):
            raise Fault("invalid_request")
        if op not in ("submit", "call", "page") and FIELDS[op] - frame.keys():
            raise Fault("invalid_request")
        if ctx.host and (ctx.principal[1] is None or ctx.identity() != ctx.principal) and op != "close":
            raise Fault("session_expired", status="denied")
        if op == "hello":
            return self.hello()
        if op in ("chunk", "upload", "finish"):
            return upload(ctx, op, frame)
        if op == "complete":
            return {"status": "ok", "code": "completions", "items": ctx.language.complete(frame["text"])}
        if op == "close":
            self.shutdown()
            return {"status": "ok", "code": "closed"}
        if self.controls.pop(ctx.id, None) is frame:
            return {"status": "ok", "code": "interrupt_requested"}
        if op == "cancel":
            raise Fault("not_running")
        rows = frame.get("page_rows", LIMITS["page_rows"])
        if type(rows) is not int or not 1 <= rows <= LIMITS["page_rows"]:
            raise Fault("invalid_page_size")
        if op == "page":
            return resume(ctx, frame.get("cursor"), rows)
        if frame.get("route", "directive") != "directive" or frame.get("language", 2) != 2:
            raise Fault("invalid_route")
        if "cwd" in frame and frame["cwd"] != ctx.display():
            raise Fault("cwd_mismatch")
        if "timeout_ms" in frame:
            timeout = frame["timeout_ms"]
            if type(timeout) is not int or not 0 < timeout <= 600000:
                raise Fault("invalid_timeout")
            ctx.deadline = ctx.started + timeout / 1000
        if "upload" in frame:
            uploaded = ctx.uploads.get(frame["upload"]) if isinstance(frame["upload"], str) else None
            if "input" in frame or not uploaded or not uploaded["ready"]:
                raise Fault("upload_unavailable")
            ctx.input = bytes(uploaded["data"])
        elif "input" in frame:
            ctx.input = frame["input"]
            if not isinstance(ctx.input, str):
                raise Fault("invalid_input")
        start = time.perf_counter()
        steps = (
            ctx.language.parse(frame.get("text")) if op == "submit" else ctx.language.call(frame.get("call"))
        )
        parse_ms = elapsed(start)
        if len(steps) == 1 and steps[0].name == "read next page of":
            return resume(ctx, steps[0].args["target"], rows)
        start = time.perf_counter()
        validate(ctx, steps)
        bind_ms = elapsed(start)
        reservation = None
        if "key" in frame:
            reservation, previous = reserve(ctx, frame["key"], steps)
            if previous:
                return page(ctx, previous, rows)
        # Only a standalone follow can publish rows before the final result.
        # In a chain a later step may consume or replace those rows.
        if len(steps) == 1 and steps[0].name == "follow log":
            ctx.emit_log = on_log
        try:
            response = sequence(ctx, steps, validated=True)
        finally:
            ctx.emit_log = None
        response.update(parse_ms=parse_ms, bind_ms=bind_ms)
        if reservation:
            from .journal import locked, persist

            path, token = reservation
            try:
                with locked(ctx):
                    record = {"digest": token, "receipt": response, "phase": "complete", "time": time.time()}
                    budget = LIMITS["output"] - sum(
                        p.stat().st_size for p in ctx.state.glob("key-*.json") if p != path
                    )
                    if len(encode(record)) > budget:
                        # Preserve the true outcome and step receipts. A retry must
                        # not mistake an omitted result for a complete empty read.
                        saved = {**response, "items": [], "status": "partial", "code": "receipt_rows_omitted"}
                        record["receipt"] = saved
                        if len(encode(record)) > budget:
                            raise Fault("key_limit")
                        response["receipt_rows_omitted"] = True
                    persist(path, record)
            except (OSError, Fault):
                # The effect may already have committed. Keep the original
                # receipt and the durable prepared marker rather than rerunning.
                response["receipt_error"] = "outcome_unknown"
                if response["status"] == "ok":
                    response.update(status="partial", code="receipt_unavailable")
        return page(ctx, response, rows)


def events(response, *, seq=1):
    """Only emit whole JSON objects. Oversize rows carry contiguous byte offsets."""
    batch, size = [], 0
    base = {
        "v": 2,
        "id": response["id"],
        "terminal": False,
        "kind": "items",
        "schema": response.get("schema", "record.v1"),
        "untrusted": True,
    }
    maximum = LIMITS["event"] - 1024
    for i, row in enumerate(response["items"], response.get("offset", 0)):
        raw = encode(row)
        if batch and size + len(raw) + 1 > maximum:
            yield dict(base, seq=seq, items=batch)
            batch, size, seq = [], 0, seq + 1
        if len(raw) > maximum:
            for start in range(0, len(raw), 22000):
                block = raw[start : start + 22000]
                yield dict(
                    base,
                    kind="fragment",
                    row=i,
                    offset=start,
                    end=start + len(block) == len(raw),
                    base64=base64.b64encode(block).decode("ascii"),
                    seq=seq,
                )
                seq += 1
        else:
            batch.append(row)
            size += len(raw) + 1
    if batch:
        yield dict(base, seq=seq, items=batch)
        seq += 1
    final = {k: v for k, v in response.items() if k != "items"}
    if len(encode(final)) > maximum:
        steps = final.pop("steps")
        for step in steps:
            raw = encode(step)
            for start in range(0, len(raw), 22000):
                block = raw[start : start + 22000]
                yield dict(
                    base,
                    kind="step",
                    step=step["step"],
                    seq=seq,
                    offset=start,
                    end=start + len(block) == len(raw),
                    base64=base64.b64encode(block).decode("ascii"),
                )
                seq += 1
        final["step_frames"] = len(steps)
    yield dict(final, kind="result", terminal=True, seq=seq)
