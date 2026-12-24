"""Windows command line, Windows Terminal and AI entry points for Brick."""

import contextlib
import json
import sys
import time
from pathlib import Path

BOOT = time.monotonic()
HERE = Path(__file__).parent
import windows_brick as brick
from windows_brick import Engine, Fault, available, quote
from .files import language as windows_language
from .host import Host
from .volumes import LintelContext, translate
from .executables import MODES

HELP = """Lintel    The One OS on Windows

  lintel                                   Open Brick at 1/
  lintel tier                              Run a directive in the Windows working tier
  lintel --cd 1/ 'list drives'             Choose a starting tier
  lintel -e 'read 2/Users/example/a.txt'    Write plain text to stdout
  lintel execute 'list drives'             Return a Brick JSON receipt
  lintel session --jsonl                    Keep a Brick session open over stdin/stdout
  lintel --status                          Show the system, mounted drives and providers
  lintel 'list windows tools'              Show explicitly granted Windows programs
  lintel --exec=native launch git with status   Run a Windows executable with user rights
  lintel --version                         Show versions of The One OS and Python
  lintel --shutdown                        Stop only Lintel workers

Use --local first to ignore media containing The One OS, or --usb [D:] to require it.
Use --here for the caller's current directory. --json is an alias for execute.
  lintel --codex                           Register Brick and the Lintel skill (--help for options)
  lintel --local --mcp [--auto|--compact] [--allow-writes] [--allow-tests] [--exec=off|granted|native]
  --exec=MODE precedes standalone directives. Default granted for local use, off for MCP.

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
        "execution": host.windows.host.resolver.mode,
        "one_os": host.OSVERSION,
        "python": release["python"],
        "runtime": "windows-native",
        "kernel": "Windows " + str(sys.getwindowsversion().build),
        "cwd": ctx.display(),
        "drives": reply["items"],
        "usb_conflicts": host.DRIVES[1].get("conflicts", []),
        "catalogue": ctx.language.digest,
        "directives": len(ctx.language.specs),
        "headless": len(ctx.language.specs) - len(unavailable),
        "unavailable": unavailable,
    }


def run(drives, current, args, channel, language=None):
    started = BOOT if language is None else time.monotonic()
    if args in (["--help"], ["-h"]):
        print(HELP)
        return 0
    release = json.loads((HERE / "release.json").read_bytes())
    if args == ["--version"]:
        print(f"Lintel · The One OS {release['version']} · Brick · Python {release['python']}")
        return 0
    mcp = args[:1] == ["--mcp"]
    execution = "off" if mcp else "granted"
    flags = [x for x in (args[1:] if mcp else args[:1]) if x.startswith("--exec=")]
    if flags:
        execution = flags[0].partition("=")[2]
        if len(flags) != 1 or execution not in MODES:
            raise Fault("invalid_arguments", "Choose --exec=off, --exec=granted or --exec=native.")
        args = args.copy()
        args.remove(flags[0])
    channel.host.resolver.mode = execution
    if mcp:
        allow_writes = "--allow-writes" in args
        allow_tests = "--allow-tests" in args
        options = [x for x in args[1:] if x not in ("--allow-writes", "--allow-tests")]
        if len(set(args)) != len(args) or options not in ([], ["--compact"], ["--auto"]):
            raise Fault("invalid_arguments", "Use --mcp [--auto|--compact] [--allow-writes] [--allow-tests] [--exec=MODE]")
        mode, start, words = "mcp", translate(drives, current), []
    else:
        mode, start, words = ("status", "1/", []) if args == ["--status"] else configure(args, current, drives)
    host = Host(drives, release, shared=mode == "json" or bool(words))
    host.windows = channel
    lang = language or windows_language()
    if lang.digest != release["catalogue"]:
        raise Fault("catalogue_mismatch")
    ctx = LintelContext(host=host, language=lang, gui=mode == "interactive")
    channel.ctx = ctx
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
        if mode == "mcp":
            from .mcp import serve

            return serve(engine, options[0][2:] if options else "brief",
                         allow_writes=allow_writes, allow_tests=allow_tests, execution=execution)
        if mode == "session":
            from .session import Session

            return Session(engine).run()
        if mode == "json":
            return brick.execute(
                engine, sentence(words), setup_ms=round(1000 * (time.monotonic() - started), 3)
            )
        from .terminal import Console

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
