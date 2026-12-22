"""Bounded Python jobs for the Lintel user. No Windows process is ever targeted."""

import base64
import contextlib
import json
import os
import re
import selectors
import signal
import subprocess
import sys
import time
from pathlib import Path

BUILD = Path("/the one/build")
sys.path.insert(0, str(BUILD))
from brickcore.broker import (
    ENVIRONMENT,
    MAX_INPUT,
    MAX_JOBS,
    MAX_LIVE,
    MAX_LOG,
    RETENTION,
)
from brickcore.context import Fault, ident
from brickcore.journal import persist

PROC = Path("/the one/drivers/processes")
KEY = re.compile(r"J[0-9a-f]{16}")
PYTHON = "/the one/software/python/bin/python"


def invocation(arguments):
    # Put the program's tier (never the caller's arbitrary current directory)
    # on sys.path *after* initialising the trusted interpreter and libraries.
    return [PYTHON, "-I", "-B", "-u", str(BUILD / "lintel/program.py"), *arguments]


def worker_identity(pid):
    # WSL can reuse the worker's PID after a restart. The process name can
    # contain spaces and parentheses. Field 22 follows the final ')'.
    try:
        fields = (PROC / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()
        boot = (PROC / "sys/kernel/random/boot_id").read_text().strip()
        return boot + "/" + fields[19]
    except (OSError, IndexError, UnicodeError):
        return None


def read(folder):
    try:
        record = json.loads((folder / "status").read_bytes())
    except (ValueError, FileNotFoundError):
        return None
    if record["state"] == "running" and (
        not record.get("worker_identity") or worker_identity(record["worker"]) != record["worker_identity"]
    ):
        record["state"] = "lost"
    return record


def worker(folder):
    """This process owns the pipe ends, timeout and process group until exit."""
    spec = json.load(sys.stdin)
    payload = base64.b64decode(spec["input"], validate=True)
    env = {**os.environ, **spec["environment"]}
    with (
        (folder / "stdout").open("xb", buffering=0) as out,
        (folder / "stderr").open("xb", buffering=0) as err,
    ):
        child = subprocess.Popen(
            invocation(spec["arguments"]),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=spec["cwd"],
            env=env,
            start_new_session=True,
            bufsize=0,
        )
        status = {
            "id": folder.name,
            "worker": os.getpid(),
            "worker_identity": worker_identity(os.getpid()),
            "pid": child.pid,
            "name": Path(spec["arguments"][0]).name,
            "started": time.time(),
            "state": "running",
            "exit": None,
            "dropped": {"stdout": 0, "stderr": 0},
            "stdout_bytes": 0,
            "stderr_bytes": 0,
            "owner": spec["owner"],
        }
        outputs = {"stdout": out, "stderr": err}
        end = time.monotonic() + spec["duration"]
        reason = None
        try:
            persist(folder / "status", status)
            with selectors.DefaultSelector() as poll:
                for key in ("stdout", "stderr", "stdin"):
                    stream = getattr(child, key)
                    os.set_blocking(stream.fileno(), False)
                    poll.register(
                        stream, selectors.EVENT_WRITE if key == "stdin" else selectors.EVENT_READ, key
                    )
                last = time.monotonic()
                while poll.get_map() or child.poll() is None:
                    now = time.monotonic()
                    if not reason and (now >= end or (folder / "cancel").exists()):
                        reason = "timed_out" if now >= end else "cancelled"
                        break
                    if not poll.get_map():
                        time.sleep(0.02)
                    for key, _ in poll.select(0.03):
                        pipe, name = key.fileobj, key.data
                        if name == "stdin":
                            try:
                                if payload:
                                    payload = payload[pipe.write(payload[:4096]) or 0 :]
                                if payload:
                                    continue
                            except BrokenPipeError:
                                pass
                        else:
                            block = pipe.read(65536)
                            if block is None:
                                continue
                            if block:
                                free = MAX_LOG - status[name + "_bytes"]
                                written = outputs[name].write(block[:free])
                                status[name + "_bytes"] += written
                                status["dropped"][name] += len(block) - written
                                continue
                        poll.unregister(pipe)
                        pipe.close()
                    if time.monotonic() - last > 0.25:
                        persist(folder / "status", status)
                        last = time.monotonic()
        finally:
            if child.poll() is None or reason:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(child.pid, signal.SIGKILL)
            status.update(state=reason or "exited", exit=child.wait(), finished=time.time())
            persist(folder / "status", status)


def public(record):
    return {k: v for k, v in record.items() if k not in ("worker", "worker_identity", "owner")}


class Operations:
    def __init__(self, data, *, shared):
        self.folder = data / "jobs"
        self.folder.mkdir(exist_ok=True, mode=0o700)
        self.owner = "command" if shared else ident("S")
        self.workers = {}

    def records(self, all_sessions=False):
        found = []
        for path in self.folder.iterdir():
            if not KEY.fullmatch(path.name) or path.is_symlink():
                continue
            record = read(path)
            if record and (all_sessions or record["owner"] == self.owner):
                found.append(record)
        return sorted(found, key=lambda job: job["started"])

    def start(self, frame):
        import fcntl

        data = base64.b64decode(frame["input"], validate=True)
        if len(data) > MAX_INPUT or not frame["environment"].keys() <= set(ENVIRONMENT):
            raise Fault("invalid_arguments")
        with (self.folder / "lock").open("ab") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            jobs = self.records(all_sessions=True)
            if sum(j["state"] == "running" for j in jobs) >= MAX_LIVE:
                raise Fault("operation_limit")
            count = len(jobs)
            for job in jobs:
                if job["state"] == "running" or (
                    count < MAX_JOBS and time.time() - job["started"] < RETENTION
                ):
                    continue
                old = self.folder / job["id"]
                if KEY.fullmatch(old.name) and not old.is_symlink():
                    for name in ("status", "cancel", "stdout", "stderr"):
                        (old / name).unlink(missing_ok=True)
                    with contextlib.suppress(OSError):
                        old.rmdir()
                    count -= 1
            folder = self.folder / ident("J")
            folder.mkdir(mode=0o700)
            process = subprocess.Popen(
                [PYTHON, "-I", "-B", "-S", __file__, str(folder)],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            self.workers[folder.name] = process
            with process.stdin:
                process.stdin.write(json.dumps({**frame, "owner": self.owner}).encode())
            deadline = time.monotonic() + 4
            while not (record := read(folder)):
                if process.poll() is not None:
                    raise Fault("launch_failed")
                if time.monotonic() > deadline:
                    (folder / "cancel").touch()
                    raise Fault("outcome_unknown")
                time.sleep(0.005)
        return public(record)

    def request(self, frame, **_):
        self.workers = {key: p for key, p in self.workers.items() if p.poll() is None}
        method = frame["method"]
        if method == "start":
            return {"status": "ok", "job": self.start(frame)}
        if method == "list":
            return {"status": "ok", "jobs": list(map(public, self.records()))}
        key = frame["job"]
        if not KEY.fullmatch(key):
            raise Fault("job_unavailable")
        folder = self.folder / key
        deadline = time.monotonic() + frame.get("wait_ms", 0) / 1000
        while True:
            row = read(folder)
            if not row or row["owner"] != self.owner:
                raise Fault("job_unavailable")
            if row["state"] != "running" or time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        if method == "stop" and row["state"] == "running":
            (folder / "cancel").touch(exist_ok=True)
        if method == "get" and row["state"] == "running":
            # Worker status is checkpointed periodically. The byte offsets
            # for a live tail must reflect writes since the last checkpoint.
            for stream in ("stdout", "stderr"):
                row[stream + "_bytes"] = (folder / stream).stat().st_size
        answer = {"status": "ok", "job": public(row)}
        if method == "log":
            stream = frame["stream"]
            if stream not in ("stdout", "stderr"):
                raise Fault("invalid_stream")
            with (folder / stream).open("rb") as handle:
                handle.seek(frame["offset"])
                answer["data"] = base64.b64encode(handle.read(32768)).decode()
        return answer

    def close(self):
        if self.owner != "command":
            for job in self.records():
                if job["state"] == "running":
                    (self.folder / job["id"] / "cancel").touch()
        for proc in self.workers.values():
            if self.owner != "command":
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=0.4)
            else:
                proc.poll()


if __name__ == "__main__":
    worker(Path(sys.argv[1]))
