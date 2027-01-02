"""Per-user Lintel installer. Start with python -I LintelSetup.pyz."""

import argparse
import contextlib
import ctypes
import hashlib
import io
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import textwrap
import tomllib
import traceback
import winreg
import zipfile
from pathlib import Path

LOCAL = Path(os.environ["LOCALAPPDATA"])
HOME = LOCAL / "Programs/Lintel"
FRAGMENT = LOCAL / "Microsoft/Windows Terminal/Fragments/Lintel/lintel.json"
COMMAND = LOCAL / "Microsoft/WinGet/Links/lintel.exe"
BPL_FRAGMENT = FRAGMENT.parents[1] / "LintelBpl/bpl.json"
BPL_GUID = "{d7dc8995-d9bd-467a-9554-519394c51c55}"
PYTHONW = Path(sys.executable).with_name("pythonw.exe")

ENTRY = b"""import os, sys
directory = os.path.dirname(os.path.realpath(sys.argv[0]))
if os.path.basename(directory).lower() == "links":
    local = os.path.dirname(os.path.dirname(os.path.dirname(directory)))
    app = os.path.join(local, 'Programs', 'Lintel', 'app')
else:
    app = os.path.join(os.path.dirname(directory), 'app')
sys.path[:0] = [app, os.path.join(app, 'lib')]
for f in (sys.stdin,sys.stdout,sys.stderr):
    if f is not None:
        f.reconfigure(encoding='utf-8',newline='\\n' if f!=sys.stdin else None)
"""


def replace(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        out.write(data)
    Path(out.name).replace(path)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def check_python():
    if (sys.version_info[:2] not in ((3, 13), (3, 14), (3, 15)) or sys.implementation.name != "cpython"
            or sysconfig.get_platform() != "win-amd64" or sysconfig.get_config_var("Py_GIL_DISABLED")):
        raise RuntimeError("Choose 64-bit CPython 3.13, 3.14 or 3.15 for Windows x64. Current interpreter - " + sys.executable)


def launcher(path, stub, interpreter, entry):
    with io.BytesIO() as buf:
        with zipfile.ZipFile(buf, "w") as exe:
            exe.writestr("__main__.py", ENTRY + entry.encode())
        replace(path, stub + f'#!"{interpreter}" -I -S -B -X utf8\n'.encode() + buf.getvalue())


def assemble(archive, folder, *, bpl=False):
    check_python()
    version = sys.version_info
    launcher(folder / "bin/lintel.exe", archive.read("launcher.bin"), sys.executable,
             "from lintel_windows.quick import start\nraise SystemExit(start())\n")
    if bpl:
        launcher(folder / "Bpl/LintelBpl.exe", archive.read("windowed.bin"), PYTHONW,
                 f"from lintel_windows.quick import open_procedure\nraise SystemExit(open_procedure({BPL_GUID!r}))\n")
    for name, expected in json.loads(archive.read("manifest.json")).items():
        data = archive.read(name)
        if digest(data) != expected:
            raise ValueError("Damaged input " + name)
        if name.startswith("wheels/"):
            if "cp31" in name and f"cp3{version.minor}-" not in name:
                continue
            if "/pip-" in name:
                replace(folder / "app/tools/pip.whl", data)
                continue
            with zipfile.ZipFile(io.BytesIO(data)) as wheel:
                wheel.extractall(folder / "app/lib")
        elif name.startswith("app/") or name == "client.py":
            replace(folder / name, data)
        elif name.startswith("assets/"):
            replace(folder / Path(name).name, data)
    release = folder / "app/lintel_windows/release.json"
    meta = json.loads(release.read_bytes())
    meta["python"] = sys.version.split()[0]
    replace(release, json.dumps(meta).encode())
    # The isolated launcher uses -B. Prepare checked caches once, with the
    # same interpreter that will run the installed files. A source change
    # invalidates the cache even if timestamp and length are unchanged.
    import py_compile

    app = folder / "app"
    for source in [app / "windows_brick.py", *release.parent.glob("*.py")]:
        py_compile.compile(
            str(source), dfile=source.relative_to(app).as_posix(), doraise=True,
            invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH,
        )
    return meta


def profile(archive):
    info = json.loads(archive.read("profile.json"))
    info["profiles"][0].update(
        commandline=f'"{HOME / "bin/lintel.exe"}" --cd 1/', icon=str(HOME / "The One OS.28.png")
    )
    return json.dumps(info, ensure_ascii=False).encode()


def procedure_profile():
    return json.dumps({"profiles": [{
        "name": "Lintel Scripts", "guid": BPL_GUID, "hidden": True,
        "tabTitle": "Lintel Script", "suppressApplicationTitle": True,
        "commandline": f'"{HOME / "bin/lintel.exe"}"', "icon": str(HOME / "The One OS.28.png"),
        "closeOnExit": "always", "font": {"face": "Fira Code", "size": 10.5},
        "colorScheme": "Lintel Brick", "padding": "8, 8, 8, 8", "historySize": 10000,
    }]}, ensure_ascii=False).encode()


PROGID = "Lintel.BrickScript"
CLASSES = r"Software\Classes"
USER_CHOICE = r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\.bpl\UserChoice"


def reg_value(path, name="", root=winreg.HKEY_CURRENT_USER):
    try:
        with winreg.OpenKey(root, path) as key:
            return winreg.QueryValueEx(key, name)
    except FileNotFoundError:
        return None


def other_bpl_default():
    # Never change a protected UserChoice or displace another registered application.
    for value in (reg_value(USER_CHOICE, "ProgId"), reg_value(".bpl", root=winreg.HKEY_CLASSES_ROOT)):
        if value and str(value[0]).casefold() not in ("", PROGID.casefold()):
            return True
    return False


def registration(legacy=False):
    directory = LOCAL / "Lintel/Bpl" if legacy else HOME / "Bpl"
    icon = directory / "Brick.ico" if legacy else HOME / "Brick.ico"
    return {
        (PROGID, ""): ("Lintel Brick Procedure", winreg.REG_SZ),
        (PROGID + r"\DefaultIcon", ""): (f"{icon},0", winreg.REG_SZ),
        (PROGID + r"\shell", ""): ("open", winreg.REG_SZ),
        (PROGID + r"\shell\open", ""): ("Run with Lintel", winreg.REG_SZ),
        (PROGID + r"\shell\open\command", ""): (f'"{directory / "LintelBpl.exe"}" "%1"', winreg.REG_SZ),
        (".bpl", ""): (PROGID, winreg.REG_SZ),
        (r".bpl\OpenWithProgids", PROGID): (None, winreg.REG_NONE),
    }


def association_plan(enable, previous):
    if not enable and not previous.get("bpl"):
        return []
    values = registration()
    legacy = registration(legacy=True)
    changes = []
    for (key, name), expected in values.items():
        path = CLASSES + "\\" + key
        old = reg_value(path, name)
        if not enable:
            if old == expected:
                changes.append((path, name, old, None))
        elif old != expected:
            if key == ".bpl" and (old is not None or other_bpl_default()):
                continue
            if old is not None and old != legacy[key, name]:
                raise ValueError("Custom .bpl registration preserved. Disable Explorer integration or review " + path)
            changes.append((path, name, old, expected))
    return changes if enable else changes[::-1]


def write_registration(path, name, value):
    if value is not None:
        data, kind = value
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as key:
            winreg.SetValueEx(key, name, 0, kind, data)
        return
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
        winreg.DeleteValue(key, name)
        empty = winreg.QueryInfoKey(key)[:2] == (0, 0)
    if empty:
        with contextlib.suppress(FileNotFoundError):
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)


