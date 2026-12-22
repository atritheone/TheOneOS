"""Check the Brick/GODDESS handoff without a model, a VM or a live desktop."""

import ast
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from catalogue import BUILD, ROOT, shipped

sys.path.insert(0, str(BUILD))
from brickcore.protocol import Engine
from GODDESS import pilot


def functions(path, names, **values):
    tree = ast.parse(path.read_bytes())
    definitions = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    if {node.name for node in definitions} != set(names):
        raise AssertionError("Missing entry point in " + str(path))
    exec(compile(ast.Module(body=definitions, type_ignores=[]), str(path), "exec"), values)  # noqa: S102 - repository definitions only
    return SimpleNamespace(**{name: values[name] for name in names})


class PilotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.worker = functions(ROOT / "scripts/vm/goddess worker.py", ["validate"], pilot=pilot)
        cls.desktop = functions(
            BUILD / "brick/brick.py",
            ["goddesstier", "goddessinput"],
            os=SimpleNamespace(path=os.path, getcwd=lambda: str(cls.cwd), access=os.access, X_OK=os.X_OK),
            goddesslocation=lambda path: "1/" + Path(path).relative_to(cls.root).as_posix(),
        )

    def test_explicit_route(self):
        for text in (
            "ct back",
            "version",
            "read goddess",
            "goddessx",
            "Who are you?",
            "help goddess",
            "version; who are you?",
            'write in "a; b" x',
            "use brick 1",
            "using brick 2 version",
        ):
            with self.subTest(text=text):
                self.assertFalse(self.desktop.goddessinput(text))
        for text in ("goddess", "GODDESS What tier am I in?", "/approve", "/cancel"):
            self.assertTrue(self.desktop.goddessinput(text))

    def prediction(self, expected):
        state = self.desktop.goddesstier()
        self.assertEqual(state["outcome"], expected)
        request = {"run": "local", "id": "sample", "question": "What would ct back do?", "snapshot": state}
        self.worker.validate(request, "local", "sample")
        self.assertNotIn("1/", pilot.tier_reply(state, preview=True))
        return pilot.tier_reply(state, preview=True, include_paths=True)

    def test_literal_back_and_history_agree_across_components(self):
        with tempfile.TemporaryDirectory() as folder:
            type(self).root = root = Path(folder).resolve()
            type(self).cwd = root / "work"
            self.cwd.mkdir()
            shell = Engine(root=root, language=shipped())
            self.addCleanup(shell.shutdown)
            self.assertEqual(shell.run("change tier work")["status"], "ok")
            self.assertIn("return to previous tier", self.prediction("missing"))
            self.assertEqual(shell.run("ct back")["code"], "not_found")
            self.assertEqual(shell.run("tier")["cwd"], "1/work")
            (self.cwd / "back").mkdir()
            self.assertIn("1/work/back", self.prediction("child"))
            self.assertEqual(shell.run("ct back")["cwd"], "1/work/back")
            self.assertEqual(shell.run("return to previous tier")["cwd"], "1/work")

    def test_rejected_legacy_prediction(self):
        request = {"run": "local", "id": "sample", "question": "Where?", "snapshot": {"outcome": "previous"}}
        with self.assertRaisesRegex(ValueError, "tier snapshot"):
            self.worker.validate(request, "local", "sample")


if __name__ == "__main__":
    unittest.main()
