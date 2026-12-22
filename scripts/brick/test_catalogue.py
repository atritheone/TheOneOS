"""Cross-check aliases, examples, capabilities and both implementations of syntax."""

import re
import sys
import tempfile
import unittest

from catalogue import BUILD, ROOT, original, shipped

sys.path.insert(0, str(BUILD))
from brickcore.executor import available, validate
from brickcore.language import Fault
from brickcore.protocol import Engine


class CatalogueTests(unittest.TestCase):
    def setUp(self):
        self.lang = shipped()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.engine = Engine(root=temp.name, language=self.lang)

    def test_inventory(self):
        self.assertEqual(len(original()), 105)
        self.assertEqual(sum(len(s["aliases"]) for s in original()), 79)
        for spec in original():
            for name in [spec["name"], *spec["aliases"]]:
                self.assertEqual(self.lang.by_name[name].name, spec["name"])
        self.assertEqual(len(self.lang.specs), len(self.lang.by_id))

    def test_every_spelling(self):
        ctx = self.engine.ctx
        ctx.input = "input"
        for name, spec in self.lang.by_name.items():
            with self.subTest(name=name):
                schema = spec.describe()
                self.assertIn(name, self.lang.complete(name))
                self.assertTrue(schema["description"])
                self.assertTrue(schema["examples"])
                for sample in schema["examples"]:
                    steps = self.lang.parse(sample)
                    last = steps[-1]
                    self.assertIs(last.spec, spec)
                    prefix = sample[: last.span[0]]
                    suffix = sample[last.span[0] + len(last.spelling) :]
                    variant = self.lang.parse(prefix + name + suffix)
                    typed = [s.typed() for s in steps]
                    self.assertEqual([s.typed() for s in variant], typed)
                    self.assertEqual([s.typed() for s in self.lang.call({"steps": typed})], typed)
                    with self.assertRaises(Fault):
                        self.lang.call(
                            {"steps": [*typed[:-1], {**typed[-1], "args": {**last.args, "bad_slot": True}}]}
                        )
                    with self.assertRaises(Fault):
                        self.lang.parse(name + ' "unterminated')
                    for gui in (False, True):
                        ctx.gui = gui
                        expected = (
                            spec.effect != "remote"
                            and spec.family not in ("legacy", "native")
                            and (
                                gui
                                or (
                                    spec.headless
                                    and spec.effect != "gui"
                                    and name not in ("change master name", "change master password")
                                )
                            )
                        )
                        self.assertEqual(available(ctx, spec), expected)
                        if (
                            spec.effect == "remote"
                            or not gui
                            and (
                                not spec.headless
                                or spec.effect == "gui"
                                or spec.name in ("change master name", "change master password")
                            )
                        ):
                            with self.assertRaises(Fault):
                                validate(ctx, variant)
                        else:
                            validate(ctx, variant)

    def test_design_examples(self):
        manual = (ROOT / "docs/brick/directives.md").read_text("utf8")
        count = 0
        for block in re.findall(r"\x60{3}text\n(.*?)\x60{3}", manual, re.DOTALL):
            if block.startswith(("submission ", "recipe ")):
                continue
            for line in block.splitlines():
                with self.subTest(example=line):
                    self.lang.parse(line)
                    count += 1
        self.assertGreater(count, 100)

    def test_only_one_language(self):
        for text in ("use brick 1", "use brick 2", "using brick 2 create unsafe", "check compatibility tier"):
            with self.subTest(text=text):
                self.assertEqual(self.engine.run(text)["status"], "failed")
        self.assertFalse((self.engine.ctx.root / "unsafe").exists())
        self.assertIn("read log", self.lang.complete("tier then read lo"))
        self.assertIn("help read", self.lang.complete("help rea"))
        self.assertIn("with numbers", self.lang.complete('read "log" '))

    def test_legacy_argument_validation(self):
        for text in (
            "version 7",
            "set firewall broken",
            "set dns servers a b c",
            "add startup operation app side",
            "kill",
            "history many",
            "drive details zero",
        ):
            with self.subTest(text=text), self.assertRaises(Fault):
                self.lang.parse(text)


if __name__ == "__main__":
    unittest.main()
