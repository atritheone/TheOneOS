import ast
import io
import json
import queue
import re
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from catalogue import BUILD, shipped

sys.path.insert(0, str(BUILD))
from brickcore.approvals import propose
from brickcore.context import Fault
from brickcore.protocol import Engine


class SessionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.shell = Engine(root=self.root, language=shipped())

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
