"""Build, inspect and verify the offline Lintel installer with Windows Python."""

import argparse
import ast
import contextlib
import errno
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
INSTALLER = HERE / "dist/LintelSetup.pyz"
SOURCES = {
    **{"app/examples/" + name: HERE / "examples" / name for name in (
        "check-package.bpl", "install.bpl", "verify-files.bpl", "manifest.json",
        "assets/Welcome.txt", "assets/example.bpl", "task-status.bpl",
        "windows-status.bpl", "windows_status.py",
    )},
    "app/lintel_windows/codex.py": HERE / "codex.py",
    "app/lintel_windows/command.html": HERE / "windows/lintel_windows/command.html",
    **{"app/lintel_windows/plugin/" + name: HERE / "plugin" / name for name in (
        ".codex-plugin/plugin.json", "marketplace.json", "assets/t1os-black.png", "assets/t1os-white.png",
    )},
    "app/lintel_windows/skills/lintel/SKILL.md": HERE / "skills/lintel/SKILL.md",
    "app/windows_brick.py": ROOT / "source/build software/brick/brick.py",
    "app/GODDESS/calculation.py": ROOT / "source/build software/GODDESS/calculation.py",
    "client.py": ROOT / "scripts/brick/client.py",
    "profile.json": HERE / "windows/profile.json",
    "__main__.py": HERE / "setup.py",
}

sys.path.insert(0, str(ROOT / "scripts/brick"))
from catalogue import original, overview, shipped


def source_bytes(path):
    data = path.read_bytes()
    return data if path.suffix == ".png" else data.replace(b"\r\n", b"\n")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def build(cache, target, offline, report=None):
    target.parent.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    lock = json.loads((HERE / "native.json").read_bytes())
    files = {}
    for name, expected in lock["wheels"].items():
        wheel = cache / name
        data = wheel.read_bytes() if wheel.is_file() else None
        if data is None or digest(data) != expected:
            if offline:
                raise ValueError(f"Missing or damaged cached package - {name}. Retry with downloads enabled.")
            if report:
                report("Fetching " + name.split("-")[0] + " from PyPI")
            project, version = name.split("-")[:2]
            with urllib.request.urlopen(
                f"https://pypi.org/pypi/{project}/{version}/json", timeout=30
            ) as source:
                url = next(entry["url"] for entry in json.load(source)["urls"] if entry["filename"] == name)
            with urllib.request.urlopen(url, timeout=90) as source:
                data = source.read()
            if digest(data) != expected:
                raise ValueError("The downloaded package did not match its fingerprint - " + name)
            with tempfile.NamedTemporaryFile(dir=cache, delete=False) as pending:
                temporary = Path(pending.name)
                pending.write(data)
            try:
                temporary.replace(wheel)
            finally:
                temporary.unlink(missing_ok=True)
        files["wheels/" + name] = data
        if name.startswith("pip-"):
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                files["launcher.bin"] = archive.read("pip/_vendor/distlib/t64.exe")
                files["windowed.bin"] = archive.read("pip/_vendor/distlib/w64.exe")
    for p in sorted((HERE / "assets").iterdir()):
        files["assets/" + p.name] = p.read_bytes()
    for p in sorted((HERE / "windows/lintel_windows").glob("*.py")):
        files["app/lintel_windows/" + p.name] = p.read_bytes().replace(b"\r\n", b"\n")
    for key, src in SOURCES.items():
        files[key] = source_bytes(src)
    files["app/version.txt"] = lock["version"].encode() + b"\n"
    files["app/lintel_windows/directives.json"] = json.dumps(original(), ensure_ascii=False).encode()
    engine = digest(files["app/windows_brick.py"])
    files["app/lintel_windows/__init__.py"] = f'DISTRO = "LintelNative"\nENGINE = "{engine}"\n'.encode()
    files["app/lintel_windows/release.json"] = json.dumps(
        dict(name="Lintel", version=lock["version"], engine=engine, catalogue=shipped(windows=True).digest)
    ).encode()
    files["manifest.json"] = json.dumps({k: digest(v) for k, v in files.items()}, sort_keys=True).encode()
    with zipfile.ZipFile(target, "w") as archive:
        for key, value in sorted(files.items()):
            archive.writestr(zipfile.ZipInfo(key), value, compress_type=zipfile.ZIP_DEFLATED)
    checksum = digest(target.read_bytes())
    target.with_suffix(".pyz.sha256").write_text(checksum + "  " + target.name + "\n")
    # The optional stock console stub resolves python.exe on the destination.
    # The .pyz also supports explicit interpreter selection without a PATH entry.
    exe = target.with_suffix(".exe")
    exe.write_bytes(files["launcher.bin"] + b"#!python.exe -I -B\n" + target.read_bytes())
    exe_sha = digest(exe.read_bytes())
    exe.with_suffix(".exe.sha256").write_text(exe_sha + "  " + exe.name + "\n")
    target.with_suffix(".json").write_text(
        json.dumps(
            dict(
                runtime="windows-native",
                installer=checksum,
                executable=exe_sha,
                inputs=json.loads(files["manifest.json"]),
            ),
            indent=2,
        )
    )
    print(target, checksum)


