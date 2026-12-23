"""Exercise the installed Windows journal with abrupt exits in disposable profiles."""

import argparse
import errno
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

COMMANDS = {
    "copy": "copy a.txt to b.txt",
    "edit": "replace old with new in a.txt",
    "tree": "unpack a.zip to out",
}


def inject(app, operation, stop):
    sys.path[:0] = [str(app), str(app / "lib")]
    from lintel_windows import cli, files, session
    from lintel_windows import transactions as tr

    def cut(name):
        if name == stop:
            os._exit(83)

    original = tr.WindowsSegment.__init__
    write = tr.WindowsSegment.write_frame
    rename = tr.rename_new
    verify = tr.verify_tree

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
            def fail(stream, payload):
                stream.write(payload[:1])
                raise OSError(errno.ENOSPC, "simulated disk full")

            files.write_all = fail
            result = self.engine.run(COMMANDS[operation])
            assert result["code"] == "publish_failed", result
            return 0
        raise AssertionError(self.engine.run(COMMANDS[operation]))

    tr.WindowsSegment.__init__ = start
    tr.WindowsSegment.write_frame = append
    tr.rename_new = renamed
    tr.verify_tree = checked
    session.Session.run = run
    cli.execute(["--local", "--here", "session", "--jsonl"], os.getcwd())


def check(exe, operation, phase):
    with tempfile.TemporaryDirectory(prefix="Lintel-recovery-") as folder:
        profile = Path(folder)
        work = profile / "work"
        work.mkdir()
        (work / "a.txt").write_bytes(b"old")
        with zipfile.ZipFile(work / "a.zip", "w") as archive:
            for i in range(8):
                archive.writestr(f"sub/{i}", str(i))
        env = {k: v for k, v in os.environ.items() if not k.startswith("LINTEL_")}
        env.update(LOCALAPPDATA=folder, LINTEL_NO_BROKER="1")
        params = dict(cwd=work, env=env, timeout=30)
        app = exe.parents[1] / "app"
        child = subprocess.run(
            [sys.executable, "-I", "-B", Path(__file__).resolve(), "--child", app, operation, phase], **params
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
            elif operation == "tree":
                assert all((work / "out/sub" / str(i)).read_text() == str(i) for i in range(8))
            else:
                assert (work / "a.txt").read_bytes() == b"new"
            ask("undo change " + entry["id"])
        else:
            assert entry["state"] == "rolled_back"
        assert (work / "a.txt").read_bytes() == b"old"
        assert sorted(p.name for p in work.iterdir()) == ["a.txt", "a.zip"]
        assert not list(profile.rglob("C*.active"))
        print(operation, phase, "ok", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--exe", type=Path)
    parser.add_argument("--child", nargs=3)
    args = parser.parse_args()
    if not __debug__:
        raise ValueError("Checks require assertions")
    if args.child:
        inject(Path(args.child[0]), *args.child[1:])
    elif args.exe:
        for op in COMMANDS:
            check(args.exe.resolve(), op, "short_write")
            if op == "tree":
                check(args.exe.resolve(), op, "members_closed")
            if op in ("copy", "tree"):
                check(args.exe.resolve(), op, "renamed")
            for stage in ("intent", "owned", "prepared", "published", "torn", "committed"):
                if stage != "owned" or op == "tree":
                    check(args.exe.resolve(), op, stage)
    else:
        parser.error("Supply --exe pointing to an isolated native installation.")
