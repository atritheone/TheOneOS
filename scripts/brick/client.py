"""Small standard-library client for a pair of authorised Brick JSONL pipes.

Use binary, buffered streams. The caller owns the process, streams and I/O
timeouts. The client never starts a process, grants access, parses a console
message or retries an operation. Exactly one thread calls request at a time.
A different thread can send cancel once the started event has arrived.
"""

import base64
import hashlib
import json
import threading
import uuid

MAX_LINE = 32768
MAX_INPUT = 16384
MAX_RESPONSE = 64 * 1024 * 1024


class ProtocolError(Exception):
    """The connection cannot be trusted. Check for a receipt before retrying any effect."""


class BrickError(Exception):
    """An operation returned a non-success receipt. All step details are preserved."""

    def __init__(self, reply):
        self.reply = reply
        super().__init__(reply["status"] + " / " + reply["code"])


def checked(reply):
    if reply["status"] != "ok":
        raise BrickError(reply)
    return reply


def require(test, reason):
    if not test:
        raise ProtocolError(reason)


def load(data):
    def unique(pairs):
        value = dict(pairs)
        require(len(value) == len(pairs), "Duplicate field")
        return value

    try:
        item = json.loads(data.decode("utf8"), object_pairs_hook=unique)
        json.dumps(item, ensure_ascii=False, allow_nan=False).encode("utf8")
        return item
    except (ValueError, UnicodeError, RecursionError) as error:
        raise ProtocolError("Malformed JSON") from error


def assemble(identity, receive, on_start=None):
    """Decode one result, including large individual rows and step receipts."""
    seq, total, part, base = 0, 0, None, None
    items, steps = [], []
    fragments = bytearray()
    while True:
        event = receive()
        require(isinstance(event, dict) and event.get("id") == identity, "Mismatched response")
        require(event.get("v") == 2 and event.get("seq") == seq, "Missing or out-of-order frame")
        kind = event.get("kind")
        require(event.get("terminal") is (kind == "result"), "Unexpected terminal flag")
        if kind == "result":
            require(part is None, "Incomplete fragment")
            require(
                isinstance(event.get("status"), str) and isinstance(event.get("code"), str), "Missing receipt"
            )
            require(isinstance(event.get("complete"), bool), "Missing completeness flag")
            require(event.get("rows", len(items)) == len(items), "Wrong item count")
            require(base is None or event.get("offset", 0) == base, "Wrong fragment page")
            require(event.get("step_frames", 0) == len(steps), "Wrong step count")
            require("items" not in event, "Ambiguous result")
            if steps:
                require("steps" not in event, "Ambiguous step list")
                event["steps"] = steps
            require(isinstance(event.get("steps"), list), "Missing step list")
            return {**event, "items": items}
        total += len(json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode("utf8"))
        require(total <= MAX_RESPONSE, "Reply too large")
        if kind == "started":
            require(seq == 0, "Repeated start")
            if on_start:
                on_start()
        elif not seq:
            raise ProtocolError("Missing started event")
        elif kind == "items":
            require(part is None and not steps and isinstance(event.get("items"), list), "Unexpected items")
            items.extend(event["items"])
        elif kind in ("fragment", "step"):
            index = event.get("step" if kind == "step" else "row")
            require(type(index) is int and index >= 0, "Missing fragment index")
            require(kind == "step" or not steps, "Unexpected row after steps")
            current = (kind, index)
            if kind == "fragment":
                if base is None:
                    base = index - len(items)
                require(base >= 0 and index == base + len(items), "Wrong fragment row")
            require(
                part in (None, current) and event.get("offset") == len(fragments), "Noncontiguous fragment"
            )
            part = current
            try:
                fragments.extend(base64.b64decode(event.get("base64"), validate=True))
            except (TypeError, ValueError) as error:
                raise ProtocolError("Invalid fragment") from error
            require(type(event.get("end")) is bool, "Missing fragment boundary")
            if event["end"]:
                item = load(fragments)
                if kind == "step":
                    require(
                        isinstance(item, dict) and item.get("step") == index == len(steps) + 1, "Invalid step"
                    )
                    steps.append(item)
                else:
                    items.append(item)
                fragments.clear()
                part = None
        else:
            raise ProtocolError("Unknown event")
        seq += 1