def inspect(path):
    docs = ROOT / "docs/brick"
    guide = docs / "README.md"
    if guide.is_file():
        text = guide.read_text("utf8")
        if text != overview(text):
            raise ValueError("Regenerate the Brick overview from the portable catalogue")
        for page in docs.rglob("*.md"):
            for link in re.findall(r"\]\(([^)]+)\)", page.read_text("utf8")):
                target = unquote(link).split("#")[0]
                if "://" not in target and "source/" in target and not (page.parent / target).exists():
                    raise ValueError(f"Stale source link in {page.name}: {link}")
    if path.with_suffix(".pyz.sha256").read_text().split()[0] != digest(path.read_bytes()):
        raise ValueError("Installer digest mismatch")
    with zipfile.ZipFile(path) as z:
        exe = path.with_suffix(".exe")
        if exe.read_bytes() != z.read("launcher.bin") + b"#!python.exe -I -B\n" + path.read_bytes():
            raise ValueError("Executable and archive disagree")
        manifest = json.loads(z.read("manifest.json"))
        if sorted(z.namelist()) != sorted([*manifest, "manifest.json"]):
            raise ValueError("Unexpected installer entries")
        for name, sha in manifest.items():
            data = z.read(name)
            if digest(data) != sha:
                raise ValueError("Corrupt payload " + name)
            if name.endswith(".py") and name != "app/windows_brick.py":
                tree = ast.parse(data)
                for node in ast.walk(tree):
                    if (
                        isinstance(node, ast.Constant)
                        and isinstance(node.value, str)
                        and any(
                            part in node.value.lower()
                            for part in ("wsl.exe", "wslapi", "--distribution", "/bin/lintel", "drvfs")
                        )
                    ):
                        raise ValueError("Unexpected dependency " + name)
        runtime = list((HERE / "windows/lintel_windows").glob("*.py"))
        expected = {p.name for p in runtime} | {"codex.py", "__init__.py"}
        if {Path(key).name for key in manifest if key.startswith("app/lintel_windows/") and key.endswith(".py")} != expected:
            raise ValueError("Rebuild after adding or removing runtime modules")
        for p in runtime:
            if z.read("app/lintel_windows/" + p.name) != p.read_bytes().replace(b"\r\n", b"\n"):
                raise ValueError("Rebuild after changing " + p.name)
        for p in (HERE / "assets").iterdir():
            if z.read("assets/" + p.name) != p.read_bytes():
                raise ValueError(p.name)
        for key, source in SOURCES.items():
            if z.read(key) != source_bytes(source):
                raise ValueError("Rebuild after changing " + key)
        lock = json.loads((HERE / "native.json").read_bytes())
        for name, sha in lock["wheels"].items():
            if manifest["wheels/" + name] != sha:
                raise ValueError(name)
        info = json.loads(z.read("app/lintel_windows/release.json"))
        if (
            info["engine"] != manifest["app/windows_brick.py"]
            or info["version"] != lock["version"]
            or info["catalogue"] != shipped(windows=True).digest
            or json.loads(z.read("app/lintel_windows/directives.json")) != json.loads(json.dumps(original()))
        ):
            raise ValueError("Brick catalogue or version mismatch")
        print("Verified", len(manifest), "payload files and", len(shipped(windows=True).specs), "directives")


