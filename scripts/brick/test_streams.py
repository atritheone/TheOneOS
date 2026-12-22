import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "source/build software"))
from brickcore.protocol import Engine


class StreamTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.send = Engine(root=temp.name).run

    def test_pull(self):
        (self.root / "log").write_bytes(b"no\nhit\nhit\n" + b"unused\n" * 120000)
        result = self.send('read "log" then where text is hit then keep text then take 2')
        self.assertEqual(result["items"], [{"text": "hit"}] * 2)
        self.assertEqual(result["bytes_read"], 11)
        self.assertEqual([x["rows"] for x in result["steps"]], [3, 2, 2, 2])
        self.assertFalse(result["steps"][0]["exhausted"])
        self.assertEqual(self.send('read "log" then count')["code"], "limit_exceeded")

    def test_stable_top(self):
        (self.root / "rows").write_bytes(b'{"n":2,"id":1}\n{"n":1,"id":2}\n{"n":2,"id":3}\n{"n":2,"id":4}\n')
        for direction, expected in [(" descending", [1, 3]), ("", [2, 1])]:
            r = self.send("read rows as records then sort by n" + direction + " then take 2 then keep id")
            self.assertEqual(r["items"], [{"id": i} for i in expected])
            self.assertEqual(r["steps"][1]["top"], 2)

    def test_late_row(self):
        (self.root / "bad").write_bytes(b'{"n":2}\n' * 250 + b'{"n":}\n')
        (self.root / "summary.txt").write_bytes(b"old")
        r = self.send("read bad as records then keep n then sum n then save as summary.txt replacing")
        self.assertEqual(r["code"], "invalid_json")
        self.assertEqual(r["steps"][0]["line"], 251)
        self.assertEqual([s["status"] for s in r["steps"]], ["failed", "skipped", "skipped", "skipped"])
        self.assertEqual((self.root / "summary.txt").read_bytes(), b"old")

    def test_quoted_values(self):
        (self.root / "rows").write_bytes(b'{"a.b":1,"state":"missing"}\n{"a.b":2,"state":null}\n{"a.b":3}\n')
        for condition, expected in [("is missing", [3]), ("is not missing", [1, 2])]:
            r = self.send("read rows as records then where state " + condition + ' then keep "a.b"')
            self.assertEqual(r["items"], [{"a.b": n} for n in expected], r)
        r = self.send("read first 1 from rows")
        self.assertIn("missing", r["items"][0]["text"])
        r = self.send('read rows as records then where state is "missing" then take 1 then keep "a.b"')
        self.assertEqual(r["items"], [{"a.b": 1}], r)

    def test_reject_duplicate_fields(self):
        self.assertEqual(self.send("list files then keep name and name")["code"], "invalid_field")

    def test_explicit_stream_type_wins_over_file_extension(self):
        raw = b"\x00\xffnot json\n"
        text = "\ufeffone\r\ntwo".encode()
        (self.root / "raw").write_bytes(raw)
        (self.root / "plain").write_bytes(text)
        self.assertEqual(self.send("read raw as bytes then save as raw.json")["status"], "ok")
        self.assertEqual((self.root / "raw.json").read_bytes(), raw)
        self.assertEqual(self.send("read plain as text then remember as exact")["status"], "ok")
        self.assertEqual(self.send("show value exact then save as plain.csv")["status"], "ok")
        self.assertEqual((self.root / "plain.csv").read_bytes(), text)
        self.assertEqual(self.send("show value exact then append to plain.csv")["status"], "ok")
        self.assertEqual((self.root / "plain.csv").read_bytes(), text * 2)

    def test_structured_append_and_conflict(self):
        (self.root / "counts").write_bytes(b'{"a":2,"b":3}\n')
        command = "read counts as records then append to "
        for ext, old, expected in (
            ("csv", b"b,a\n1,0", b"b,a\n1,0\n3,2\n"),
            ("json", b'[{"a":0}]', b'[{"a":0},{"a":2,"b":3}]\n'),
            ("jsonl", b'{"a":4}', b'{"a":4}\n{"a":2,"b":3}\n'),
        ):
            file = self.root / ("all." + ext)
            file.write_bytes(old)
            reply = self.send(command + file.name)
            self.assertEqual(reply["status"], "ok", reply)
            self.assertEqual(file.read_bytes(), expected)
        for ext, old, code in (
            ("json", b'{"a":0}', "array_required"),
            ("csv", b"a,c\n1,2\n", "inconsistent_fields"),
            ("jsonl", b"[12]\n", "record_required"),
        ):
            file = self.root / ("wrong." + ext)
            file.write_bytes(old)
            self.assertEqual(self.send(command + file.name)["code"], code)
            self.assertEqual(file.read_bytes(), old)


if __name__ == "__main__":
    unittest.main()