@contextlib.contextmanager
def apply_association(changes):
    applied = []
    try:
        for path, name, old, new in changes:
            if reg_value(path, name) != old:
                raise RuntimeError("The .bpl association changed during setup. Run setup again.")
            write_registration(path, name, new)
            applied.append((path, name, old))
        yield
    except BaseException:
        for path, name, old in reversed(applied):
            write_registration(path, name, old)
        raise
    finally:
        if applied:
            ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)


def fonts():
    dest = LOCAL / "Microsoft/Windows/Fonts"
    dest.mkdir(parents=True, exist_ok=True)
    with winreg.CreateKey(
        winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows NT\CurrentVersion\Fonts"
    ) as key:
        for source in HOME.glob("FiraCode-*.ttf"):
            target = dest / source.name
            if not target.exists():
                shutil.copyfile(source, target)
                winreg.SetValueEx(
                    key,
                    "Fira Code " + source.stem.split("-")[-1] + " (TrueType)",
                    0,
                    winreg.REG_SZ,
                    str(target),
                )
            ctypes.windll.gdi32.AddFontResourceW(str(target))


def path_entry(remove=False):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
        try:
            value, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            value, kind = "", winreg.REG_EXPAND_SZ
        entry = str(HOME / "bin")
        parts = value.split(";") if value else []
        if remove:
            parts = [x for x in parts if x.casefold() != entry.casefold()]
        elif any(Path(os.path.expandvars(x)) in (HOME / "bin", COMMAND.parent) for x in parts):
            return False
        else:
            parts.append(entry)
        winreg.SetValueEx(key, "Path", 0, kind, ";".join(parts))
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "Environment", 2, 1000, None)
        return True


