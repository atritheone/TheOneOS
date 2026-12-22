"""Brick's v2 wire format over plain WSL stdin/stdout, including live cancellation."""

import json
import os
import queue
import sys
import threading

from brickcore import entry
from brickcore.context import LIMITS
from brickcore.protocol import ID


def unique(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate_field")
    return fields


def decode(data):
    value = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
    json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if isinstance(value, dict):
        value.setdefault("v", 2)
    return value


class Session:
    def __init__(self, engine):
        self.engine = engine
        self.output = sys.stdout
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
                key = frame.get("id") if isinstance(frame, dict) else None
                if not isinstance(key, str) or not ID.fullmatch(key):
                    code = str(frame) if isinstance(frame, ValueError) else "invalid_id"
                    self.emit("result", None, "failed", code=code, complete=True, steps=[])
                elif type(frame["v"]) is not int or frame["v"] != 2:
                    self.emit("result", key, "failed", code="version_mismatch", complete=True, steps=[])
                elif not entry.dispatch(self, self.engine, frame):
                    break
        finally:
            self.stop.set()
        return 0
