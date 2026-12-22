"""Check the interactive guide against the actual Brick parser catalogue."""

import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "source/build software"))
from brickcore.entry import display_rows, help_lines, human_reply, render
from brickcore.guide import BRIEF, brief
from brickcore.protocol import Engine
from catalogue import shipped


class HelpTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.engine = Engine(root=Path(root.name), language=shipped())

    def test_help_includes_all_names_aliases_and_descriptions(self):
        reply = self.engine.run("help")
        self.assertEqual(reply["code"], "categories")
        self.assertEqual(sum(row["directives"] for row in reply["items"]), 235)
        output = list(help_lines(self.engine.ctx, reply, 100))
        lines = [line for line, _ in output]
        self.assertEqual(lines[:4], ["> available directives", "", "tiers", ""])
        self.assertTrue(output[2][1])
        self.assertRegex(lines[4], r"^directive  +aliases  +description$")
        self.assertNotIn("* unavailable here", lines)
        self.assertFalse(set(BRIEF) - set(self.engine.ctx.language.specs))
        for spec in self.engine.ctx.language.specs.values():
            with self.subTest(name=spec.name):
                self.assertTrue(brief(spec))
                pattern = "^" + re.escape(spec.name) + r"  +" + re.escape(", ".join(spec.aliases))
                pattern += r"  +" + re.escape(brief(spec)) + r"(?: \(unavailable here\))?$"
                self.assertEqual(sum(bool(re.match(pattern, line)) for line in lines), 1)

    def test_narrow_output_and_help_for_an_alias(self):
        for width in (24, 40, 58, 80, 120):
            for request in ("help", "help ct", "help tiers", "help run"):
                reply = self.engine.run(request)
                output = list(help_lines(self.engine.ctx, reply, width))
                self.assertTrue(all(len(text) <= width for text, _ in output), request)
        messages = []
        host = SimpleNamespace(guiprint=lambda text, **_: messages.append(text))
        render(host, self.engine.run("help ct"), context=self.engine.ctx)
        self.assertEqual(messages[0], "change tier  (ct)")
        self.assertIn("change tier <path>", messages)
        self.assertIn("Examples", messages)

    def test_single_tier_shows_names_but_retains_paths_and_sizes_for_queries(self):
        root = self.engine.ctx.cwd
        (root / "DumpStack.log").write_bytes(b"x" * 8192)
        (root / "folder").mkdir()
        (root / "Zebra").mkdir()
        (root / ".hidden").write_text("hidden")
        (root / "alpha").touch()
        names = ["folder", "Zebra", "alpha", "DumpStack.log"]
        for directive in ("open tier", "ot", "expose tier", "et"):
            reply = self.engine.run(directive)
            expected = names[:2] + [".hidden"] + names[2:] if directive.startswith("e") else names
            self.assertEqual(list(display_rows(reply)), expected)
            row = next(item for item in reply["items"] if item["name"] == "DumpStack.log")
            self.assertEqual((row["path"], row["size"]), ("1/DumpStack.log", 8192))
        for directive in ("open tiers", "list files"):
            with self.subTest(directive=directive):
                reply = self.engine.run(directive)
                lines = list(display_rows(reply))
                self.assertIn("1/DumpStack.log", lines)
                self.assertFalse(any("8192" in line for line in lines))
                if directive != "list files":
                    self.assertIn("1/folder/", lines)
                row = next(item for item in reply["items"] if item["name"] == "DumpStack.log")
                self.assertEqual(row["size"], 8192)
        self.assertEqual(list(display_rows(self.engine.run("list files then keep size"))), ["0", "8192"])
        self.assertIn("size 8192", " ".join(display_rows(self.engine.run("show details DumpStack.log"))))

    def test_tier_grouping_spans_pages_and_empty_tiers_are_quiet(self):
        root = self.engine.ctx.cwd
        self.engine.ctx.gui = True
        messages = []
        host = SimpleNamespace(guiprint=lambda text, **_: messages.append(text))
        (root / "empty").mkdir()
        render(host, self.engine.run("ot empty"))
        self.assertEqual(messages, [])
        for name in ("a_file", "b_file", "c_file"):
            (root / name).touch()
        reply = self.engine.run("ot", page_rows=2)
        self.assertTrue(reply["next"])
        all_rows = human_reply(self.engine, reply)
        self.assertIsNone(all_rows["next"])
        self.assertEqual(list(display_rows(all_rows)), ["empty", "a_file", "b_file", "c_file"])

    def test_category_filter_and_ordinary_data(self):
        reply = self.engine.run("help tiers")
        lines = [s for s, _ in help_lines(self.engine.ctx, reply, 80)]
        self.assertIn("tiers", lines)
        self.assertNotIn("operations", lines)
        self.assertTrue(any(re.match(r"^change tier +ct +change to another tier$", s) for s in lines))
        messages = []
        host = SimpleNamespace(guiprint=lambda text, **_: messages.append(text))
        render(host, self.engine.run("tier"), context=self.engine.ctx)
        self.assertEqual(messages, ["1/"])
