import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "source/build software"))
from brickcore.approvals import quote
from brickcore.language import Fault, Language


class LanguageTests(unittest.TestCase):
    def setUp(self):
        self.language = Language()

    def parse(self, source):
        return self.language.parse(source)[0]

    def test_literal_heads_and_keywords(self):
        for source, name, path in [
            ('read "log"', "read", "log"),
            ('create "tier"', "create", "tier"),
            ('read "file with numbers"', "read", "file with numbers"),
            ('read "a""b.txt"', "read", 'a"b.txt'),
            ('create "notes then archive.txt"', "create", "notes then archive.txt"),
            ('read "  ü \\ "', "read", "  ü \\ "),
        ]:
            step = self.parse(source)
            self.assertEqual((step.name, step.args["path"]), (name, path))
        self.assertEqual(self.parse("read log 27").name, "read log")
        self.assertEqual(self.parse('run app.py "behind" behind').args["arguments"], ["behind"])
        self.assertFalse(self.parse('run app.py "behind"').args.get("behind"))
        self.assertEqual(self.parse('replace "all" with "any" in data').args["old"], "all")
        self.assertEqual(self.parse('write in "a; b" "c d"').args["text"], "a; b")
        self.assertFalse(self.parse('delete "*.txt"').args.get("wildcard"))
        self.assertTrue(self.parse("delete *.txt").args["wildcard"])

    def test_quoted_names_roundtrip_as_literal_data(self):
        # Repeat on every host without depending on a particular filesystem's
        # permitted names. Include English words with a second grammatical role.
        rng = random.Random(221226)
        parts = [
            "then",
            "otherwise",
            "also",
            "log",
            "tier",
            "behind",
            "with numbers",
            "create",
            "it",
            "by",
            "from",
            "and",
            "to",
            ";",
            " ",
            "\\",
            "'",
            '"',
            "?",
            "*",
            "[a]",
            "a|b",
            "&&",
            "\n",
            "\t",
            "é",
            "稿",
            "e\u0301",
            "🌿",
        ]
        names = parts + ["".join(rng.choices(parts, k=rng.randint(2, 12))) for _ in range(256)]
        for name in names:
            with self.subTest(name=name):
                literal = quote(name)
                steps = self.language.parse(f"read {literal} also hash {literal}")
                call = {"steps": [s.typed() for s in steps]}
                rebuilt = self.language.call(call)
                self.assertEqual([s.link for s in rebuilt], ["start", "also"])
                self.assertEqual([s.name for s in rebuilt], ["read", "hash"])
                self.assertEqual([s.args for s in rebuilt], [{"path": name}] * 2)

    def test_reject_before_effect(self):
        for source in [
            'create "broken',
            "create a && create b",
            "read app from 9 to 2",
            "read app then destroy it",
            "create a then",
            "then create a",
            "create a then get field",
            "read foo from 0 to 2",
            "create x then unknown",
            "copy a to b to c",
            "run x front behind",
            "create x if missing if missing",
            "read x with numbers with numbers",
            "read x from 2 to nope",
            "take 2",
        ]:
            with self.subTest(source=source), self.assertRaises(Fault):
                self.language.parse(source)

    def test_calls(self):
        step = self.language.call({"id": "files.read", "args": {"path": "log", "from": 1, "to": 2}})[0]
        self.assertEqual(step.name, "read")
        self.assertEqual(step.args["path"], "log")
        for arguments in [{"path": "x", "from": True, "to": 4}, {"path": ""}, {"path": "x", "bogus": True}]:
            with self.assertRaises(Fault):
                self.language.call({"id": "files.read", "args": arguments})

    def test_completion_respects_grammar(self):
        complete = self.language.complete
        self.assertEqual(complete("create test.txt if missing "), ["as a preview"])
        self.assertEqual(complete("run app.py behind "), [])
        self.assertEqual(complete("read x as bytes "), [])
        self.assertEqual(complete("read x with "), ["with numbers"])
        self.assertNotIn("with numbers", complete("read x with numbers "))
        self.assertNotIn("as a table", complete("read x from 1 to 2 "))
        self.assertNotIn("from <from> to <to>", complete("read first 3 from log.txt "))
        for text in (
            "read a as a table with numbers",
            "read a from 1 to 3 as a table",
            "run recipe test behind as a preview",
        ):
            with self.subTest(text=text), self.assertRaises(Fault):
                self.language.parse(text)


if __name__ == "__main__":
    unittest.main()