def uninstall():
    info = json.loads((HOME / "install.json").read_text("utf8"))
    if info.get("runtime") != "windows-native" or HOME.resolve() != HOME:
        raise ValueError("No managed native installation.")
    with apply_association(association_plan(False, info)):
        if BPL_FRAGMENT.is_file() and digest(BPL_FRAGMENT.read_bytes()) == info.get("bpl_fragment_sha"):
            BPL_FRAGMENT.unlink()
    for key, path in (("fragment_sha", FRAGMENT), ("command_sha", COMMAND)):
        if path.is_file() and digest(path.read_bytes()) == info.get(key):
            path.unlink()
    if info.get("added_path"):
        path_entry(True)
    for name, sha in info["installed"].items():
        path = HOME / name
        if not path.resolve().is_relative_to(HOME) or path.is_symlink():
            raise PermissionError()
        if path.is_file() and digest(path.read_bytes()) == sha:
            path.unlink()
    (HOME / "install.json").unlink()
    for folder in sorted(HOME.rglob("*"), reverse=True):
        if folder.is_dir():
            try:
                folder.rmdir()
            except OSError:
                pass
    try:
        HOME.rmdir()
    except OSError:
        pass
    print("Removed Lintel. User data was retained.")


@contextlib.contextmanager
def installation_stage():
    # Windows can retain a mapped launcher after the old directory was renamed.
    # Only a cleanup error in the retired installation is safe to defer.
    published = False
    try:
        with tempfile.TemporaryDirectory(dir=HOME.parent, prefix="Lintel-stage-") as scratch:
            retired = Path(scratch) / "before"
            yield scratch
            published = True
    except PermissionError as exc:
        if (not published or exc.winerror not in (5, 32) or not exc.filename
                or not Path(exc.filename).is_relative_to(retired)):
            raise
        print(f"Update installed. Windows still holds files under {retired}. Reconnect existing sessions.")


