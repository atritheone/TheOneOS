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
        lines = list(display_rows(self.engine.run("list files")))
        self.assertIn("1/DumpStack.log", lines)
        self.assertFalse(any("8192" in line for line in lines))
        self.assertEqual(list(display_rows(self.engine.run("list files then keep size"))), ["0", "8192"])
        self.assertIn("size 8192", " ".join(display_rows(self.engine.run("show details DumpStack.log"))))

    def test_back_remains_literal_and_delete_filters_out_tiers(self):
        root = self.engine.ctx.cwd
        (root / "work").mkdir()
        (root / "work/note.txt").touch()
        self.engine.run("ct work")
        self.assertEqual(self.engine.run("ct back")["code"], "not_found")
        (root / "work/back").mkdir()
        preview = self.engine.run("delete * as a preview")
        self.assertEqual(preview["status"], "ok", preview)
        self.assertEqual(
            [r["path"] for r in preview["items"] if r["action"] == "remove"], ["1/work/note.txt"]
        )
        self.assertEqual(self.engine.run("ct back")["cwd"], "1/work/back")

    def test_recursive_tiers_across_pages(self):
        root = self.engine.ctx.cwd
        self.engine.ctx.gui = True
        (root / "base/z/inner").mkdir(parents=True)
        (root / "base/B").mkdir()
        for name in ("a", "z/inner/test.txt", "z/alpha", "z/.secret", ".top"):
            (root / "base" / name).touch()
        for command in ("ots", "open tiers", "ets", "expose tiers"):
            hidden = command.startswith("e")
            reply = human_reply(self.engine, self.engine.run(command + " base", page_rows=2))
            expected = ["B", "z", "  inner", "    test.txt"]
            expected += ["  .secret", "  alpha", ".top", "a"] if hidden else ["  alpha", "a"]
            self.assertEqual(list(display_rows(reply)), expected)
            row = next(r for r in reply["items"] if r["name"] == "test.txt")
            self.assertEqual((row["path"], row["depth"]), ("1/base/z/inner/test.txt", 3))
            for ending in ("1 level", "1 levels", "0 levels"):
                reply = self.engine.run(command + " base up to " + ending)
                self.assertEqual(reply["status"], "ok", reply)
                top = [s for s in expected if not s.startswith(" ")]
                self.assertEqual(list(display_rows(reply)), top if ending.startswith("1") else [])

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