def check_installation(program, lab):
    profile = lab / "profile"
    profile.mkdir()
    cwd = lab / "work"
    cwd.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("LINTEL_")}
    env["LOCALAPPDATA"] = str(profile)
    env["PATH"] = str(Path(sys.executable).parent)
    env["LINTEL_NO_BROKER"] = "1"

    def call(*args, data=b"", settings=env):
        return subprocess.run(
            [program, "--local", *args],
            cwd=cwd,
            env=settings,
            input=data,
            capture_output=True,
            timeout=60,
            check=True,
        ).stdout.decode("utf8")

    def execute(text):
        return json.loads(call("--here", "execute", text))

    from procedure_checks import check_procedures
    check_procedures(program, cwd, env)
    status = json.loads(call("--status"))
    assert status["runtime"] == "windows-native"
    language = shipped(windows=True)
    assert status["catalogue"] == language.digest and status["directives"] == len(language.specs)
    assert set(status["unavailable"]) <= language.specs.keys()
    assert status["headless"] == len(language.specs) - len(set(status["unavailable"]))
    assert status["drives"][0]["source"] == "local"
    target = cwd / "orders.csv"
    target.write_bytes(b"price,units\n2,3\n10,4\n")
    assert execute("read orders.csv as csv then total price times units")["items"][0]["sum"] == 46
    change = execute("copy orders.csv to example.csv")["steps"][0]["change"]
    assert (cwd / "example.csv").read_bytes() == target.read_bytes()
    execute("undo change " + change)
    assert not (cwd / "example.csv").exists()
    with zipfile.ZipFile(cwd / "example.zip", "w") as out:
        out.writestr("folder/example", "passed")
    unpack = execute("unpack example.zip to result")
    assert (cwd / "result/folder/example").read_bytes() == b"passed"
    execute("undo change " + unpack["steps"][0]["change"])
    frames = call(
        "session", "--jsonl", data=b'{"op":"submit","id":"one","text":"tier"}\n{"op":"close","id":"end"}\n'
    )
    assert json.loads(frames.splitlines()[0])["kind"] == "ready"
    assert any(json.loads(row).get("cwd") == "1/" for row in frames.splitlines()[1:])
    sentinel = profile / "private.txt"
    sentinel.write_text("private", encoding="utf8")
    source = cwd / "probe.py"
    source.write_text(
        "import ctypes as c\nfrom pathlib import Path\n"
        "token=c.c_void_p()\nflag=c.c_uint()\nsize=c.c_uint()\n"
        "assert c.windll.advapi32.OpenProcessToken(c.c_void_p(-1),8,c.byref(token))\n"
        "assert c.windll.advapi32.GetTokenInformation(token,29,c.byref(flag),4,c.byref(size)) and flag.value==1\n"
        f"try: Path({str(sentinel)!r}).read_bytes()\n"
        "except PermissionError: pass\nelse: raise AssertionError('unexpected private access')\n"
        "Path('answer').write_text('42')\n",
        encoding="utf8",
    )
    prior = cwd / "prior.txt"
    prior.write_text("original")
    with source.open("a") as script:
        script.write("Path('prior.txt').unlink()\n")
    call("run probe.py")
    assert not prior.exists()
    assert (cwd / "answer").read_text() == "42"
    assert execute("list changes then take 1")["items"][0]["directive"] == "run"
    change = execute("list changes then take 1")["items"][0]["id"]
    execute("undo change " + change)
    assert prior.read_text() == "original" and not (cwd / "answer").exists()
    warm = dict(env)
    del warm["LINTEL_NO_BROKER"]
    try:
        for _ in range(2):
            assert json.loads(call("execute", "tier", settings=warm))["cwd"] == "1/"
    finally:
        subprocess.run([program, "--shutdown"], cwd=cwd, env=warm, check=True, timeout=10)
    print(
        "Passed isolated launch, tier mapping, typed pipeline, copy, archive, undo, JSONL, AppContainer and worker checks."
    )


def verify(installer):
    inspect(installer)
    with tempfile.TemporaryDirectory(prefix="Lintel-Lab-") as tmp:
        lab = Path(tmp)
        subprocess.run([sys.executable, "-I", installer, "--lab", lab], check=True, stdout=subprocess.DEVNULL)
        check_installation(lab / "bin/lintel.exe", lab)
        from procedure_checks import check_bundle
        check_bundle(installer, lab)
        subprocess.run([sys.executable, "-I", "-B", HERE / "procedure_display_checks.py",
                        lab / "app"], check=True, timeout=30)
        subprocess.run([sys.executable, "-I", "-B", HERE / "procedure_workflow_checks.py",
                        lab / "app"], check=True, timeout=65)