def install(archive, lab, options):
    if lab:
        folder = lab.resolve()
        if not folder.name.startswith("Lintel-Lab-"):
            raise ValueError("Use a separate Lintel-Lab- directory.")
        folder.mkdir(parents=True, exist_ok=True)
        assemble(archive, folder, bpl=PYTHONW.is_file())
        print(folder / "bin/lintel.exe")
        return
    progress(options, "Checking package contents and starting a temporary copy")
    if not options.check_only:
        HOME.parent.mkdir(parents=True, exist_ok=True)
    staging = tempfile.TemporaryDirectory(prefix="Lintel-check-") if options.check_only else installation_stage()
    with staging as scratch:
        stage = Path(scratch) / "package"
        meta = assemble(archive, stage, bpl=options.bpl)
        meta.update(aliases=options.aliases, terminal=options.terminal, bpl=options.bpl)
        replace(stage / "app/lintel_windows/release.json", json.dumps(meta).encode())
        binary = stage / "bin/lintel.exe"
        env = {k: v for k, v in os.environ.items() if not k.startswith("LINTEL_")}
        env["LINTEL_NO_BROKER"] = "1"
        if options.check_only:
            env["LOCALAPPDATA"] = scratch
            env["CODEX_HOME"] = str(Path(scratch) / "codex")
        if getattr(options, "import_data", None) and not options.check_only:
            if not options.sha256:
                raise ValueError("Supply the SHA-256 of the trusted export.")
            sys.path.insert(0, str(stage / "app"))
            from lintel_windows.storage import restore

            restore(options.import_data, options.sha256)
        status = json.loads(subprocess.check_output([binary, "--local", "--status"], env=env, timeout=30))
        if status["runtime"] != "windows-native" or status["catalogue"] != meta["catalogue"]:
            raise RuntimeError("Package verification failed.")
        old = Path(scratch) / "before"
        if COMMAND.exists() and (not HOME.exists() or not (HOME / "install.json").exists()):
            raise ValueError("Existing lintel command is not owned by this installation.")
        saved = {p: p.read_bytes() if p.exists() else None for p in (COMMAND, FRAGMENT)}
        previous = {}
        if HOME.exists():
            if HOME.resolve() != HOME or not (HOME / "install.json").is_file():
                raise ValueError("Unrecognized installation.")
            previous = json.loads((HOME / "install.json").read_bytes())
            if previous.get("command") != str(COMMAND):
                raise ValueError("Conflicting command registration")
            if (
                COMMAND.exists()
                and digest(COMMAND.read_bytes()).lower()
                != previous.get("command_sha", previous.get("executable", "")).lower()
            ):
                raise ValueError("Refusing to overwrite an unrelated command.")
            known = set(previous.get("installed", {})) | {"install.json"}
            if "distribution" in previous:
                known.update(
                    {
                        "bin/lintel.exe",
                        "README.md",
                        "FiraCode-OFL.txt",
                        "client.py",
                        "LICENCE.md",
                        "NOTICES.md",
                        "The One OS.28.png",
                    }
                )

            # An older resident worker can have written bytecode next to an
            # installed module. Allow only caches for files in its manifest.
            def managed(path):
                relative = path.relative_to(HOME).as_posix()
                if relative in known:
                    return True
                if path.parent.name == "__pycache__" and path.suffix == ".pyc":
                    return importlib.util.source_from_cache(relative).replace(chr(92), "/") in known
                return False

            unexpected = [f for f in HOME.rglob("*") if f.is_file() and not managed(f)]
            if unexpected:
                raise ValueError("Unexpected files in install directory. Preserve them before updating.")
        fragment = saved[FRAGMENT]
        managed_profile = fragment is not None and digest(fragment) == previous.get("fragment_sha")
        if options.terminal and fragment is not None and not managed_profile:
            raise ValueError("A custom Terminal profile was preserved. Choose command line only or review " + str(FRAGMENT))
        changes = association_plan(options.bpl, previous)
        procedure = procedure_profile() if options.bpl else None
        if options.bpl or previous.get("bpl"):
            current = BPL_FRAGMENT.read_bytes() if BPL_FRAGMENT.exists() else None
            owned = current is not None and digest(current) == previous.get("bpl_fragment_sha")
            if options.bpl and current is not None and not owned:
                # The original standalone launcher used the same profile with different indentation.
                if json.loads(current) != json.loads(procedure):
                    raise ValueError("Custom Terminal profile preserved. Disable Explorer integration or review " +
                                     str(BPL_FRAGMENT))
            if options.bpl or owned:
                saved[BPL_FRAGMENT] = current
        if options.codex != "skip":
            progress(options, "Checking Codex settings and testing the Brick tool")
        apply_codex = codex_plan(stage, options)
        if options.check_only:
            return
        progress(options, "Installing the verified files and applying your choices")
        added = False
        if HOME.exists():
            if previous.get("runtime") == "windows-native" and Path(previous.get("python_exe", "")).is_file():
                subprocess.run([HOME / "bin/lintel.exe", "--shutdown"], timeout=10, check=True)
            HOME.rename(old)
        try:
            stage.rename(HOME)
            if options.terminal:
                fonts()
            command = HOME / "bin/lintel.exe"
            info = dict(meta, runtime="windows-native", command=str(COMMAND), python_exe=sys.executable)
            info["installed"] = {
                p.relative_to(HOME).as_posix(): digest(p.read_bytes()) for p in HOME.rglob("*") if p.is_file()
            }
            info.update(fragment_sha=digest(profile(archive)) if options.terminal else None,
                        bpl_fragment_sha=digest(procedure) if procedure else None,
                        command_sha=digest(command.read_bytes()))
            replace(HOME / "install.json", json.dumps(info).encode())
            if options.terminal:
                replace(FRAGMENT, profile(archive))
            elif managed_profile:
                FRAGMENT.unlink()
            if procedure:
                replace(BPL_FRAGMENT, procedure)
            elif BPL_FRAGMENT in saved:
                BPL_FRAGMENT.unlink()
            # The stable entry needs its own absolute install root when copied to PATH.
            replace(COMMAND, command.read_bytes())
            subprocess.run(
                [COMMAND, "--local", "execute", "tier"], env=env, check=True, capture_output=True, timeout=30
            )
            added = not previous.get("added_path", False) and path_entry()
            info["added_path"] = previous.get("added_path", False) or added
            replace(HOME / "install.json", json.dumps(info).encode())
            with apply_association(changes):
                if apply_codex:
                    apply_codex()
        except BaseException:
            if added:
                path_entry(True)
            if HOME.exists():
                HOME.rename(stage)
            if old.exists():
                old.rename(HOME)
            for path, value in saved.items():
                if value is None:
                    path.unlink(missing_ok=True)
                else:
                    replace(path, value)
            raise


def setup_options(parser):
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--interactive", action="store_true", help="walk through the choices before making changes")
    mode.add_argument("--yes", action="store_true", help="use specified or saved choices without prompts")
    mode.add_argument("--check-only", action="store_true", help="verify in a temporary folder without installing")
    parser.add_argument("--terminal", action=argparse.BooleanOptionalAction, default=None,
                        help="add the Windows Terminal profile and bundled font")
    parser.add_argument("--bpl", action=argparse.BooleanOptionalAction, default=None,
                        help="register .bpl procedures with Explorer and Windows Terminal")
    parser.add_argument("--aliases", action=argparse.BooleanOptionalAction, default=None,
                        help="use the shortest Brick aliases or show full directives")
    parser.add_argument("--codex", choices=("skip", "plugin", "tool", "both"),
                        help="leave Codex alone, install the local plugin, or use standalone Brick with or without its skill")
    parser.add_argument("--access", choices=("host", "project"),
                        help="use Codex permissions or limit the tool to project operations")
    parser.add_argument("--inline-panel", action=argparse.BooleanOptionalAction, default=None,
                        help="show inline Brick history (default for new plugin installations)")
    parser.add_argument("--prefer-lintel", action=argparse.BooleanOptionalAction, default=None,
                        help="add or remove the Lintel shell preference in AGENTS.md with --codex plugin or both")
    parser.add_argument("--log", type=Path, help=argparse.SUPPRESS)


