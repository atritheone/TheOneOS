"""Windows command line, Windows Terminal and AI entry points for Brick."""

import contextlib
import json
import os
import sys
import time
from pathlib import Path

BOOT = time.monotonic()
HERE = Path(__file__).parent
sys.path[:0] = [str(HERE), str(HERE.parent), "/the one/catalogue/image"]
sys.path.append(
    f"/the one/software/python/lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages"
)

from brick import brick
from brick.brick import Engine, Fault, Language, available, quote
from host import Host
from volumes import LintelContext, parse, translate

HELP = """Lintel    The One OS on Windows

  lintel                                   Open Brick at 1/
  lintel tier                              Run a directive in the Windows working tier
  lintel --cd 1/ "list drives"             Choose a starting tier
  lintel -e "read 2/Users/example/a.txt"   Write plain text to stdout
  lintel execute "list drives"              Return a Brick JSON receipt
  lintel session --jsonl                    Keep a Brick session open over stdin/stdout
  lintel --status                          Show the system, mounted drives and providers
  lintel "list windows tools"              Show allowed Windows programs
  lintel --version                         Show versions of The One OS and Python
  lintel --shutdown                        Stop just this Lintel distribution

Use --local first to ignore media containing The One OS, or --usb [D:] to require it.
Use --here for the caller's current directory. --json is an alias for execute.
With piped stdin and no directive, each line is a Brick directive.
Inside Brick, enter help, list drives or help run. Press Ctrl+D to leave."""


def sentence(words):
    if len(words) == 1:
        return words[0]
    return " ".join(quote(s) if not s or any(c.isspace() or c in """'";""" for c in s) else s for s in words)


def configure(args, current, drives):
    start = None
    if args[:1] == ["--cd"]:
        if len(args) < 2:
            raise Fault("missing_tier")
        start, args = translate(drives, args[1]), args[2:]
    elif args[:1] == ["--here"]:
        start, args = translate(drives, current), args[1:]
    if args[:1] in (["--jsonl"], ["session"]):
        if args not in (["--jsonl"], ["session"], ["session", "--jsonl"]):
            raise Fault("invalid_arguments", "Use lintel session --jsonl")
        return "session", start or "1/", []
    if args[:1] in (["execute"], ["--json"]):
        if len(args) < 2:
            raise Fault("missing_directive")
        return "json", start or "1/", args[1:]
    if args[:1] in (["-e"], ["--exec"], ["--"]):
        args = args[1:]
        if not args:
            raise Fault("missing_directive")
    elif args and args[0].startswith("-"):
        raise Fault("unknown_option", "Unknown Lintel option. Use lintel --help.")
    if not args and sys.stdin.isatty() and sys.stdout.isatty():
        return "interactive", start or "1/", []
    return "plain", start or translate(drives, current), args


def status(engine):
    ctx = engine.ctx
    host = ctx.host
    release = host.release
    reply = engine.run("list drives")
    if reply["status"] != "ok":
        raise Fault("drive_unavailable")
    unavailable = [s.name for s in ctx.language.specs.values() if not available(ctx, s)]
    return {
        "distribution": release["name"],
        "shell": "Brick",
        "windows": host.windows.features if host.windows else None,
        "one_os": host.OSVERSION,
        "python": release["python"],
        "kernel": os.uname().release,
        "cwd": ctx.display(),
        "drives": reply["items"],
        "catalogue": ctx.language.digest,
        "directives": len(ctx.language.specs),
        "headless": len(ctx.language.specs) - len(unavailable),
        "unavailable": unavailable,
    }


def main():
    if os.getuid() != 1000:
        raise Fault("invalid_session")
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="strict" if stream is sys.stdin else "replace")
    drives, current, args = parse(sys.argv[1:])
    channel = None
    if current.startswith("@relay:"):
        from bridge import relay
        return relay(current[7:])
    if current.startswith("@client:"):
        from bridge import Channel
        channel = Channel(current[8:72])
        current = current[72:]
    if current == "@worker":
        from warm import worker
        return worker(run, drives, Language(json.loads((HERE / "directives.json").read_bytes()), windows=True))
    return run(drives, current, args, channel)


def run(drives, current, args, channel, language=None):
    started = BOOT if language is None else time.monotonic()
    if args in (["--help"], ["-h"]):
        print(HELP)
        return 0
    release = json.loads((HERE / "release.json").read_bytes())
    if args == ["--version"]:
        print(f"Lintel · The One OS {release['version']} · Brick · Python {release['python']}")
        return 0
    mode, start, words = ("status", "1/", []) if args == ["--status"] else configure(args, current, drives)
    host = Host(drives, release, shared=mode == "json" or bool(words))
    host.windows = channel
    lang = language or Language(json.loads((HERE / "directives.json").read_bytes()), windows=True)
    if lang.digest != release["catalogue"]:
        raise Fault("catalogue_mismatch")
    ctx = LintelContext(host=host, language=lang, gui=mode == "interactive")
    cwd = ctx.resolve(start)
    if not cwd.is_dir():
        raise Fault("not_a_tier", "Starting tier unavailable. Choose --cd 1/ or --here.")
    ctx.cwd = cwd
    engine = Engine(context=ctx)
    host.services.message("opened " + mode)
    try:
        if mode == "status":
            print(json.dumps(status(engine), ensure_ascii=True, separators=(",", ":")))
            return 0
        if mode == "session":
            from session import Session

            return Session(engine).run()
        if mode == "json":
            return brick.execute(engine, sentence(words), setup_ms=round(1000 * (time.monotonic() - started), 3))
        from terminal import Console

        host.console = Console(engine)
        host.guiprint = host.console.write
        if mode == "interactive":
            return host.console.interact()
        if words:
            text = sentence(words)
            # A lone foreground run may borrow all three handles. Pipelines,
            # background work and JSON requests go through the job broker.
            with contextlib.suppress(Fault):
                parsed = lang.parse(text)
                host.foreground = len(parsed) == 1 and parsed[0].name == "run"
            return host.console.submit(text)
        code = 0
        for line in sys.stdin:
            if line.strip():
                code = host.console.submit(line.rstrip("\r\n")) or code
                if host.exit:
                    break
        return code
    finally:
        host.services.message("closed " + mode)
        engine.shutdown()
        host.operations.close()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except BrokenPipeError:
        sys.exit(1)
    except (Fault, ValueError, OSError) as error:
        print("lintel:", str(error), file=sys.stderr)
        sys.exit(125)
