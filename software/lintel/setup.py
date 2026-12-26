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
import tempfile
import winreg
import zipfile
from pathlib import Path

LOCAL = Path(os.environ["LOCALAPPDATA"])
HOME = LOCAL / "Programs/Lintel"
FRAGMENT = LOCAL / "Microsoft/Windows Terminal/Fragments/Lintel/lintel.json"
COMMAND = LOCAL / "Microsoft/WinGet/Links/lintel.exe"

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
from lintel_windows.quick import start
raise SystemExit(start())
"""


def replace(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        out.write(data)
    Path(out.name).replace(path)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def assemble(archive, folder):
    version = sys.version_info
    if version[:2] not in ((3, 13), (3, 14)) or sys.maxsize <= 2**32 or sys.implementation.name != "cpython":
        raise RuntimeError("Choose Windows x64 CPython 3.13 or 3.14.")
    stub = archive.read("launcher.bin")
    with io.BytesIO() as buf:
        with zipfile.ZipFile(buf, "w") as exe:
            exe.writestr("__main__.py", ENTRY)
        replace(
            folder / "bin/lintel.exe",
            stub + f'#!"{sys.executable}" -I -S -B -X utf8\n'.encode() + buf.getvalue(),
        )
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
    for key, path in (("fragment_sha", FRAGMENT), ("command_sha", COMMAND)):
        if path.is_file() and digest(path.read_bytes()) == info[key]:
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


def install(archive, lab):
    if lab:
        folder = lab.resolve()
        if not folder.name.startswith("Lintel-Lab-"):
            raise ValueError("Use a separate Lintel-Lab- directory.")
        folder.mkdir(parents=True, exist_ok=True)
        assemble(archive, folder)
        print(folder / "bin/lintel.exe")
        return
    HOME.parent.mkdir(parents=True, exist_ok=True)
    with installation_stage() as scratch:
        stage = Path(scratch) / "package"
        meta = assemble(archive, stage)
        binary = stage / "bin/lintel.exe"
        env = {k: v for k, v in os.environ.items() if not k.startswith("LINTEL_")}
        env["LINTEL_NO_BROKER"] = "1"
        if options.import_data:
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
            if previous.get("runtime") == "windows-native" and Path(previous.get("python_exe", "")).is_file():
                subprocess.run([HOME / "bin/lintel.exe", "--shutdown"], timeout=10, check=True)
            HOME.rename(old)
        try:
            stage.rename(HOME)
            fonts()
            command = HOME / "bin/lintel.exe"
            info = dict(meta, runtime="windows-native", command=str(COMMAND), python_exe=sys.executable)
            info["installed"] = {
                p.relative_to(HOME).as_posix(): digest(p.read_bytes()) for p in HOME.rglob("*") if p.is_file()
            }
            info.update(fragment_sha=digest(profile(archive)), command_sha=digest(command.read_bytes()))
            replace(HOME / "install.json", json.dumps(info).encode())
            replace(FRAGMENT, profile(archive))
            # The stable entry needs its own absolute install root when copied to PATH.
            replace(COMMAND, command.read_bytes())
            subprocess.run(
                [COMMAND, "--local", "execute", "tier"], env=env, check=True, capture_output=True, timeout=30
            )
            info["added_path"] = previous.get("added_path", False) or path_entry()
            replace(HOME / "install.json", json.dumps(info).encode())
        except BaseException:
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
        print("The One OS is available in Windows Terminal.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--lab", type=Path)
    parser.add_argument("--import-data", type=Path)
    parser.add_argument("--sha256")
    parser.add_argument("--uninstall", action="store_true")
    options = parser.parse_args()
    if os.getenv("LINTEL_PYTHON") and Path(os.environ["LINTEL_PYTHON"]) != Path(sys.executable):
        python = Path(os.environ["LINTEL_PYTHON"])
        if not python.is_absolute() or python.name.lower() != "python.exe":
            raise ValueError("Choose an absolute python.exe path.")
        env = os.environ.copy()
        del env["LINTEL_PYTHON"]
        raise SystemExit(subprocess.call([python, "-I", *sys.argv], env=env))
    if options.uninstall:
        uninstall()
        raise SystemExit(0)
    with zipfile.ZipFile(sys.argv[0]) as archive:
        install(archive, options.lab)