def previous_choices(args):
    previous = {}
    if HOME.exists():
        if HOME.resolve() != HOME or not (HOME / "install.json").is_file():
            raise ValueError(f"Unrecognised installation. Check the contents of {HOME} before continuing.")
        previous = json.loads((HOME / "install.json").read_bytes())
    args.updating = bool(previous)
    args.installed = previous.get("version", "earlier release")
    if args.terminal is None:
        args.terminal = args.bpl is True or previous.get("terminal", True)
    args.bpl_available = PYTHONW.is_file() and (LOCAL / "Microsoft/WindowsApps/wt.exe").is_file()
    if args.bpl is None:
        args.bpl = args.terminal and previous.get("bpl", args.bpl_available)
    args.bpl_other = other_bpl_default() if args.bpl_available else False
    args.config = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    args.custom = False
    args.codex_explicit = args.codex is not None
    args.plugin_installed = False
    current = None
    path = args.config / "config.toml"
    if args.codex != "skip" and path.exists():
        try:
            raw = path.read_text("utf-8-sig")
            config = tomllib.loads(raw)
            current = config.get("mcp_servers", {}).get("lintel")
            plugins = config.get("plugins", {})
            entry = next((plugins[name] for name in (
                "lintel@The_One_OS", "lintel@the_one_os", "lintel@the-one-os"
            ) if name in plugins), None)
            args.plugin_installed = entry is not None
            if args.plugin_installed:
                plugin = args.config / "lintel-marketplace/plugins/lintel/.mcp.json"
                args.custom = current is not None or entry.get("enabled") is False
                current = json.loads(plugin.read_bytes())["mcpServers"]["lintel"]
            else:
                args.custom = bool(current is not None and "# BEGIN Lintel managed MCP" not in raw)
        except (OSError, ValueError, AttributeError, KeyError, TypeError):
            args.custom = True
    saved = current.get("args", []) if isinstance(current, dict) else []
    if not isinstance(saved, list):
        args.custom, saved = True, []
    args.registered = current is not None and not args.custom
    args.prior_access = ("Codex controls approval" if "--host-managed" in saved else
                         "Windows programs enabled" if "--exec=native" in saved else
                         "Selected Windows programs enabled" if "--exec=granted" in saved else
                         "Project access, programs off")
    if "--host-managed" not in saved:
        args.prior_access += ", tests " + ("on" if "--allow-tests" in saved else "off")
    args.tool_aliases = "--aliases" in saved if args.registered else False
    if args.inline_panel is None:
        args.inline_panel = "--inline-panel" in saved if args.registered else args.codex in (None, "plugin")
    args.change_aliases = args.aliases is not None
    if args.aliases is None:
        args.aliases = previous.get("aliases", False)
    if args.codex is None:
        if args.registered:
            managed_skill = (args.config / "skills/lintel/.lintel.sha256").is_file()
            args.codex = "plugin" if args.plugin_installed else ("both" if managed_skill else "tool")
        else:
            args.codex = "skip" if args.updating or args.custom else "plugin"
    if args.prefer_lintel is not None and args.codex not in ("plugin", "both"):
        raise ValueError("Choose --codex plugin or --codex both to manage the Lintel skill and shell preference.")
    if args.access and args.codex == "skip":
        raise ValueError("Choose --codex plugin when specifying Codex access.")


class Cancelled(Exception):
    pass


class CheckOnly(Exception):
    pass


def setup_error(message):
    """Reserve red for errors on terminals that support ANSI output."""
    text = f"Setup stopped - {message}"
    if "NO_COLOR" not in os.environ and sys.stderr.isatty():
        mode = ctypes.c_ulong()
        handle = ctypes.c_void_p(ctypes.windll.kernel32.GetStdHandle(-12))
        if ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)) and mode.value & 4:
            text = f"\033[31m{text}\033[0m"
    print(text, file=sys.stderr, flush=True)


def ask(question, choices, default):
    print("\n" + question)
    keys = {}
    for index, (key, title, detail) in enumerate(choices, 1):
        keys[str(index)] = key
        marker = "  [default]" if key == default else ""
        print(f"  {index}   {title}{marker}")
        print(textwrap.fill(detail, width=74, initial_indent="      ", subsequent_indent="      "))
    while True:
        answer = input("  Choose a number or press Enter > ").strip().lower()
        if not answer:
            return default
        if answer in ("q", "quit", "cancel"):
            raise Cancelled
        if answer in ("v", "verify"):
            raise CheckOnly
        if answer in keys:
            return keys[answer]
        print(f"  Choose 1 to {len(keys)}, Enter for the default, V to verify or Q to quit.")


