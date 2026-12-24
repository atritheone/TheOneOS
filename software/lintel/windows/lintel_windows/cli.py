"""One native entry for interactive, agent and plain invocations."""

import os
import sys
from pathlib import Path


def execute(args, cwd, language=None):
    from .broker import Native
    from .drives import discover
    from .main import run
    from .roots import mount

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
        if not isinstance(grant, dict) or grant.get("action") not in (
            "publish branch",
            "fetch updates for",
            "stage",
            "unstage",
            "create branch",
            "switch to branch",
            "commit staged changes in",
        ):
            raise ValueError("Invalid repository grant.")

    if (
        any(key in os.environ for key in ("LINTEL_GUEST_READS", "LINTEL_GUEST_ONLY"))
        or os.getenv("LINTEL_NATIVE_STAGE") == "0"
    ):
        raise ValueError("Remove legacy provider settings. Lintel now uses native Windows providers.")
    descriptors = discover(args)
    drives = mount(descriptors)
    channel = Native(descriptors)
    try:
        return run(drives, cwd, args, channel, language)
    finally:
        channel.host.close()


def main():
    import windows_brick as brick

    args = sys.argv[1:]
    try:
        if args[:1] == ["--codex"]:
            from .codex import main as configure_codex

            return configure_codex(args[1:], Path(__file__).resolve().parents[2] / "bin/lintel.exe")
        if args[:1] == ["--job-worker"]:
            from .operations import worker
            from .roots import DATA

            folder = Path(args[1]).resolve(strict=True)
            if folder.parent.name != "jobs" or folder.parents[2] != DATA:
                raise PermissionError()
            return worker(folder)
        if args == ["--resident-worker"]:
            from .resident import background

            return background()
        if args == ["--shutdown"]:
            from .resident import stop

            return stop()
        return execute(args, os.getcwd())
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return 1
    except (brick.Fault, ValueError, OSError) as error:
        if os.getenv("LINTEL_TRACE"):
            import traceback

            traceback.print_exc()
        print("lintel:", str(error), file=sys.stderr)
        return 125
