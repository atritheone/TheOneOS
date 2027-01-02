"""Windows entry points and authenticated fast path for the local worker."""

import ctypes as c
import os
import sys

from . import DISTRO, ENGINE

try:
    from _sha2 import sha256
except ImportError:
    from hashlib import sha256

k = c.WinDLL("kernel32", use_last_error=True)


def identity(pid):
    adv = c.WinDLL("advapi32", use_last_error=True)
    k.OpenProcess.restype = c.c_void_p
    proc = c.c_void_p(k.OpenProcess(0x1000, 0, pid))
    if not proc:
        raise PermissionError("Cannot verify peer process")
    token = c.c_void_p()
    try:
        if not adv.OpenProcessToken(proc, 8, c.byref(token)):
            raise PermissionError("Cannot verify peer token")

        def info(kind):
            buf, size = (
                c.create_string_buffer(4 if kind in (12, 20) else 4096),
                c.c_uint(),
            )
            if not adv.GetTokenInformation(token, kind, buf, len(buf), c.byref(size)):
                raise c.WinError(c.get_last_error())
            return buf

        def sid(kind):
            buf = info(kind)
            ptr = c.c_void_p.from_buffer(buf)
            return c.string_at(ptr, adv.GetLengthSid(ptr))

        # User SID, integrity level, logon LUID, session and elevation.
        return (sid(1), sid(25), info(10).raw[8:16], info(12).raw[:4], info(20).raw[:4])
    finally:
        if token:
            k.CloseHandle(token)
        k.CloseHandle(proc)


def verify(pipe, server=False):
    get = k.GetNamedPipeClientProcessId if server else k.GetNamedPipeServerProcessId
    pid = c.c_uint()
    if not get(c.c_void_p(pipe.fileno()), c.byref(pid)) or identity(pid.value) != identity(os.getpid()):
        raise PermissionError("Windows broker identity mismatch")


def address():
    path = os.path.abspath(__file__)
    key = (
        DISTRO,
        ENGINE,
        sys.executable,
        path,
        os.stat(path).st_mtime_ns,
        identity(os.getpid()),
        os.getenv("LOCALAPPDATA"),
    )
    return r"\\.\pipe\Lintel-" + sha256(repr(key).encode()).hexdigest()[:32]


# Command dispatch


def execute(args, cwd, language=None):
    from .providers import Native
    from .host import run
    from .storage import discover, mount

    if os.environ.get("LINTEL_READERS", "4") not in ("1", "2", "4"):
        raise ValueError("Choose 1, 2 or 4 LINTEL_READERS.")
    if "LINTEL_ACTION_GRANT" in os.environ:
        import json

        if not isinstance(json.loads(os.environ["LINTEL_ACTION_GRANT"]), dict):
            raise ValueError("Expected an action approval object.")
    if "LINTEL_WINDOWS_ROOT" in os.environ and not os.path.isdir(os.environ["LINTEL_WINDOWS_ROOT"]):
        raise ValueError("LINTEL_WINDOWS_ROOT must be a directory.")
    if (
        any(key in os.environ for key in ("LINTEL_GUEST_READS", "LINTEL_GUEST_ONLY"))
        or os.getenv("LINTEL_NATIVE_STAGE") == "0"
    ):
        raise ValueError("Remove legacy provider settings. Lintel now uses native Windows providers.")
    if args[:1] in (["--aliases"], ["--no-aliases"]) and args[1:2] in (["--local"], ["--usb"]):
        # Drive discovery owns the --local / --usb DRIVE prefix.
        args = list(args)
        args.insert(2 if args[1] == "--usb" else 1, args.pop(0))
    descriptors = discover(args)
    drives = mount(descriptors)
    channel = Native(descriptors)
    try:
        return run(drives, cwd, args, channel, language)
    finally:
        channel.host.close()


def main():
    from pathlib import Path
    import windows_brick as brick

    args = sys.argv[1:]
    try:
        if args[:1] == ["--codex"]:
            from .codex import main as configure_codex

            return configure_codex(args[1:], Path(__file__).resolve().parents[2] / "bin/lintel.exe")
        if args[:1] == ["--job-worker"]:
            from .programs import worker
            from .storage import DATA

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
        # A local MCP server can inherit the caller's console. A fresh
        # CREATE_NO_WINDOW child would then default to the OEM code page.
        # Give redirected sessions their own console once, before any work.
        if (any(a == "--mcp" or a.startswith("--exec=") for a in args)
                and sys.stdin and sys.stdout and not sys.stdin.isatty() and not sys.stdout.isatty()
                and not os.getenv("_LINTEL_PRIVATE_IO")):
            from .execution import private_console

            if not private_console():
                import subprocess

                return subprocess.call([sys.executable, *sys.orig_argv[1:]], stdin=sys.stdin, stdout=sys.stdout,
                                       stderr=sys.stderr, creationflags=subprocess.CREATE_NO_WINDOW,
                                       env=dict(os.environ, _LINTEL_PRIVATE_IO="1"))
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


# Local worker fast path