def questions(args, source):
    print("\nPress Enter for the marked choice. V verifies only. Q cancels setup.")
    if source and not args.offline_only:
        args.offline = ask("Where should setup get the required packages?", [
            (False, "Use the cache and download missing packages",
             "Use local copies first. Download missing files from PyPI and check their fingerprints."),
            (True, "Work offline", "Use only cached packages. Setup stops if a file is missing."),
        ], args.offline)
    args.terminal = ask("How would you like to open Lintel?", [
        (True, "Windows Terminal and the command line",
         "Add The One OS to the Terminal menu and install Fira Code for your account."),
        (False, "Command line only",
         "Type lintel in a terminal. Omit the managed Terminal profile. Existing fonts stay installed."),
    ], args.terminal)
    if args.terminal and args.bpl_available:
        args.bpl = ask("How should File Explorer handle .bpl files?", [
            (True, "Run with Lintel in Windows Terminal",
             "Add the Brick icon and wait for a key after the procedure finishes. Only open files you trust. "
             "If another app is the default, use Open with to select Lintel."),
            (False, "Command line only",
             "Skip or remove Lintel's managed file association. You can still run lintel FILE.bpl."),
        ], args.bpl)
    else:
        args.bpl = False
    args.aliases = ask("How should Lintel display Brick directives?", [
        (False, "Full directives", "Show open tier and search. This makes Brick easier to learn."),
        (True, "Shortest aliases", "Show ot for open tier and s for search. Both forms still work."),
    ], args.aliases)
    args.change_aliases = True
    if args.custom and not args.codex_explicit:
        print("\nSetup will preserve your custom or disabled Codex connection.")
        args.codex = "skip"
        return
    if not args.codex_explicit:
        args.codex = ask("What would you like to install?", [
            ("plugin", "Lintel with the local Codex plugin",
             "Install Lintel and connect Brick and its skill in Codex. Requires Codex with local plugin support. "
             "Replaces a managed standalone connection."),
            ("skip", "Lintel only",
             "Use Lintel without Codex. Leave existing Codex settings and instructions untouched."),
        ], "skip" if args.codex == "skip" else "plugin")
    if args.codex != "skip":
        choices = [
            ("host", "Let Codex control approval",
             "Brick can run programs and tests and use files outside the project with your Windows account rights."),
            ("project", "Project access",
             "Allow project queries, reversible edits and Windows inventory. Disable program and test launches."),
        ]
        if args.registered:
            choices.insert(0, (None, "Keep current access", args.prior_access + "."))
        args.access = ask("What should Codex be able to do?", choices, args.access or (None if args.registered else "host"))
        args.inline_panel = ask("How should Codex show Brick calls?", [
            (True, "Inline history", "Save directives, attached inputs and outputs in protected local history. These can contain sensitive text. Review the plugin hook in Codex to detect tool switches."),
            (False, "Normal tool calls", "Use the standard Codex display without an extra panel."),
        ], args.inline_panel)

    if args.codex in ("both", "plugin"):
        integration = "the Lintel plugin" if args.codex == "plugin" else "Lintel"
        choices = [
            (None, "Leave AGENTS.md unchanged",
             "Keep your existing instructions. You can still ask Codex to use Lintel."),
            (True, "Prefer Lintel for shell operations",
             f"Use {integration} when a shell is needed. Keep built-in editing, search and other Codex tools. Use Git directly. "
             "Use PowerShell only when Lintel cannot do the work and report why. "
             "Setup adds one section to your global AGENTS.md and keeps your other instructions."),
        ]
        if args.updating or (args.config / "AGENTS.md").exists() or args.prefer_lintel is False:
            choices.append((False, "Remove the Lintel preference",
                            "Remove only the unchanged section added by Lintel. Keep the integration installed."))
        args.prefer_lintel = ask("How should Codex run shell operations?", choices, args.prefer_lintel)
    else:
        args.prefer_lintel = None


def review(args, source):
    def line(title, value):
        print(f"  {title:<20}{value}")
    print("\nYour choices")
    print("-" * 68)
    line("Install folder", HOME)
    line("Command", "lintel for this Windows user")
    line("Terminal menu", "The One OS and Fira Code" if args.terminal else "Command line only")
    if args.bpl:
        line(".bpl procedures", "Open with Lintel, keep current default" if args.bpl_other else
             "Run in Windows Terminal with the Brick icon")
    else:
        line(".bpl procedures", "Command line only")
        if args.terminal and not args.bpl_available:
            print("  Explorer integration requires the Windows Terminal wt.exe alias and pythonw.exe.")
    line("Brick directives", "Shortest aliases" if args.aliases else "Full directives")
    line("Codex", {"plugin": "Local Lintel plugin with Brick and the skill", "both": "Standalone Brick and skill",
                   "tool": "Brick tool only", "skip": "Lintel only, leave Codex unchanged"}[args.codex])
    if args.codex != "skip":
        access = {"host": "Codex controls approval", "project": "Project access, programs and tests off"}
        line("Access", access.get(args.access, args.prior_access if args.registered else access["host"]))
        line("Codex directives", "Shortest aliases" if codex_aliases(args) else "Full directives")
        line("Brick display", "Inline history" if args.inline_panel else "Normal tool calls")
        if args.codex in ("both", "plugin"):
            line("Codex shell", {None: "Leave AGENTS.md unchanged", True: "Prefer Lintel",
                                 False: "Remove the Lintel preference"}[args.prefer_lintel])
            if args.prefer_lintel is not None:
                line("Instructions", args.config / "AGENTS.md")
                if args.prefer_lintel and (args.config / "AGENTS.override.md").is_file():
                    print("  A non-empty AGENTS.override.md takes priority over AGENTS.md.")
    if source:
        line("Packages", "Offline cache only" if args.offline else "Cache first, PyPI if needed")
    if getattr(args, "import_data", None):
        line("Import data", args.import_data)
    print("-" * 68)