COMMANDS = {
    "copy": "copy a.txt to b.txt",
    "edit": "replace old with new in a.txt",
    "tree": "unpack a.zip to out",
}


def inject(app, operation, stop):
    sys.path[:0] = [str(app), str(app / "lib")]
    from lintel_windows import files, mcp, quick

    def cut(name):
        if name == stop:
            os._exit(83)

    original = files.WindowsSegment.__init__
    write = files.WindowsSegment.write_frame
    rename = files.rename_new
    verify = files.verify_tree

    def checked(*args):
        verify(*args)
        cut("members_closed")

    def renamed(handle, path):
        rename(handle, path)
        if path.name in ("out", "b.txt"):
            cut("renamed")

    def start(self, *args):
        original(self, *args)
        cut("intent")

    def append(self, phase, data):
        if phase == "committed":
            cut("published")
            if stop == "torn":
                self.output.write(data[: len(data) // 2])
                os._exit(83)
        write(self, phase, data)
        cut(phase)

    def run(self):
        if stop == "short_write":
            # Journal frames and staged files share the same low-level writer.
            # Simulate a full disk only while writing the new file contents.
            write_all = files.write_all

            def fail(stream, payload):
                if sys._getframe(1).f_code is not files.write_staged.__code__:
                    return write_all(stream, payload)
                stream.write(payload[:1])
                raise OSError(errno.ENOSPC, "simulated disk full")

            files.write_all = fail
            result = self.engine.run(COMMANDS[operation])
            assert result["code"] == "publish_failed", result
            return 0
        raise AssertionError(self.engine.run(COMMANDS[operation]))

    files.WindowsSegment.__init__ = start
    files.WindowsSegment.write_frame = append
    files.rename_new = renamed
    files.verify_tree = checked
    if operation in ("procedure", "fresh"):
        if operation == "fresh":
            import windows_brick as brick
            persist, progress = brick.persist, brick.progress

            def record(path, doc):
                persist(path, doc)
                if doc.get("directive") == "install package":
                    cut("intent" if doc["state"] == "pending" else doc["state"])

            def transition(log, number, entry):
                progress(log, number, entry)
                if entry["state"] == "committed":
                    cut(("created", "first_file", "published")[number])

            brick.persist, brick.progress = record, transition
        # The parent reviewed the sample's exact targets in this disposable profile.
        result = quick.execute(["--local", "--approve-plan=" + os.environ["LAB_PLAN_ID"],
                                "--file", "../examples/install.bpl", "out"], os.getcwd())
        raise AssertionError(("missed procedure interruption", stop, result))
    mcp.Session.run = run
    quick.execute(["--local", "--here", "session", "--jsonl"], os.getcwd())


def check_recovery(exe, operation, phase):
    with tempfile.TemporaryDirectory(prefix="Lintel-recovery-") as tier:
        profile = Path(tier)
        work = profile / "work"
        work.mkdir()
        (work / "a.txt").write_bytes(b"old")
        with zipfile.ZipFile(work / "a.zip", "w") as archive:
            for i in range(8):
                archive.writestr(f"sub/{i}", str(i))
        env = {k: v for k, v in os.environ.items() if not k.startswith("LINTEL_")}
        env.update(LOCALAPPDATA=tier, LINTEL_NO_BROKER="1")
        params = dict(cwd=work, env=env, timeout=30)
        app = exe.parents[1] / "app"
        if operation in ("procedure", "fresh"):
            import shutil
            if operation == "procedure":
                (work / "out").mkdir()
            shutil.copytree(app / "examples", profile / "examples")
            preview = subprocess.run([exe, "--local", "--plan", "--file", "../examples/install.bpl", "out"],
                                     capture_output=True, check=True, **params)
            env["LAB_PLAN_ID"] = re.search(rb"Review ID +([0-9a-f]{64})", preview.stderr)[1].decode()
        child = subprocess.run(
            [sys.executable, "-I", "-B", Path(__file__).resolve(), "check-recovery",
             "--child", app, operation, phase], **params
        )
        if child.returncode != (0 if phase == "short_write" else 83):
            raise AssertionError((operation, phase, child.returncode))

        def ask(text):
            result = subprocess.run(
                [exe, "--local", "--here", "execute", text], capture_output=True, **params
            )
            if result.returncode:
                raise AssertionError((operation, phase, result.stderr[:300], result.stdout[:700]))
            return json.loads(result.stdout)

        ask("recover changes")
        assert not ask("recover changes")["items"]
        (entry,) = ask("list changes")["items"]
        if phase == "committed":
            assert entry["state"] == "committed"
            if operation == "copy":
                assert (work / "b.txt").read_bytes() == b"old"
            elif operation in ("procedure", "fresh"):
                assert (work / "out/Welcome.txt").read_bytes() == (app / "examples/assets/Welcome.txt").read_bytes()
                assert (work / "out/.bpl-installed.json").is_file()
            elif operation == "tree":
                assert all((work / "out/sub" / str(i)).read_text() == str(i) for i in range(8))
            else:
                assert (work / "a.txt").read_bytes() == b"new"
            ask("undo change " + entry["id"])
        else:
            assert entry["state"] == "rolled_back"
        assert (work / "a.txt").read_bytes() == b"old"
        if operation == "procedure":
            (work / "out").rmdir()
        assert sorted(p.name for p in work.iterdir()) == ["a.txt", "a.zip"]
        assert not list(profile.rglob("C*.active"))
        print(operation, phase, "ok", flush=True)


def recovery(exe):
    for stage in ("intent", "created", "first_file", "published", "committed"):
        check_recovery(exe, "fresh", stage)
    for stage in ("intent", "prepared", "published", "torn", "committed"):
        check_recovery(exe, "procedure", stage)
    for op in COMMANDS:
        check_recovery(exe, op, "short_write")
        if op == "tree":
            check_recovery(exe, op, "members_closed")
        if op in ("copy", "tree"):
            check_recovery(exe, op, "renamed")
        for stage in ("intent", "owned", "prepared", "published", "torn", "committed"):
            if stage != "owned" or op == "tree":
                check_recovery(exe, op, stage)


def update(args):
    """Use the same guided setup as the packaged Windows installer."""
    import setup

    def prepare(selected):
        setup.progress(selected, "Building Lintel from this checkout")
        screen = sys.stdout
        with contextlib.redirect_stdout(selected.details):
            build(selected.cache, selected.output, selected.offline,
                  report=lambda message: print("         " + message, file=screen, flush=True))
        setup.progress(selected, "Verifying a disposable installation")
        with contextlib.redirect_stdout(selected.details):
            verify(selected.output)

    version = json.loads((HERE / "native.json").read_bytes())["version"]
    return setup.run_setup(args, version, prepare)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.color = False  # Also applies to the setup subcommands on Python 3.14.
    argv = sys.argv[1:]
    if not argv or (argv[0].startswith("-") and argv[0] not in ("-h", "--help")):
        argv.insert(0, "build")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (("build", "Build the installer (default)"),
                            ("update", "Install or update Lintel with a guided setup for this Windows user")):
        command = commands.add_parser(name, help=help_text, aliases=["install"] if name == "update" else [])
        command.add_argument("--cache", type=Path, default=ROOT / "environment/software/lintel/native-wheels")
        command.add_argument("--output", type=Path, default=INSTALLER)
        command.add_argument("--offline", action="store_true")
        if name == "update" and argv[0] in ("update", "install"):
            sys.path.insert(0, str(HERE))
            import setup
            setup.setup_options(command)
    for name, help_text in (("release", "Inspect the installer"), ("verify", "Check an isolated installation")):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--output", type=Path, default=INSTALLER, help="Installer archive to check")
    recovery_cmd = commands.add_parser("check-recovery", help="Exercise recovery in disposable profiles")
    target = recovery_cmd.add_mutually_exclusive_group(required=True)
    target.add_argument("--exe", type=Path, help="Isolated Lintel executable")
    target.add_argument("--child", nargs=3, help=argparse.SUPPRESS)

    args = parser.parse_args(argv)
    if args.command in ("verify", "check-recovery", "update", "install") and not __debug__:
        parser.error("Checks require assertions")
    if args.command == "build":
        build(args.cache, args.output, args.offline)
    elif args.command in ("update", "install"):
        try:
            raise SystemExit(update(args))
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            parser.exit(1, f"Update stopped - {exc}\n")
    elif args.command == "release":
        inspect(args.output)
    elif args.command == "verify":
        verify(args.output)
    elif args.child:
        inject(Path(args.child[0]), *args.child[1:])
    else:
        recovery(args.exe.resolve())


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if stream and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    main()