def eligible(args):
    # A local worker has its own stdin. Keep redirected attachments in the
    # initiating process even when the directive was split over CLI arguments.
    words = " ".join(" ".join(args).lower().split())
    if "from input" in words or "with input" in words or "parse input as" in words:
        return False
    if args == ["tier"]:
        return True
    offset = 2 if args[:1] == ["--cd"] else 1 if args[:1] == ["--here"] else 0
    return args[offset : offset + 1] in (["execute"], ["--json"])


def open_procedure(profile):
    """Windowless Explorer entry point. Keep filenames out of Terminal's command grammar."""
    import base64
    import subprocess
    from pathlib import Path

    try:
        if len(sys.argv) != 2:
            raise ValueError("Choose one .bpl file.")
        path = Path(sys.argv[1]).absolute()
        if path.suffix.casefold() != ".bpl" or not path.is_file():
            raise ValueError("Choose an existing .bpl file.")
        terminal = Path(os.environ["LOCALAPPDATA"]) / "Microsoft/WindowsApps/wt.exe"
        if not terminal.is_file():
            raise ValueError("Install Windows Terminal and enable its wt.exe app execution alias.")
        lintel = Path(__file__).resolve().parents[2] / "bin/lintel.exe"
        token = base64.b64encode(str(path).encode("utf-16-le")).decode("ascii")
        return subprocess.call([terminal, "-w", "new", "new-tab", "-p", profile, "-d", ".", "--",
                                lintel, "--bpl-terminal", token], cwd=lintel.parent)
    except (OSError, ValueError) as error:
        c.windll.user32.MessageBoxW(None, str(error), "Lintel", 0x10)
        return 1


def terminal_procedure(token):
    """Use the normal --file path and keep only Explorer's dedicated tab open."""
    import base64
    import msvcrt
    from pathlib import Path

    try:
        path = Path(base64.b64decode(token, validate=True).decode("utf-16-le"))
        if not path.is_absolute() or path.suffix.casefold() != ".bpl":
            raise ValueError("Choose a .bpl file.")
        os.chdir(path.parent)
        sys.argv[1:] = ["--file", str(path)]
        code = main()
    except (OSError, ValueError) as error:
        print("Lintel -", error, file=sys.stderr)
        code = 125
    if sys.stdin.isatty() and sys.stdout.isatty():
        sys.stdout.flush()
        sys.stderr.flush()
        # CONSOLE_SCREEN_BUFFER_INFO begins with size and cursor position.
        info = (c.c_short * 11)()
        if k.GetConsoleScreenBufferInfo(c.c_void_p(msvcrt.get_osfhandle(1)), c.byref(info)) and info[2]:
            print()
        if code:
            print("Exit code -", code)
        if code or info[2] or info[3]:
            print("\n")
        print("Press any key to close...", end="", flush=True)
        try:
            msvcrt.getwch()
        except (KeyboardInterrupt, OSError):
            pass
    return code


def start():
    args = sys.argv[1:]
    if len(args) == 2 and args[0] == "--bpl-terminal":
        return terminal_procedure(args[1])
    if (
        args[:1] == ["--local"]
        and eligible(args[1:])
        and not any(k.startswith("LINTEL_") for k in os.environ)
    ):
        try:
            status = connect(args[1:])
            if status is None:
                from .resident import request

                status = request(args=args[1:])
        except (OSError, ValueError, KeyboardInterrupt) as exc:
            print("lintel: connection interrupted, check the receipt before retrying.", exc, file=sys.stderr)
            return 125
        if status is not None:
            return status

    return main()


def connect(args):
    import json

    frame = json.dumps([None, os.getcwd(), args], ensure_ascii=False).encode()
    if len(frame) > 120 * 1024:
        return None
    k.CreateFileW.restype = c.c_void_p
    h = k.CreateFileW(c.c_wchar_p(address()), 0xC0000000, 0, None, 3, 0x110000, None)
    if h == c.c_void_p(-1).value:
        if c.get_last_error() in (2, 231):
            return None
        raise c.WinError(c.get_last_error())
    handle = c.c_void_p(h)
    try:
        class Peer:
            def fileno(self):
                return h

        verify(Peer())
        mode, count = c.c_uint(2), c.c_uint()
        if not k.SetNamedPipeHandleState(handle, c.byref(mode), None, None):
            raise c.WinError(c.get_last_error())
        if not k.WriteFile(handle, frame, len(frame), c.byref(count), None) or count.value != len(frame):
            raise c.WinError(c.get_last_error())
        response, block = bytearray(), c.create_string_buffer(65536)
        while True:
            ok = k.ReadFile(handle, block, len(block), c.byref(count), None)
            if not ok and c.get_last_error() != 234:
                raise c.WinError(c.get_last_error())
            response.extend(block.raw[: count.value])
            if len(response) > 48 * 1024 * 1024:
                raise ValueError("Response too large")
            if ok:
                break
    finally:
        k.CloseHandle(handle)
    if response == b"remap":
        return None
    status, out, errors = json.loads(response)
    sys.stdout.buffer.write(out.encode())
    sys.stderr.buffer.write(errors.encode())
    return status
