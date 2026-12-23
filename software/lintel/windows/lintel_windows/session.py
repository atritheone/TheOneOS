"""Brick's v2 wire format over native stdin/stdout, including live cancellation."""

import json
import math
import os
import queue
import sys
import threading
import time

import windows_brick as brick
from windows_brick import ID, LIMITS


def unique(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate_field")
    return fields


def finite(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("non-finite number")
    return value


def decode(data):
    value = json.loads(
        data.decode("utf-8"), object_pairs_hook=unique, parse_constant=finite, parse_float=finite
    )
    if b"\\u" in data:
        # UTF-8 decoding already rejects raw surrogate bytes. Check escapes too.
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if isinstance(value, dict):
        value.setdefault("v", 2)
    return value


class Session:
    def __init__(self, engine):
        self.engine = engine
        self.output = sys.stdout
        self.binary = getattr(self.output, "buffer", None)
        self.measure = engine.ctx.measure_io
        self.admission = {}
        self.lines = queue.Queue(maxsize=16)
        self.stop = threading.Event()

    def emit(self, kind, identity, status, **fields):
        frame = dict(v=2, seq=0, kind=kind, id=identity, status=status, terminal=True, **fields)
        print(json.dumps(frame, separators=(",", ":")), file=self.output, flush=True)

    def reader(self):
        queued = set()
        # Use an unbuffered fd duplicate so a pending Windows pipe read never
        # locks the interpreter's buffered stdin during a client-initiated close.
        try:
            with os.fdopen(os.dup(0), "rb", buffering=0) as source:
                data = bytearray()
                while not self.stop.is_set():
                    block = source.read(16384)
                    if block:
                        data.extend(block)
                    while data and (b"\n" in data or not block):
                        end = data.find(b"\n") + 1 or len(data)
                        line = data[:end]
                        del data[:end]
                        if len(line) > LIMITS["frame"]:
                            self.lines.put(ValueError("input_too_large"))
                            return
                        try:
                            if self.measure:
                                started = time.perf_counter_ns()
                            frame = decode(line)
                            if isinstance(frame, dict):
                                key = frame.get("id")
                                if (
                                    isinstance(key, str)
                                    and ID.fullmatch(key)
                                    and key not in queued
                                    and len(queued) < LIMITS["requests"]
                                ):
                                    queued.add(key)
                                    if self.engine.active and type(frame["v"]) is int and frame["v"] == 2:
                                        self.engine.interrupt(frame)
                            if self.measure:
                                self.admission[id(frame)] = started, time.perf_counter_ns()
                            self.lines.put(frame)
                        except (UnicodeError, ValueError, RecursionError):
                            self.lines.put(ValueError("invalid_json"))
                    if len(data) >= LIMITS["frame"]:
                        self.lines.put(ValueError("input_too_large"))
                        return
                    if not block:
                        break
        finally:
            self.lines.put(EOFError())

    def run(self):
        hello = self.engine.hello()
        self.emit(
            "ready",
            None,
            "ok",
            languages=[2],
            capabilities=hello["capabilities"],
            catalogue=hello["catalogue"],
            cwd=hello["cwd"],
            directives=hello["directives"],
        )
        threading.Thread(target=self.reader, daemon=True).start()
        try:
            while True:
                frame = self.lines.get()
                if isinstance(frame, EOFError):
                    break
                if self.measure:
                    timing = self.admission.pop(id(frame), None)
                    if timing:
                        start, ready = timing
                        self.engine.ctx.queue_metrics = dict(
                            decode_ms=(ready - start) / 1e6, queue_ms=(time.perf_counter_ns() - ready) / 1e6
                        )
                key = frame.get("id") if isinstance(frame, dict) else None
                if not isinstance(key, str) or not ID.fullmatch(key):
                    code = str(frame) if isinstance(frame, ValueError) else "invalid_id"
                    self.emit("result", None, "failed", code=code, complete=True, steps=[])
                elif type(frame["v"]) is not int or frame["v"] != 2:
                    self.emit("result", key, "failed", code="version_mismatch", complete=True, steps=[])
                elif not brick.dispatch_frame(self, self.engine, frame):
                    break
        finally:
            self.stop.set()
        return 0