def codex_aliases(args):
    return args.aliases if args.change_aliases or not args.registered else args.tool_aliases


def guide(args, version, source):
    action = "Update" if args.updating else "Install"
    print(f"\n{action} Lintel {version} for Windows")
    print("=" * 68)
    print(f"Python {sys.version.split()[0]} detected.")
    if args.updating:
        print(f"Installed version - {args.installed}. Your saved data stays in place.")
    else:
        print("Lintel brings the Brick command language to Windows.")
    print("Type lintel from any folder. Setup updates your user PATH if needed.")
    if source:
        print("The build uses this local checkout, including any uncommitted changes.")
    if args.check_only:
        return
    edit = not args.updating
    while True:
        if edit and not args.yes:
            questions(args, source)
        review(args, source)
        if args.yes:
            return
        print("Close other Lintel sessions and disconnect its MCP before continuing.")
        print(f"\n  Y  {action} now     E  Edit choices     V  Verify only     Q  Quit")
        while True:
            answer = input("  Confirm [Q] > ").strip().casefold()
            if answer in ("y", "yes"):
                return
            if answer in ("v", "verify"):
                raise CheckOnly
            if answer in ("e", "edit"):
                edit = True
                break
            if answer in ("", "q", "quit", "n", "no", "cancel"):
                raise Cancelled
            print("  Enter Y, E, V or Q.")


def codex_plan(stage, args):
    """Check the bundled connector and prepare all owned changes before replacing Lintel."""
    if args.codex == "skip":
        return None
    path = stage / "app/lintel_windows/codex.py"
    spec = importlib.util.spec_from_file_location("lintel_registration", path)
    api = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(api)
    config = args.config / "config.toml"
    old = api.contents(config)
    settings = {"aliases": codex_aliases(args), "inline_panel": args.inline_panel}
    if args.access == "project":
        settings.update(allow_tests=False, execution="off")
    elif args.access == "host":
        settings["host_managed"] = True
    if args.codex == "plugin" or api.plugin_settings(old)[1] is not None:
        with contextlib.redirect_stdout(args.details):
            return api.plugin_plan(args.config, (HOME / "bin/lintel.exe").resolve(), args.codex,
                                   settings, args.prefer_lintel, test_exe=stage / "bin/lintel.exe")
    new = api.registration((HOME / "bin/lintel.exe").resolve(), old, False, **settings)
    flags = tomllib.loads(new.decode("utf-8-sig"))["mcp_servers"]["lintel"]["args"]
    changes = [(config, old, new)] if old != new else []
    if args.codex == "both":
        changes.extend(api.skill_changes(args.config, False, False))
        changes.extend(api.shell_changes(args.config, args.prefer_lintel, plugin=False))
    with contextlib.redirect_stdout(args.details):
        api.probe(stage / "bin/lintel.exe", "--host-managed" in flags, "--aliases" in flags, "--inline-panel" in flags)

    def apply():
        if api.contents(config) != old:
            raise RuntimeError("Codex settings changed during setup. Please run setup again.")
        api.apply_changes(changes)

    return apply


def progress(args, message):
    args.step += 1
    print(f"  [{args.step}/{args.total}]  {message}", flush=True)
    print(message, file=args.details, flush=True)


