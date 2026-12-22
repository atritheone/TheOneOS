"""Safety and fidelity checks for ambiguous speech, line edits and typed data."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "source/build software"))
from brickcore.protocol import Engine


class IntegrityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.engine = Engine(root=self.root)
        self.send = self.engine.run

    def put(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return path

    def ok(self, text=None, **options):
        result = self.send(text, **options)
        self.assertEqual(result["status"], "ok", result)
        return result

    def test_incomplete_connector_never_starts_a_chain(self):
        source = self.put("note", b"original")
        for text in (
            "move note to",
            "copy note to",
            "rename note to",
            "rename tier note to",
            "copy tier to note",
            "move to note",
            "compare note with",
            "write x to",
            "copy note to new as a previe",
            "delete note as a previe",
            "copy note to new if",
            "move note to new to",
            "save text to new replacing from input",
            "replace x with y in note expecting one match",
            "read first 3 from note from 1 to",
            "read note then save as new as preview",
            "read note then append to new as a",
        ):
            with self.subTest(text=text):
                frame = self.send("create before then " + text, input="hello")
                self.assertEqual(frame["status"], "failed", frame)
                self.assertEqual(frame["steps"], [], frame)
                self.assertEqual([p.name for p in self.root.iterdir()], ["note"])
                self.assertEqual(source.read_bytes(), b"original")

    def test_connectors_as_literals_and_legacy_pairs(self):
        self.put("two words", b"contents")
        self.ok('move two words to "to"')
        self.ok('copy "to" to "new as a previe"')
        self.ok('rename "to" "if"')
        self.put("toffee", b"toffee")
        self.ok("copy toffee sticky")
        self.assertEqual((self.root / "if").read_bytes(), b"contents")
        self.assertEqual((self.root / "new as a previe").read_bytes(), b"contents")
        self.assertEqual((self.root / "sticky").read_bytes(), b"toffee")
        self.ok('write "hello" to "x as y" and "z to" as lines')
        self.assertEqual((self.root / "z to").read_bytes(), b"hello\n")

    def test_copy_numbered_siblings_and_complete_names(self):
        for source in ("test.txt", "my notes.txt", "my other notes.txt", ".config", "a.tar.gz"):
            path = self.put(source, b"source")
            for suffix in ("", " 2"):
                target = self.root / (path.stem + " - copy" + suffix + path.suffix)
                preview = self.ok("copy " + source + " as a preview")
                self.assertFalse(target.exists())
                self.assertEqual(preview["items"][0]["path"], "1/" + target.name)
                self.ok("copy " + source)
                self.assertEqual(target.read_bytes(), b"source")
        self.put("my", b"short")
        self.ok("copy my notes.txt")
        self.assertFalse((self.root / "notes.txt").exists())
        self.assertEqual((self.root / "my notes - copy 3.txt").read_bytes(), b"source")
        self.ok("copy my to notes.txt")
        self.assertEqual((self.root / "notes.txt").read_bytes(), b"short")
        self.assertEqual(self.send('copy "my" "notes.txt"')["code"], "already_exists")
        self.assertEqual(self.send("copy my to notes.txt")["code"], "already_exists")

    def test_search_aliases_and_syntax_discovery(self):
        (self.root / "nested").mkdir()
        self.put("nested/good.py", b"x = 1")
        self.put("nested/bad.PY", b"x =")
        self.put(".hidden.py", b"x =")
        for mode, pattern in (("files", "*.py"), ("names", "good"), ("tiers", "nested")):
            query = f" {mode} {pattern} in ."
            full = self.ok("search" + query)
            self.assertTrue(full["items"])
            self.assertEqual(self.ok("s" + query)["items"], full["items"])
        names = {r["name"] for r in self.ok("s files *.py in .")["items"]}
        self.assertEqual(names, {"good.py", "bad.PY"})
        result = self.send("check syntax .")
        self.assertEqual(result["status"], "failed")
        self.assertEqual([r["path"] for r in result["items"]], ["1/nested/bad.PY"])
        self.engine.ctx.revealed = True
        names = {r["name"] for r in self.ok("s files *.py in .")["items"]}
        self.assertEqual(names, {"good.py", "bad.PY", ".hidden.py"})
        result = self.send("check syntax .")
        self.assertEqual(result["steps"][0]["checked"], 3)
        self.assertEqual(result["steps"][0]["failures"], 2)

    def test_unequal_comparisons_keep_differences_and_stop_then(self):
        self.put("a", b"before")
        self.put("b", b"after")
        reply = self.send("compare a b")
        self.assertEqual((reply["status"], reply["code"]), ("failed", "different"))
        self.assertIn("-before", reply["items"][0]["diff"])
        self.assertFalse(reply["steps"][0]["equal"])
        self.send("compare a with b then create incorrect")
        self.assertFalse((self.root / "incorrect").exists())
        self.ok("compare a with b otherwise create correct")
        self.assertTrue((self.root / "correct").exists())
        self.assertEqual(self.ok("compare a a")["code"], "equal")

    def test_incomplete_exec_modifiers(self):
        for text in ("run x in", "run x up to 1", "run x saving output to", "run x behind extra"):
            with self.subTest(text=text):
                result = self.send("create marker then " + text)
                self.assertEqual(result["code"], "invalid_arguments")
                self.assertEqual(result["steps"], [])
                self.assertFalse((self.root / "marker").exists())
        literal = self.engine.ctx.language.parse('run x "in" "up" "behind" behind')[0]
        self.assertTrue(literal.args["behind"])
        self.assertEqual(literal.args["arguments"], ["in", "up", "behind"])

    def test_wildcards_in_older_positional_forms(self):
        self.put("a.log", b"a")
        self.put("b.log", b"b")
        (self.root / "archive").mkdir()
        self.assertEqual(self.send("copy *.log")["code"], "destination_tier_required")
        self.assertEqual(self.send("copy one two three")["code"], "not_found")
        self.ok("copy *.log archive")
        self.assertEqual((self.root / "archive/a.log").read_bytes(), b"a")
        self.assertEqual((self.root / "archive/b.log").read_bytes(), b"b")
        lang = self.engine.ctx.language
        for text in ("copy *.log", "copy *.log archive", "move *.log to archive"):
            call = lang.parse(text)[0].typed()
            self.assertTrue(call["args"]["wildcard"])
            self.assertEqual(lang.call(call)[0].typed(), call)
            self.assertNotIn("wildcard", lang.parse(text.replace("*.log", '"*.log"'))[0].args)

    def test_first_preview_has_no_journal_effect(self):
        self.put("x.log", b"ok")
        (self.root / "archive").mkdir()
        preview = self.ok("copy *.log to archive as a preview")
        self.assertFalse(self.engine.ctx.state.exists())
        self.ok("apply plan " + preview["steps"][0]["plan"])
        self.assertEqual((self.root / "archive/x.log").read_bytes(), b"ok")

    def test_foreign_file_at_journal_creation_is_a_real_change(self):
        from unittest.mock import patch

        from brickcore import journal

        self.put("x.log", b"ok")
        (self.root / "archive").mkdir()
        preview = self.ok("copy *.log to archive as a preview")
        make = journal.state_dir

        def foreign_file(ctx):
            folder = make(ctx)
            self.put("added.log", b"new")
            return folder

        with patch.object(journal, "state_dir", foreign_file):
            reply = self.send("apply plan " + preview["steps"][0]["plan"])
        self.assertEqual(reply["code"], "stale_revision")
        self.assertEqual(list((self.root / "archive").iterdir()), [])

    def test_independent_read_groups(self):
        from brickcore.entry import display_rows

        self.put("app.log", b"FAIL a\nok\nFAIL b\n")
        command = "read last 2 from app.log with numbers also search FAIL in app.log also hash app.log"
        lang = self.engine.ctx.language
        steps = [step.typed() for step in lang.parse(command)]
        self.assertEqual([s["link"] for s in steps], ["start", "also", "also"])
        reply = self.ok(command)
        structured = self.ok(op="call", call={"steps": steps})
        self.assertEqual(reply["items"], structured["items"])
        self.assertEqual(reply["groups"], structured["groups"])
        self.assertEqual(reply["schema"], "collection.v1")
        self.assertEqual([s["step"] for s in reply["steps"]], [1, 2, 3])
        self.assertEqual(
            [(g["offset"], g["rows"], g["schema"]) for g in reply["groups"]],
            [(0, 2, "line.v1"), (2, 2, "match.v1"), (4, 1, "digest.v1")],
        )
        self.assertEqual([row["line"] for row in reply["items"][:4]], [2, 3, 1, 3])
        screen = list(display_rows(reply))
        self.assertIn("2  ok", screen)
        self.assertIn("  > FAIL a", screen)
        self.assertIn("> hash", screen)
        page = self.ok(command, page_rows=3)
        self.assertFalse(page["complete"])
        last = self.ok(op="page", cursor=page["next"])
        self.assertEqual(page["items"] + last["items"], reply["items"])
        self.assertEqual(last["groups"], reply["groups"])
        self.assertNotIn("> read", list(display_rows(last)))
        self.assertIn("  > FAIL b", list(display_rows(last)))
        self.assertIn("also", self.ok(op="hello")["links"])
        self.assertIn("hash", lang.complete("read app.log also ha"))

    def test_independent_reads_protect_every_source(self):
        old = self.put("a", b"original\n")
        self.put("b", b"two\nthree\n")
        page = self.ok("read a also read b", page_rows=1)
        old.write_bytes(b"edited\n")
        self.assertEqual(self.send(op="page", cursor=page["next"])["code"], "stale_cursor")
        self.put("also", b"word\n")
        reply = self.ok('read "also" then keep text also search nowhere in a also read b then count')
        self.assertEqual(reply["items"], [{"text": "word"}, {"count": 2}])
        self.assertEqual(
            [(g["first_step"], g["last_step"], g["rows"]) for g in reply["groups"]],
            [(1, 2, 1), (3, 3, 0), (4, 5, 1)],
        )
        answer = self.send("read missing then count also read b then count")
        self.assertEqual(answer["code"], "not_found")
        self.assertEqual([g["status"] for g in answer["groups"]], ["failed", "ok"])
        self.assertEqual(answer["items"], [{"count": 2}])

    def test_also_is_read_only_in_both_interfaces(self):
        for text in (
            "create new also tier",
            "tier also create new",
            "tier also tier then save as new",
            "tier also change tier new",
            "tier also run app.py",
            "tier also count",
            "tier also tier otherwise tier",
            "tier; tier also tier",
            "tier also",
        ):
            with self.subTest(text=text):
                result = self.send(text)
                self.assertEqual(result["status"], "failed", result)
                self.assertEqual(result["steps"], [], result)
        call = {
            "steps": [{"id": "files.create", "args": {"path": "new"}}, {"id": "files.tier", "link": "also"}]
        }
        self.assertEqual(self.send(op="call", call=call)["code"], "independent_reads_only")
        self.assertFalse((self.root / "new").exists())

    def test_integer_boolean_json_identity(self):
        self.put("x.json", b'{"key":[true,{"n":0}]}')
        for value in (b'{"key":[1,{"n":0}]}', b'{"key":[true,{"n":false}]}'):
            self.put("y.json", value)
            result = self.send("compare x.json with y.json as json")
            self.assertEqual((result["status"], result["code"]), ("failed", "different"))
        self.put("y.json", b'{"key":[true,{"n":0.00}]}')
        self.assertEqual(self.ok("compare x.json with y.json as json")["code"], "equal")

    def test_exact_large_value_comparisons(self):
        n = "1234567890123456789012345678912345"
        self.put("values.json", ('[{"v":' + n + "}]").encode())
        for operator, count in (("is", 1), ("exceeds", 0), ("is below", 0)):
            r = self.ok("read values.json as json then where v " + operator + " " + n + " then count")
            self.assertEqual(r["items"], [{"count": count}])

    def test_generated_field_collisions(self):
        self.put("values.json", b'[{"count":"green","items":3,"number":2}]')
        for op in ("count by count", "group by count", "group by items", "number lines"):
            with self.subTest(op=op):
                reply = self.send("read values.json as json then " + op + " then save as bad.json")
                self.assertEqual(reply["code"], "duplicate_field", reply)
                self.assertFalse((self.root / "bad.json").exists())
        r = self.ok("read values.json as json then rename field count to category then count by category")
        self.assertEqual(r["items"], [{"category": "green", "count": 1}])

    def test_read_each_preserves_exact_bytes_and_text(self):
        (self.root / "parts").mkdir()
        for fmt, raw in (("bytes", b"\x00\xff\x01"), ("text", "naïve\r\n".encode())):
            self.put("parts/01", raw)
            self.put("parts/02", b"end")
            self.ok(f"list files in parts then read each as {fmt} then save as all-{fmt}.json")
            self.assertEqual((self.root / ("all-" + fmt + ".json")).read_bytes(), raw + b"end")

    def test_line_edit_matches_read(self):
        raw = "\ufefffirst\r\nabc\u2028def\r\nz\rlast".encode()
        path = self.put("note", raw)
        lines = self.ok("read note with numbers")["items"]
        self.assertEqual([r["text"] for r in lines], ["first", "abc\u2028def", "z\rlast"])
        self.ok("remove lines 2 to 2 from note")
        self.assertEqual(path.read_bytes(), "\ufefffirst\r\nz\rlast".encode())
        self.assertEqual(self.send("remove lines 3 to 3 from note")["code"], "invalid_range")


if __name__ == "__main__":
    unittest.main()
