"""Approved, bounded unittest runs in a disposable project snapshot."""

import contextlib
import json
import os
from pathlib import Path
import stat
import subprocess
import threading
import time

import windows_brick as brick

from .files import pinned
from .programs import Child
from .roots import APP, DATA, checked_stat

GIT = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git/cmd/git.exe"


@contextlib.contextmanager
def local_reads(exe, root):
    """Pin ordinary local metadata. Do not load project-defined helpers."""
    from .files import handle, check_handle, k

    meta = root / ".git"
    if not meta.is_dir():
        raise brick.Fault("unsupported_repository", "Use an ordinary local checkout.")
    with pinned(meta), contextlib.ExitStack() as stack:
        for key in ("commondir", "config.worktree", "objects/info/alternates", "objects/info/http-alternates"):
            if os.path.lexists(meta / key):
                raise brick.Fault("unsupported_repository", "External or shared Git metadata is unsupported.")
        for key in ("objects", "refs", "HEAD", "index", "packed-refs"):
            if os.path.lexists(meta / key):
                stack.enter_context(pinned(meta / key))
        config = meta / "config"
        h = handle(config, 0x80, share=1)
        stack.callback(k.CloseHandle, h)
        check_handle(h)
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="",
                   GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1")
        keys = subprocess.run([str(exe), "config", "--file", str(config), "--no-includes",
                               "--name-only", "--list", "-z"], cwd=root, env=env, timeout=10,
                              stdin=subprocess.DEVNULL, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        if keys.returncode or any(key.startswith((b"include.", b"includeif.", b"filter.", b"core.worktree",
                b"core.attributesfile", b"core.excludesfile", b"extensions.worktreeconfig", b"diff.external"))
                for key in keys.stdout.lower().split(b"\0")):
            raise brick.Fault("unsupported_repository", "Check Git configuration for external helpers or paths.")
        yield env


def walk(root, folder, tick):
    def fail(error):
        raise error
    for directory, dirs, names in os.walk(folder, onerror=fail):
        tick()
        for d in dirs[:]:
            if d.startswith(".") or d in ("__pycache__", "node_modules", "venv"):
                dirs.remove(d)
            else:
                checked_stat(Path(directory) / d)
        for name in names:
            yield (Path(directory) / name).relative_to(root)


def project_files(root, folder, tick):
    if (root / ".git").exists():
        if not GIT.is_file():
            raise brick.Fault("provider_unavailable", "Git is required to select project inputs.")
        with local_reads(GIT, root) as env:
            listing = subprocess.run(
                [str(GIT), "--no-pager", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=NUL",
                 "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
                cwd=root, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                timeout=15, creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if listing.returncode or len(listing.stdout) > 4 * 1024**2:
                raise brick.Fault("test_inputs_unavailable")
        for item in listing.stdout.split(b"\0"):
            if not item:
                continue
            name = item.decode("utf8")
            rel = Path(name)
            if rel.anchor or ".." in rel.parts or ":" in name:
                raise PermissionError()
            yield rel
        # Include an explicitly selected local suite even when Git ignores it.
        # Only the host may add ignored inputs from elsewhere in this checkout.
        if folder != root:
            with pinned(folder):
                yield from walk(root, folder, tick)
        else:
            for file in root.glob("*.py"):
                if file.name.startswith("test") or file.name.endswith("_test.py"):
                    yield file.relative_to(root)
        for name in os.environ.get("LINTEL_TEST_INPUTS", "").split(os.pathsep):
            if not name:
                continue
            path = Path(name)
            if not path.is_absolute() or ".." in path.parts or ":" in str(path)[2:]:
                raise brick.Fault("invalid_test_input")
            if path == root or not path.is_relative_to(root):
                continue
            with pinned(path):
                if path.is_dir():
                    yield from walk(root, path, tick)
                else:
                    yield path.relative_to(root)
    else:
        yield from walk(root, root, tick)


def stage(ctx, root, target, folder, end):
    def tick():
        ctx.tick()
        if time.monotonic() >= end:
            raise brick.Fault("timed_out", status="timed_out")

    (target / folder.relative_to(root)).mkdir(parents=True, exist_ok=True)
    total = 0
    seen = set()
    for rel in project_files(root, folder, tick):
        tick()
        if rel in seen:
            continue
        seen.add(rel)
        if len(seen) > 20000:
            raise brick.Fault("workspace_too_large")
        if (any(p.startswith(".") for p in rel.parts) or rel.suffix.lower() in (".pyc", ".pem", ".key", ".pfx", ".p12")
                or "credentials" in rel.name.casefold()):
            continue
        path = root / rel
        if path.is_relative_to(DATA) or path.is_relative_to(APP):
            raise PermissionError()
        try:
            with pinned(path):
                info = checked_stat(path)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
                    raise brick.Fault("unsupported_test_input", path=rel.as_posix())
                total += info.st_size
                if total > 512 * 1024**2:
                    raise brick.Fault("workspace_too_large")
                dest = target / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                with path.open("rb") as src, dest.open("xb") as out:
                    remaining = info.st_size
                    while remaining:
                        tick()
                        part = src.read(min(remaining, 1024**2))
                        if not part:
                            raise brick.Fault("stale_revision")
                        out.write(part)
                        remaining -= len(part)
                    if src.read(1) or path.stat().st_mtime_ns != info.st_mtime_ns:
                        raise brick.Fault("stale_revision")
        except FileNotFoundError:
            if path.exists():
                raise
            # A tracked deletion is absent in the working tree.
            continue


def capture(ctx, child, end):
    output = [bytearray(), bytearray()]
    truncated = threading.Event()

    def drain(stream, buf):
        while data := stream.read(16384):
            buf.extend(data)
            if len(buf) > 256 * 1024:
                del buf[:-256 * 1024]
                truncated.set()

    threads = []
    try:
        child.stdin.close()
        for stream, buf in zip((child.stdout, child.stderr), output):
            t = threading.Thread(target=drain, args=(stream, buf))
            t.start()
            threads.append(t)
        while child.poll() is None:
            ctx.tick()
            if time.monotonic() >= end:
                raise brick.Fault("timed_out", status="timed_out")
            time.sleep(0.025)
        code = child.wait()
    finally:
        child.close_job()
        for t in threads:
            t.join()
        child.finish(publish=False)
    stdout, stderr = (b.decode("utf8", "replace") for b in output)
    stderr = stderr.removeprefix(child.warning.decode() + "\n")
    log, marker, raw = stdout.rpartition("\n@unittest ")
    if not marker or code not in (0, 1, 5):
        raise brick.Fault("test_runner_failed", (stderr or stdout or "No test receipt.")[-1500:], exit=code)
    try:
        report = json.loads(raw.strip())
        counts = ("tests", "passed", "failed", "errors", "expected_failures", "unexpected_successes", "skipped")
        if (not all(type(report[k]) is int and report[k] >= 0 for k in counts)
                or not isinstance(report["problems"], list) or not isinstance(report["skips"], list)
                or not all(isinstance(row, dict) for row in report["problems"] + report["skips"])):
            raise ValueError()
    except (ValueError, KeyError, TypeError, RecursionError):
        raise brick.Fault("test_runner_failed", "Invalid unittest result.", exit=code) from None
    if truncated.is_set():
        report["output_truncated"] = True
    if len(log) + len(stderr) > 1500:
        report["output_truncated"] = True
    if log or stderr:
        report["output"] = (log + stderr)[-1500:]
    return code, report


def run_suite(ctx, args):
    ctx.failures = []
    root = getattr(ctx, "workspace", ctx.cwd)
    folder = ctx.resolve(args["path"])
    if (not folder.is_relative_to(root) or not folder.is_dir()
            or any(part.startswith(".") for part in folder.relative_to(root).parts)):
        raise brick.Fault("test_directory_required")
    matching = args.get("matching", "*.py")
    if not matching or any(c in matching for c in "/\\:"):
        raise brick.Fault("invalid_test_pattern", "Match Python test file names only.")
    if not any(c in matching for c in "*?["):
        matching = "*" + matching + "*"
    duration = brick.seconds(args, 120)
    end = time.monotonic() + duration
    child = Child([folder.relative_to(root).as_posix(), matching], root, {}, True,
                  suite=lambda source, target: stage(ctx, source, target, folder, end))
    code, report = capture(ctx, child, end)
    if report["skipped"] and not any(report[k] for k in (
            "passed", "failed", "errors", "expected_failures", "unexpected_successes")):
        return brick.result([report], "tests_skipped", status="partial", schema="test")
    if not report["tests"] and not report["errors"]:
        raise brick.Fault("no_tests", "No unittest cases discovered.")
    ctx.failures = report["problems"]
    failed = bool(code or report["errors"] or report["failed"] or report["unexpected_successes"])
    return brick.result([report], "tests_failed" if failed else "tests_passed",
                        status="failed" if failed else "ok", schema="test")
