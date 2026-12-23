"""Console front end. The guest keeps the terminal, JSONL, and Python program fds."""

import os
import secrets
import signal
import subprocess
import sys
import threading

from . import DISTRO
from .drives import SYSTEM, WSL, discover


def launch(command, *args, **options):
    line = [*command, *args]
    if len(subprocess.list2cmdline(line)) >= 32767:
        raise ValueError("Command too long. Use stdin or a JSON Lines session.")
    return subprocess.Popen(line, cwd=SYSTEM, **options)


def run():
    args = sys.argv[1:]
    if os.environ.get("LINTEL_READERS", "4") not in ("1", "2", "4"):
        raise ValueError("Choose 1, 2 or 4 LINTEL_READERS.")
    if "LINTEL_ACTION_GRANT" in os.environ:
        import json
        if not isinstance(json.loads(os.environ["LINTEL_ACTION_GRANT"]), dict):
            raise ValueError("Expected an action approval object.")
    if "LINTEL_WINDOWS_ROOT" in os.environ and not os.path.isdir(os.environ["LINTEL_WINDOWS_ROOT"]):
        raise ValueError("LINTEL_WINDOWS_ROOT must be a directory.")
    if "LINTEL_GIT_APPROVAL" in os.environ:
        import json
        grant = json.loads(os.environ["LINTEL_GIT_APPROVAL"])
        if not isinstance(grant, dict) or grant.get("action") not in ("publish branch", "fetch updates for", "stage", "unstage", "create branch", "switch to branch", "commit staged changes in"):
            raise ValueError("Invalid repository grant.")
    os.environ.pop("WSLENV", None)
    os.environ["WSL_UTF8"] = "1"
    signal.signal(signal.SIGINT, lambda *_: None)
    signal.signal(signal.SIGBREAK, lambda *_: None)
    if args == ["--bind-installed-python"]:
        from .install import bind

        return bind()
    if args == ["--resident-worker"]:
        from .resident import background

        return background()
    if args == ["--shutdown"]:
        from .resident import request

        request()
        return launch([WSL, "--terminate", DISTRO]).wait()
    volumes = discover(args)
    command = [
        WSL,
        "--distribution",
        DISTRO,
        "--user",
        "root",
        "--cd",
        "/",
        "--exec",
        "/bin/lintel",
        "--volumes",
        *(item for row in volumes for item in row),
        "--",
    ]
    cwd = os.getcwd()
    if os.getenv("LINTEL_GUEST_ONLY") == "1" or args in (
        ["--version"],
        ["--help"],
        ["-h"],
    ):
        return launch(command, cwd, *args).wait()
    # Preserve the three console handles for interactive commands and sessions.
    start = 2 if args[:1] == ["--cd"] else 1 if args[:1] == ["--here"] else 0
    tail = args[start:]
    if (
        not any(d[0][1] == "T" for d in volumes)
        and (tail[:1] in (["execute"], ["--json"]) or tail == ["tier"])
        and not any(
            os.environ.get(k)
            for k in (
                "LINTEL_GIT_APPROVAL",
                "LINTEL_SERVICE_GRANT",
                "LINTEL_NATIVE_STAGE",
                "LINTEL_WINDOWS_ROOT",
                "LINTEL_READERS",
                "LINTEL_WRITERS",
                "LINTEL_MEASURE_IO",
                "LINTEL_GUEST_READS",
                "LINTEL_ACTION_GRANT",
                "LINTEL_NO_BROKER",
            )
        )
    ):
        from .resident import request

        response = request(volumes, args)
        if response is not None:
            return response
    from .broker import serve

    token = secrets.token_hex(32)
    with launch(
        command,
        "@relay:" + token,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ) as relay:
        console = sys.stdin.isatty() and sys.stdout.isatty() and (
            not tail or tail[:1] not in (["execute"], ["--json"], ["session"], ["--jsonl"]))
        thread = threading.Thread(target=serve, args=(relay, volumes, None, console), daemon=True)
        thread.start()
        try:
            return launch(command, "@client:" + token + cwd, *args).wait()
        finally:
            relay.stdin.close()
            try:
                relay.wait(2)
            except subprocess.TimeoutExpired:
                relay.kill()
            thread.join(timeout=1)


def main():
    try:
        return run()
    except (OSError, ValueError) as exc:
        print("lintel:", exc, file=sys.stderr)
        return 125
