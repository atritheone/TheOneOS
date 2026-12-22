import ast
import base64
import io
import json
import os
import queue
import re
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from catalogue import BUILD, shipped

sys.path.insert(0, str(BUILD))
from brickcore.approvals import propose
from brickcore.context import Fault
from brickcore.entry import dispatch
from brickcore.protocol import Engine
from client import assemble


class SessionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.shell = Engine(root=self.root, language=shipped())

    def test_follow_log_emits_before_exit_and_pages_without_replay(self):
        job = {
            "id": "J1",
            "name": "demo.py",
            "pid": 42,
            "order": "%1",
            "state": "running",
            "exit": None,
            "dropped": {"stdout": 0, "stderr": 0},
            "stdout_bytes": 3,
            "stderr_bytes": 0,
        }
        self.shell.ctx.jobs["J1"] = job
        output = io.StringIO()
        offsets = []
        before_exit = []
        chunks = iter([b"first\n\xe2", b"\x82\xac\n"])
        data = bytearray(b"old")

        def request(ctx, method, **args):
            if method == "get" and "wait_ms" in args:
                block = next(chunks, None)
                if block is None:
                    before_exit.extend(json.loads(s)["kind"] for s in output.getvalue().splitlines())
                    job.update(state="exited", exit=0)
                else:
                    data.extend(block)
                    job["stdout_bytes"] = len(data)
            if method == "log":
                offsets.append(args["offset"])
                return {"job": job, "data": base64.b64encode(data[args["offset"] :])}
            return {"job": job}

        with patch("brickcore.jobs.request", request):
            dispatch(
                SimpleNamespace(output=output),
                self.shell,
                {"v": 2, "op": "submit", "id": "tail", "text": "follow log 42", "page_rows": 1},
            )
        frames = iter(map(json.loads, output.getvalue().splitlines()))
        reply = assemble("tail", lambda: next(frames))
        self.assertEqual(before_exit, ["started", "items"])
        self.assertEqual(offsets, [3, 10])
        self.assertEqual(reply["items"], [{"stream": "stdout", "text": "first\n"}])
        more = self.shell.run(op="page", cursor=reply["next"])
        self.assertEqual(more["items"], [{"stream": "stdout", "text": "€\n"}])
        self.assertIsNone(more["next"])

    def test_native_follow_reads_only_new_bytes_and_obeys_stop(self):
        path = BUILD / "brick/brick.py"
        nodes = [
            node
            for node in ast.parse(path.read_bytes()).body
            if isinstance(node, ast.FunctionDef) and node.name in ("followlog", "followstop", "logtail")
        ]
        log = self.root / "desktop.log"
        log.write_bytes(b"old\n")
        lines = []
        keys = iter([[], [], ["\x13"]])

        def poll(timeout_ms):
            if log.stat().st_size == 4:
                with log.open("ab") as handle:
                    handle.write(b"new\n")
            return next(keys)

        scope = {
            "os": os,
            "time": time,
            "STOPKEY": "\x13",
            "pollchars": poll,
            "renderframe": lambda _: None,
            "guiprint": lambda line, **kw: lines.append(line),
            "TEXTCOLOUR": "white",
            "singleoperation": lambda args: ("42", {"log": str(log)}),
            "procalive": lambda pid: True,
        }
        handlers = compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec")
        exec(handlers, scope)  # noqa: S102 - only the three local, shipped handler definitions above
        self.assertEqual(scope["followlog"](["42"]), 0)
        self.assertEqual(lines[1:], ["new"])

    def test_approval(self):
        text = 'create bad then "stop"; clear'
        action = propose(self.shell, "write in", [text, "log"])
        self.assertFalse((self.root / "log").exists())
        self.assertNotIn(action.plan.id, self.shell.ctx.plans)
        self.assertEqual(action.approve(self.shell)["status"], "ok")
        self.assertEqual((self.root / "log").read_bytes(), (text + "\n").encode())
        self.assertFalse((self.root / "bad").exists())
        with self.assertRaisesRegex(Fault, "stale approval"):
            action.approve(self.shell)
        read = propose(self.shell, "read", ["log"])
        self.assertEqual(read.approve(self.shell)["items"][0]["text"], text)
        again = propose(self.shell, "write in", ["text", "log"])
        (self.root / "log").write_bytes(b"new")
        self.assertEqual(again.approve(self.shell)["code"], "stale_revision")
        self.assertEqual((self.root / "log").read_bytes(), b"new")
        for name, args in [
            ("run", ["app.py"]),
            ("destroy", ["log"]),
            ("install python module", ["example"]),
            ("apply plan", [action.plan.id]),
            ("set environment", ["PATH", "to", "other"]),
            ("read", ["log", "1"]),
            ("exit", []),
        ]:
            with self.subTest(name=name), self.assertRaises(Fault):
                propose(self.shell, name, args)

    def test_input_thread_control(self):
        target = {"v": 2, "op": "submit", "text": "watch . for changes for 8 seconds", "id": "active"}
        control = {"v": 2, "op": "cancel", "id": "next", "target": "active"}
        started = threading.Event()
        answers = []

        def launch():
            answers.append(self.shell.request(target, on_start=started.set))

        thread = threading.Thread(target=launch)
        thread.start()
        self.assertTrue(started.wait(timeout=3))
        for extra in [{"target": "other"}, {"id": "active"}, {"id": "bad id"}, {"other": False}]:
            self.assertFalse(self.shell.interrupt({**control, **extra}))
        self.assertTrue(self.shell.interrupt(control))
        thread.join(timeout=2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(answers[0]["status"], "cancelled")
        self.assertEqual(self.shell.request(control)["code"], "interrupt_requested")
        self.assertEqual(self.shell.request(control)["code"], "duplicate_id")
        self.assertEqual(self.shell.request({**control, "id": "last"})["code"], "not_running")
        self.assertEqual(self.shell.run("tier")["status"], "ok")

    def test_jsonl(self):
        path = BUILD / "brick/brick.py"
        node = next(
            n
            for n in ast.parse(path.read_bytes()).body
            if isinstance(n, ast.ClassDef) and n.name == "BrickSession"
        )
        scope = {
            "json": json,
            "re": re,
            "queue": queue,
            "BRICKENGINE": self.shell,
            "brickengine": lambda: self.shell,
            "cancelgoddess": lambda: None,
        }
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), "exec"), scope)  # noqa: S102 - repository class only
        raw = [
            b'{"op":"submit","text":"tier","id":"direct"}',
            b'{"op":"hello","v":2,"id":"hello"}',
            b'{"op":"submit","v":2,"id":"bad","text":"\\ud800"}',
            b'{"v":2,"id":"test","op":"submit","text":"tier","text":"create duplicate"}',
            b'{"v":2,"op":"submit","id":NaN}',
            b'{"v":2,"op":"submit","id":1e900}',
            b'{"v":1,"id":"downgrade","op":"submit","text":"create unsafe"}',
            b'{"v":2,"id":"good","op":"submit","text":"tier"}',
        ]
        output = io.StringIO()
        session = scope["BrickSession"](io.BytesIO(b"\n".join(raw) + b"\n"), output)
        session.stopping = threading.Event()
        session.read()
        while not isinstance(frame := session.incoming.get_nowait(), EOFError):
            session.dispatch(frame)
        frames = list(map(json.loads, output.getvalue().splitlines()))
        self.assertEqual(next(r["status"] for r in frames if r["terminal"] and r["id"] == "direct"), "ok")
        self.assertTrue(all(r["v"] == 2 for r in frames))
        self.assertEqual(
            [r["code"] for r in frames if r["terminal"]][1:-1],
            ["ready"] + ["invalid_json"] * 4 + ["version_mismatch"],
        )
        self.assertFalse((self.root / "unsafe").exists())
        self.assertEqual(frames[-1]["status"], "ok")
        self.assertFalse((self.root / "duplicate").exists())


if __name__ == "__main__":
    unittest.main()