def run_setup(args, version, prepare=None):
    """Shared interface for the source updater, .pyz and Windows executable."""
    source = prepare is not None
    if args.log:
        log = args.log.open("a", encoding="utf-8")
    else:
        log = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", prefix="Lintel-setup-", suffix=".log", delete=False)
    with log:
        args.details = log
        print(f"Lintel {version} / Python {sys.version.split()[0]}", file=log)
        try:
            check_python()
            previous_choices(args)
            args.offline_only = source and args.offline
            try:
                guide(args, version, source)
            except CheckOnly:
                args.check_only = True
            except (Cancelled, EOFError, KeyboardInterrupt):
                print("\nSetup cancelled. Lintel and Codex settings were left alone.")
                return 0
            if args.bpl and (not args.terminal or not args.bpl_available):
                raise ValueError("Choose the Terminal profile and enable the Windows Terminal wt.exe alias "
                                 "with pythonw.exe installed, or choose --no-bpl.")
            args.step = 0
            args.total = 1 + 2 * source + (args.codex != "skip") + (not args.check_only)
            print("\nVerifying only. No installation or Codex changes." if args.check_only else "\nPreparing Lintel")
            if source:
                prepare(args)
            with zipfile.ZipFile(args.output) as archive:
                install(archive, None, args)
            if args.check_only:
                print("\nChecks passed. Lintel and Codex settings were left alone.")
            else:
                print("\nLintel is ready. Open a new terminal and type lintel.")
                if args.terminal:
                    print("You can also choose The One OS in Windows Terminal.")
                if args.bpl:
                    if args.bpl_other:
                        print("Your .bpl default was kept. Choose Open with to use Lintel.")
                    else:
                        print("Double-click a trusted .bpl file to run it in Windows Terminal.")
                if args.codex == "plugin":
                    print("Restart Codex, then look for Lintel under The One OS in Plugins.")
                elif args.codex != "skip":
                    print("Reconnect the Lintel MCP in Codex to load the selected settings.")
                if args.prefer_lintel is not None:
                    print("Start a new Codex session to load your instructions.")
                print("Try " + ("ot" if args.aliases else "open tier") + " to list the current folder.")
            print("Checks passed.", file=log)
            return 0
        except (Exception, KeyboardInterrupt) as exc:
            traceback.print_exc(file=log)
            if isinstance(exc, subprocess.CalledProcessError) and exc.stderr:
                print(exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else exc.stderr, file=log)
            if isinstance(exc, KeyboardInterrupt):
                message = "Setup interrupted."
            elif isinstance(exc, (PermissionError, subprocess.TimeoutExpired)) or getattr(exc, "winerror", None) in (5, 32):
                message = ("Close Lintel and disconnect its MCP. If access is still denied, "
                           "the PowerShell updater can check the installation folder permissions.")
            elif isinstance(exc, subprocess.CalledProcessError):
                message = "A Lintel verification command failed. Close open Lintel sessions and check the log."
            elif isinstance(exc, OSError) and getattr(exc, "reason", None):
                message = "Could not download a required package. Check the network connection or use the offline cache."
            else:
                message = str(exc) or "A verification step failed. Open the log for details."
            setup_error(message)
            return 1
        finally:
            print("Log - " + str(log.name), flush=True)


def main():
    if os.getenv("LINTEL_PYTHON") and Path(os.environ["LINTEL_PYTHON"]) != Path(sys.executable):
        python = Path(os.environ["LINTEL_PYTHON"])
        if not python.is_absolute() or python.name.lower() != "python.exe":
            raise ValueError("Choose an absolute python.exe path.")
        env = os.environ.copy()
        del env["LINTEL_PYTHON"]
        return subprocess.call([python, "-I", "-B", *sys.argv], env=env)
    if Path(sys.argv[0]).suffix.lower() == ".py":
        # Invoked from the checkout, where there is no embedded package yet.
        return subprocess.call([sys.executable, "-I", "-B", Path(__file__).with_name("build.py"), "update", *sys.argv[1:]])
    parser = argparse.ArgumentParser(description="Install or update Lintel for this Windows account.")
    parser.color = False  # argparse colours help by default on Python 3.14.
    setup_options(parser)
    parser.add_argument("--lab", type=Path, help="extract an isolated package for verification")
    parser.add_argument("--import-data", type=Path, help="restore a trusted Lintel data export during setup")
    parser.add_argument("--sha256", help="expected SHA-256 of the data export")
    parser.add_argument("--uninstall", action="store_true", help="remove managed Lintel files and keep personal data")
    args = parser.parse_args()
    if args.uninstall:
        if args.lab or args.import_data or args.check_only:
            parser.error("Use --uninstall separately.")
        uninstall()
        return 0
    if bool(args.import_data) != bool(args.sha256):
        parser.error("Use --import-data and --sha256 together.")
    args.output = Path(sys.argv[0])
    with zipfile.ZipFile(args.output) as archive:
        if args.lab:
            install(archive, args.lab, args)
            return 0
        version = json.loads(archive.read("app/lintel_windows/release.json"))["version"]
    return run_setup(args, version)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if stream and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        status = main()
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as exc:
        setup_error(exc)
        status = 1
    if Path(sys.argv[0]).suffix.lower() in (".exe", ".py") and sys.stdin.isatty() and len(sys.argv) == 1:
        with contextlib.suppress(EOFError, KeyboardInterrupt):
            input("\nPress Enter to close.")
    raise SystemExit(status)
