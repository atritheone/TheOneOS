"""Operations Server side of Brick's private, catalogue-only Runner channel.

No request supplies a profile, executable, identity, PID, signal or log path.
The owner is a live kernel peer and a particular authenticated login epoch.
"""

import base64
import os
import select
import signal
import stat
import subprocess
import threading
import time

ENVIRONMENT = ("BRICK_STUDY", "BRICK_PROJECT", "BRICK_TEST", "BRICK_DATA", "BRICK_MODE")
MAX_INPUT = 32768
MAX_LOG = 256 * 1024
MAX_JOBS = 64
MAX_LIVE = 8
RETENTION = 300
INTERNAL = {"action", "op", "_peer_checked", "_peer", "_peer_pid", "_peer_uid", "_peer_gid", "method"}
FIELDS = {
    "start": {"arguments", "input", "cwd", "environment", "duration"},
    "get": {"job", "wait_ms"},
    "log": {"job", "stream", "offset"},
    "stop": {"job"},
    "list": set(),
}


def scope(server):
    username = server.vmtestsessionidentity()
    st = os.stat(server.SESSIONIDENTITYFILE, follow_symlinks=False)
    return (username, st.st_dev, st.st_ino, st.st_ctime_ns)


class Supervisor:
    def __init__(self, server):
        self.server = server
        self.headless = {}
        self.jobs = {}
        self.lock = threading.Lock()

    def bind(self, process):
        """Called by Operations immediately after it launches a test-only Brick."""
        server = self.server
        if not server.vmtestenabled():
            return
        try:
            record = server.processstat(process.pid)
            if not record or server.processdomain(process.pid) != "brick":
                return
            owner = (process.pid, int(record["started"]))
            login = scope(server)
        except (OSError, ValueError, KeyError):
            return
        with self.lock:
            self.headless[owner] = login

    def release(self, process):
        with self.lock:
            for owner in list(self.headless):
                if owner[0] == process.pid:
                    del self.headless[owner]
                    for job in self.jobs.values():
                        if job["owner"][:2] == owner:
                            job["stop"].set()

    def owner(self, peer):
        server = self.server
        if not server.peerstillvalid(peer) or peer["domain"] != "brick":
            raise PermissionError("peer denied")
        key = (peer["pid"], peer["started"])
        login = scope(server)
        with self.lock:
            bound = self.headless.get(key)
        if bound is not None:
            if not server.vmtestenabled() or login != bound:
                raise PermissionError("session ownership unavailable")
        else:
            with server.STATELOCK:
                record = dict(server.OPMETA.get(str(key[0]), {}))
            if record and record.get("_process_identity") != f"{key[0]}:{key[1]}":
                raise PermissionError("session ownership unavailable")
            if not server.sessionidentityfor(key[0]):
                raise PermissionError("session ownership unavailable")
        return (*key, login)

    @staticmethod
    def summary(job):
        return {
            **job["record"],
            "stdout_bytes": len(job["stdout"]),
            "stderr_bytes": len(job["stderr"]),
            "dropped": dict(job["dropped"]),
        }

    def request(self, request):
        correlation = os.urandom(8).hex()
        try:
            method = request.get("method")
            if method not in FIELDS or set(request) - INTERNAL - FIELDS[method]:
                raise ValueError("unexpected job field")
            owner = self.owner(request["_peer"])
            with self.lock:
                now = time.monotonic()
                for key in list(self.jobs):
                    if self.jobs[key].get("expires", now + 1) < now:
                        del self.jobs[key]
                if method == "start":
                    if (
                        len(self.jobs) >= MAX_JOBS
                        or sum(not j["done"].is_set() for j in self.jobs.values()) >= MAX_LIVE
                    ):
                        raise ValueError("job limit")
                    job = self.start(request, owner)
                    self.jobs[job["record"]["id"]] = job
                elif method == "list":
                    return {
                        "status": "ok",
                        "jobs": [self.summary(j) for j in self.jobs.values() if j["owner"] == owner],
                    }
                else:
                    job = self.jobs.get(request.get("job"))
                    if not job or job["owner"] != owner:
                        raise PermissionError("job unavailable")
                    if method == "stop":
                        job["stop"].set()
                    elif method == "log":
                        stream, offset = request.get("stream"), request.get("offset")
                        if (
                            stream not in ("stdout", "stderr")
                            or type(offset) is not int
                            or not 0 <= offset <= MAX_LOG
                        ):
                            raise ValueError("invalid log range")
                        raw = job[stream][offset : offset + 24576]
                        return {
                            "status": "ok",
                            "data": base64.b64encode(raw).decode("ascii"),
                            "job": self.summary(job),
                            "offset": offset,
                        }
            if method == "get":
                wait = request.get("wait_ms", 0)
                if type(wait) is not int or not 0 <= wait <= 500:
                    raise ValueError("invalid wait")
                job["done"].wait(wait / 1000)
            with self.lock:
                return {"status": "ok", "job": self.summary(job), "correlation": correlation}
        except PermissionError as e:
            return {
                "status": "error",
                "code": "permission_denied",
                "message": e.strerror or str(e),
                "correlation": correlation,
            }
        except (TypeError, ValueError, KeyError) as e:
            return {
                "status": "error",
                "code": "invalid_job",
                "message": str(e)[:160],
                "correlation": correlation,
            }
        except OSError as e:
            return {
                "status": "error",
                "code": "launch_failed",
                "message": e.strerror,
                "correlation": correlation,
            }
        except Exception:  # noqa: BLE001 - fail closed and reap any owned child
            return {
                "status": "error",
                "code": "job_unavailable",
                "message": "job unavailable",
                "correlation": correlation,
            }

    def start(self, request, owner):
        server = self.server
        program = server.PYTHONRUNNER
        policy = server.APPLICATIONCATALOGUE[program]
        if policy["profile"] != "runner" or policy["arguments"] != "python":
            raise PermissionError("runner policy unavailable")
        args = request["arguments"]
        if not isinstance(args, list) or any(not isinstance(x, str) for x in args):
            raise ValueError("invalid arguments")
        args = server.cataloguearguments("python", args)
        if not stat.S_ISREG(os.stat(args[0], follow_symlinks=False).st_mode):
            raise ValueError("regular Python file required")
        cwd = server.userpath(request["cwd"])
        if not (
            cwd == "/"
            or any(
                cwd == p or cwd.startswith(p + "/") for p in ("/master", "/software", "/.ephemeral/volumes")
            )
        ):
            raise PermissionError("working tier denied")
        if not stat.S_ISDIR(os.stat(cwd, follow_symlinks=False).st_mode):
            raise ValueError("working tier required")
        limits = {**policy, "environment": {k: None for k in ENVIRONMENT}}
        environment = server.applicationenvironment(request.get("environment", {}), limits)
        data = base64.b64decode(request.get("input", ""), validate=True)
        duration = request.get("duration", 600)
        if type(duration) is not int or not 1 <= duration <= 600 or len(data) > MAX_INPUT:
            raise ValueError("job limits exceeded")
        if not server.peerstillvalid(request["_peer"]) or scope(server) != owner[2]:
            raise PermissionError("session changed")
        process = server.popensecured(
            [program, *args],
            softwarepath=program,
            security_profile=policy["profile"],
            preexec_fn=server.dropsandboxidentity,
            start_new_session=True,
            cwd=cwd,
            env=environment,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
        try:
            identity = server.processrecord(process.pid)
            if not identity:
                raise RuntimeError("launch identity lost")
            job_id = "J" + os.urandom(12).hex()
            job = {
                "owner": owner,
                "process": process,
                "done": threading.Event(),
                "stop": threading.Event(),
                "stdout": bytearray(),
                "stderr": bytearray(),
                "dropped": {"stdout": 0, "stderr": 0},
                "deadline": time.monotonic() + duration,
                "peer": dict(request["_peer"]),
                "record": {
                    "id": job_id,
                    "pid": process.pid,
                    "name": os.path.basename(args[0]),
                    "started": time.time(),
                    "state": "running",
                    "exit": None,
                },
            }
            info = {
                "name": "runner",
                "script": program,
                "log": "-",
                "user": "desktop",
                "mode": "behind",
                "state": "running",
                "_broker_owned": True,
                "_process_identity": identity["identity"],
                "_owner_pid": owner[0],
                "_owner_started": owner[1],
            }
            if not server.recordstart(process.pid, process, info, []):
                raise RuntimeError("registration failed")
            threading.Thread(target=self.watch, args=(job, data), daemon=True).start()
            return job
        except BaseException:
            process.kill()
            process.wait()
            for pipe in (process.stdin, process.stdout, process.stderr):
                pipe.close()
            raise

    @staticmethod
    def signal(process, number):
        try:
            if process.poll() is None:
                os.killpg(process.pid, number)
        except ProcessLookupError:
            pass

    def watch(self, job, data):
        """Drain both pipes concurrently even after the retention budget is full."""
        process = job["process"]
        pipes = {process.stdout: "stdout", process.stderr: "stderr"}
        state, terminating, checked, exited = "exited", None, 0, None
        try:
            for pipe in (*pipes, process.stdin):
                os.set_blocking(pipe.fileno(), False)
            while True:
                now = time.monotonic()
                if process.poll() is not None:
                    exited = exited or now
                    if not pipes or now - exited > 1:
                        break
                elif terminating is None:
                    if now - checked > 0.5:
                        checked = now
                        try:
                            if self.owner(job["peer"]) != job["owner"]:
                                job["stop"].set()
                        except (PermissionError, OSError, ValueError):
                            job["stop"].set()
                    if job["stop"].is_set() or now >= job["deadline"]:
                        state = "cancelled" if job["stop"].is_set() else "timed_out"
                        terminating = now
                        self.signal(process, signal.SIGTERM)
                elif now - terminating > 0.5:
                    self.signal(process, signal.SIGKILL)
                if not data and not process.stdin.closed:
                    process.stdin.close()
                ready, writable, _ = select.select(list(pipes), [process.stdin] if data else [], [], 0.03)
                if writable:
                    try:
                        data = data[os.write(process.stdin.fileno(), data) :]
                    except BrokenPipeError:
                        data = b""
                    except BlockingIOError:
                        pass
                for pipe in ready:
                    try:
                        block = os.read(pipe.fileno(), 32768)
                    except BlockingIOError:
                        continue
                    if not block:
                        del pipes[pipe]
                        continue
                    stream = pipes[pipe]
                    with self.lock:
                        allowed = min(MAX_LOG - len(job[stream]), len(block))
                        job[stream].extend(block[:allowed])
                        job["dropped"][stream] += len(block) - allowed
        except Exception:  # noqa: BLE001 - fail closed and reap any owned child
            state = "lost"
            self.signal(process, signal.SIGKILL)
        finally:
            for pipe in (process.stdin, process.stdout, process.stderr):
                pipe.close()
            code = process.wait()
            with self.lock:
                job["record"].update(state=state, exit=code, ended=time.time())
                job["expires"] = time.monotonic() + RETENTION
                job["done"].set()
