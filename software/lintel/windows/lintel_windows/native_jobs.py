"""Connection-owned Windows jobs and bounded, seekable stdout/stderr snapshots."""

import base64
import codecs
import csv
import ctypes as c
import json
import msvcrt
import os
import subprocess
import tempfile
import threading
import time
import uuid
from collections import deque
from contextlib import ExitStack

import windows_brick as brick
from .console import H, Process, Startup, checked, k
from .executables import command

STREAMS = ("stdout", "stderr")
MIB = 1024 * 1024


class Budget:
    def __init__(self):
        self.lock = threading.Lock()
        self.used = 0


class Job:
    def __init__(self, exe, args, cwd, timeout, env, budget):
        self.id = "WIN" + uuid.uuid4().hex[:16]
        self.budget = budget
        self.lock = threading.RLock()
        self.done = threading.Event()
        self.finished = self.reason = self.exit = None
        self.started = time.monotonic()
        self.truncated = False
        self.encoding = {}
        self.offset = dict.fromkeys(STREAMS, 0)
        self.length = dict(self.offset)
        self.buffers = {s: tempfile.SpooledTemporaryFile(max_size=65536) for s in STREAMS}
        self.readers = {}
        try:
            with ExitStack() as clean:
                k.CreateJobObjectW.restype = H
                self.job = H(k.CreateJobObjectW(None, None))
                checked(self.job)
                clean.callback(k.CloseHandle, self.job)
                limits = (c.c_uint * 36)()
                limits[4] = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                checked(k.SetInformationJobObject(self.job, 9, limits, c.sizeof(limits)))
                self.spawn(clean, exe, args, cwd, env)
                self.resources = clean.pop_all()
            threading.Thread(target=self.watch, args=(timeout,), daemon=True).start()
        except BaseException:
            if hasattr(self, "resources"):
                self.resources.close()
            for stream in self.readers.values():
                stream.close()
            self.close()
            raise

    def spawn(self, clean, exe, args, cwd, env):
        with ExitStack() as temp:
            handles = [msvcrt.get_osfhandle(temp.enter_context(open(os.devnull, "rb")).fileno())]
            for key in STREAMS:
                read, write = os.pipe()
                temp.callback(os.close, write)
                self.readers[key] = os.fdopen(read, "rb", buffering=0)
                handles.append(msvcrt.get_osfhandle(write))
            for h in handles:
                os.set_handle_inheritable(h, True)
            size = c.c_size_t()
            k.InitializeProcThreadAttributeList(None, 1, 0, c.byref(size))
            attrs = c.create_string_buffer(size.value)
            checked(k.InitializeProcThreadAttributeList(attrs, 1, 0, c.byref(size)))
            temp.callback(k.DeleteProcThreadAttributeList, attrs)
            allowed = (H * 3)(*handles)
            checked(k.UpdateProcThreadAttribute(attrs, 0, 0x20002, allowed, c.sizeof(allowed), None, None))
            si = Startup()
            si.cb = c.sizeof(si)
            si.display[7] = subprocess.STARTF_USESTDHANDLES
            si.stdin, si.stdout, si.stderr = handles
            si.attributes = c.addressof(attrs)
            proc = Process()
            line = c.create_unicode_buffer(command(exe, args))
            block = c.create_unicode_buffer("".join(f"{a}={b}\0" for a, b in sorted(env.items())) + "\0")
            # A hidden console also keeps launcher shims' child programs off the desktop.
            flags = 0x80000 | 0x400 | 0x4 | subprocess.CREATE_NO_WINDOW  # extended, Unicode, suspended
            checked(k.CreateProcessW(str(exe), line, None, None, True, flags,
                                     block, str(cwd), c.byref(si), c.byref(proc)))
            self.process = H(proc.process)
            clean.callback(k.CloseHandle, self.process)
            thread = H(proc.thread)
            temp.callback(k.CloseHandle, thread)
            try:
                checked(k.AssignProcessToJobObject(self.job, self.process))
                checked(k.ResumeThread(thread) != -1)
            except BaseException:
                k.TerminateProcess(self.process, 1)
                raise

    def drain(self, key):
        try:
            with self.readers[key] as pipe:
                while block := pipe.read(65536):
                    with self.lock, self.budget.lock:
                        available = min(32*MIB - sum(self.length.values()), 64*MIB - self.budget.used)
                        if self.truncated:
                            continue
                        if available < len(block):
                            self.truncated = True
                        if available:
                            buf = self.buffers[key]
                            buf.seek(self.length[key])
                            n = buf.write(block[:available])
                            self.length[key] += n
                            self.budget.used += n
        except OSError:
            self.stop("capture_failed")
            with self.lock:
                self.truncated = True

    def stop(self, reason="stopped"):
        with self.lock:
            if self.job and not self.reason and k.WaitForSingleObject(self.process, 0) == 258:
                self.reason = reason
                k.TerminateJobObject(self.job, 1)

    def watch(self, timeout):
        drains = []
        try:
            for key in STREAMS:
                thread = threading.Thread(target=self.drain, args=(key,), daemon=True)
                thread.start()
                drains.append(thread)
            if k.WaitForSingleObject(self.process, int(timeout * 1000)) == 258:
                self.stop("timed_out")
                k.WaitForSingleObject(self.process, 3000)
            code = c.c_ulong()
            checked(k.GetExitCodeProcess(self.process, c.byref(code)))
            self.exit = code.value
        except (OSError, RuntimeError):
            self.reason = "capture_failed"
        finally:
            with self.lock:
                self.job = None
                self.resources.close()
            for thread in drains:
                thread.join()
            self.finished = time.monotonic()
            self.done.set()

    def close(self):
        with self.lock, self.budget.lock:
            self.budget.used -= sum(self.length.values())
            for buf in self.buffers.values():
                buf.close()

    def report(self, wait=False, *, details=False):
        if wait:
            self.done.wait()
        with self.lock:
            done = self.done.is_set()
            state = (self.reason or ("failed" if self.exit else "exited")) if done else "running"
            row = dict(id=self.id, state=state, exit=self.exit if done else None, truncated=self.truncated,
                       sizes=dict(self.length), elapsed_ms=brick.elapsed(self.started) if not done
                       else round((self.finished-self.started)*1000, 2))
        code = "nonzero_exit" if state == "failed" else state
        status = {"timed_out": "timed_out", "failed": "failed", "cancelled": "cancelled",
                  "capture_failed": "failed"}.get(state, "partial" if row["truncated"] else "ok")
        if status == "partial":
            code = "output_limit"
        return dict(items=[row], code=code, status=status, schema="operation" if details or not done else "native",
                    data=dict(operation=self.id, state=state, exit=row["exit"], truncated=row["truncated"]))

    def read(self, key, start, size):
        with self.lock:
            stream = self.buffers[key]
            stream.seek(start)
            return stream.read(size)

    def codec(self, key, end):
        if key in self.encoding:
            return self.encoding[key]
        raw = self.read(key, 0, min(65536, end))
        if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            name = "utf-16-le" if raw.startswith(codecs.BOM_UTF16_LE) else "utf-16-be"
        elif b"\0" in raw:
            name = None
        else:
            try:
                codecs.getincrementaldecoder("utf8")().decode(raw, final=len(raw) == end and self.done.is_set())
                name = "utf-8"
            except UnicodeError:
                name = "oem"
        if self.done.is_set() and end == self.length[key]:
            self.encoding[key] = name
        return name

    def chunk(self, key, start, end, size=4096):
        raw = self.read(key, start, min(size, end-start))
        name = self.codec(key, end)
        if name:
            try:
                decoder = codecs.getincrementaldecoder(name)()
                text = decoder.decode(raw, final=start+len(raw) == end)
                used = len(raw) - len(decoder.getstate()[0])
                if used and "\0" not in text and text.encode(name) == raw[:used]:
                    return text, used, name
            except UnicodeError:
                pass
        return base64.b64encode(raw).decode("ascii"), len(raw), None

    def records(self, ctx, key, start, end, fmt):
        if fmt == "bytes":
            for pos in range(start, end, 4096):
                yield dict(stream=key, offset=pos,
                           base64=base64.b64encode(self.read(key, pos, min(end-pos, 4096))).decode("ascii"))
            return
        def lines():
            pending = ""
            pos = start
            while pos < end:
                ctx.tick()
                text, used, encoding = self.chunk(key, pos, end, 16384)
                if not encoding:
                    raise brick.Fault("binary_output", "Use read log with as bytes.")
                if not pos:
                    text = text.removeprefix("\ufeff")
                pos += used
                parts = (pending + text).split("\n")
                pending = parts.pop()
                for line in parts:
                    yield line + "\n"
                if len(pending) > MIB:
                    raise brick.Fault("line_too_long", "Use wait for to page raw output.")
            if pending:
                yield pending
        if fmt == "lines":
            for line in lines():
                yield dict(stream=key, text=line.rstrip("\r\n"))
            return
        try:
            if fmt == "csv":
                records = csv.DictReader(lines(), strict=True)
                fields = records.fieldnames or []
                if len(set(fields)) != len(fields):
                    raise brick.Fault("duplicate_field")
            elif fmt == "jsonl":
                records = (json.loads(line) for line in lines())
            else:
                obj = json.loads("".join(lines()))
                records = obj if isinstance(obj, list) else [obj]
            for row in records:
                if fmt == "csv" and None in row:
                    raise brick.Fault("invalid_format")
                yield row if isinstance(row, dict) else {"value": row}
        except (ValueError, csv.Error, RecursionError) as exc:
            raise brick.Fault("invalid_format") from exc

    def logs(self, ctx, args, follow=False):
        fmt = args.get("format", "lines").lower()
        if fmt == "text":
            fmt = "lines"
        if fmt not in ("lines", "bytes", "csv", "json", "jsonl"):
            raise brick.Fault("invalid_format")
        keys = STREAMS if fmt in ("lines", "bytes") else ("stdout",)
        with self.lock:
            ends = dict(self.length)
            truncated = self.truncated
        if fmt == "bytes" and not args.get("last") and not getattr(ctx, "log_pipeline", False):
            return brick.Result(items=[dict(id=self.id, sizes=ends)], schema="native_bytes",
                                status="partial" if truncated else "ok", code="output_limit" if truncated else "log",
                                data=dict(operation=self.id, truncated=truncated))

        def rows():
            for key in keys:
                start = self.offset[key] if follow else 0
                yield from self.records(ctx, key, start, ends[key], fmt)
                if follow:
                    self.offset[key] = ends[key]
        items = deque(rows(), maxlen=args["last"]) if "last" in args else rows()
        return brick.Result(items=items, schema="log", status="partial" if truncated else "ok",
                            code="output_limit" if truncated else "log",
                            data=dict(operation=self.id, truncated=truncated, stderr_bytes=ends["stderr"]))

    def page(self, ctx, data, cursor):
        """Read only this page. Cursors reference immutable completed captures."""
        row = dict(data["items"][0])
        offsets = dict(cursor["position"]) if cursor else dict.fromkeys(STREAMS, 0)
        start = sum(offsets.values())
        remaining = 8192
        binary = data["schema"] == "native_bytes.v1"
        chunks = []
        for key in STREAMS:
            end = row["sizes"][key]
            row[key] = ""
            if offsets[key] == end or remaining < 4:
                continue
            if binary:
                raw = self.read(key, offsets[key], min(end-offsets[key], remaining))
                chunks.append(dict(stream=key, offset=offsets[key], base64=base64.b64encode(raw).decode("ascii")))
                offsets[key] += len(raw)
                remaining -= len(raw)
                continue
            text, used, encoding = self.chunk(key, offsets[key], end, remaining)
            if encoding:
                row[key] = text
                if encoding != "utf-8":
                    row[key+"_encoding"] = encoding
            else:
                row[key+"_base64"] = text
            offsets[key] += used
            remaining -= used
        total = sum(row["sizes"].values())
        next_id = None
        if sum(offsets.values()) < total:
            if not cursor:
                cursor = dict(data=data, cwd=ctx.cwd, versions={}, origin=ctx.id, bytes=0,
                              expires=time.monotonic() + brick.LIMITS["retention"])
            cursor["position"] = offsets
            while len(ctx.cursors) >= brick.LIMITS["cursors"]:
                ctx.cursors.popitem(last=False)
            next_id = brick.ident("R")
            ctx.cursors[next_id] = cursor
        items = chunks if binary else [row]
        return dict(data, items=items, offset_bytes=start, total_bytes=total, rows=len(items),
                    page_bytes=8192-remaining, complete=not next_id, next=next_id,
                    reason="page_limit" if next_id else None)