class BrickClient:
    def __init__(self, reader, writer):
        self.reader = reader
        self.writer = writer
        self.lock = threading.Lock()
        self.request_lock = threading.Lock()
        self.started = threading.Event()
        self.closed = False
        self.active = self.cancelling = self.last_cancel = None
        ready = self._receive()
        require(
            isinstance(ready, dict)
            and ready.get("kind") == "ready"
            and ready.get("status") == "ok"
            and 2 in ready.get("languages", []),
            "Brick 2 unavailable",
        )
        self.hello = checked(self.request("hello"))
        require(self.hello["code"] == "ready" and self.hello.get("language") == 2, "Unexpected handshake")
        self.limits = self.hello["limits"]

    def _receive(self):
        data = self.reader.readline(MAX_LINE + 2)
        require(
            data.endswith(b"\n") and len(data.rstrip(b"\r\n")) <= MAX_LINE, "Missing or oversized response"
        )
        return load(data)

    def _send(self, op, fields):
        if {"id", "op", "v"} & fields.keys():
            raise ValueError("Reserved transport field")
        uid = uuid.uuid4().hex
        frame = {"id": uid, "op": op, "v": 2, **fields}
        raw = (
            json.dumps(frame, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf8")
            + b"\n"
        )
        if len(raw) > MAX_INPUT:
            raise ValueError("Frame too large. Upload data separately.")
        require(self.writer.write(raw) == len(raw), "Short write")
        self.writer.flush()
        return uid

    def request(self, op, **fields):
        """Send one request. Inspect reply['status'] or pass the reply to checked()."""
        if not self.request_lock.acquire(blocking=False):
            raise RuntimeError("Request in progress. Only cancel may overlap.")
        try:
            with self.lock:
                if self.closed:
                    raise RuntimeError("Closed connection")
                self.active = self._send(op, fields)
            marker = self.started.set if op in ("submit", "call") else None
            reply = assemble(self.active, self._receive, marker)
            with self.lock:
                self.active = None
                self.started.clear()
                cancel, self.cancelling = self.cancelling, None
            if cancel:
                self.last_cancel = assemble(cancel, self._receive)
            if op == "close":
                self.closed = True
            return reply
        except (ProtocolError, OSError):
            self.closed = True
            raise
        finally:
            self.active = None
            self.started.clear()
            self.request_lock.release()

    def cancel(self):
        """Signal a started request. The reader consumes and exposes last_cancel after its result."""
        with self.lock:
            if self.closed or not self.started.is_set() or not self.active or self.cancelling:
                return False
            self.last_cancel = None
            self.cancelling = self._send("cancel", {"target": self.active})
            return True

    def submit(self, text, **fields):
        return self.request("submit", text=text, **fields)

    def call(self, call, **fields):
        return self.request("call", call=call, **fields)

    def pages(self, first):
        """Yield checked page receipts. A stale result raises BrickError. Never rerun the original."""
        reply = checked(first)
        position = reply.get("offset", 0)
        total = reply.get("total_rows")
        while True:
            require(
                reply.get("offset", position) == position and reply.get("total_rows") == total,
                "Inconsistent continuation",
            )
            position += len(reply["items"])
            if reply["complete"]:
                require(not reply.get("next") and total in (None, position), "Missing final rows")
                yield reply
                break
            require(reply.get("next") and reply["items"], "Missing continuation")
            yield reply
            reply = checked(self.request("page", cursor=reply["next"]))

    def groups(self, first):
        """Check every page before returning the independent results of an 'also' request."""
        checked(first)
        if first.get("schema") != "collection.v1" or first.get("offset") != 0:
            raise ValueError("Expected the first page of a collection")
        groups = first.get("groups")
        require(isinstance(groups, list) and 2 <= len(groups) <= self.limits["steps"], "Invalid groups")
        position = 0
        step = 1
        results = []
        for info in groups:
            require(
                isinstance(info, dict)
                and info.get("status") == "ok"
                and isinstance(info.get("schema"), str)
                and isinstance(info.get("code"), str)
                and info.get("offset") == position
                and type(info.get("rows")) is int
                and info["rows"] >= 0
                and info.get("first_step") == step
                and type(info.get("last_step")) is int
                and step <= info["last_step"] <= len(first["steps"]),
                "Invalid group boundary",
            )
            results.append({**info, "items": []})
            position += info["rows"]
            step = info["last_step"] + 1
        require(
            step == len(first["steps"]) + 1
            and position == first.get("total_rows")
            and position <= self.limits["rows"],
            "Incomplete groups",
        )
        group = 0
        size = 0
        for page in self.pages(first):
            require(page.get("groups") == groups and page.get("schema") == "collection.v1", "Changed groups")
            size += len(json.dumps(page["items"], ensure_ascii=False, separators=(",", ":")).encode("utf8"))
            require(size <= MAX_RESPONSE, "Collection too large")
            for row in page["items"]:
                while group < len(results) and len(results[group]["items"]) == results[group]["rows"]:
                    group += 1
                require(group < len(results), "Extra group data")
                results[group]["items"].append(row)
        return results

    def upload(self, data):
        if not isinstance(data, bytes) or len(data) > self.limits["input"]:
            raise ValueError("Expected a bounded bytes object")
        result = checked(self.request("upload", size=len(data), sha256=hashlib.sha256(data).hexdigest()))
        reference = result["upload"]
        for index, start in enumerate(range(0, len(data), 9000)):
            block = base64.b64encode(data[start : start + 9000]).decode("ascii")
            checked(self.request("chunk", upload=reference, index=index, base64=block))
        checked(self.request("finish", upload=reference))
        return reference

    def close(self):
        if not self.closed:
            checked(self.request("close"))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
