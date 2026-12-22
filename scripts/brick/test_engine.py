import base64
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "source/build software"))
from brickcore.context import encode
from brickcore.protocol import Engine, events
from trials import TASKS, replay


class EngineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.engine = Engine(root=self.root)
        self.send = self.engine.run

    def ok(self, text=None, **kwargs):
        r = self.send(text, **kwargs)
        self.assertEqual(r["status"], "ok", r)
        return r

    def test_text(self):
        replay(self.send, skip=("31", "45"))

    def test_matched_text(self):
        replay(self.send, skip=("31", "45"), matched=True)

    def test_typed(self):
        self._typed(False)

    def test_matched_typed(self):
        self._typed(True)

    def _typed(self, matched):
        language = self.engine.ctx.language

        def send(text, **kw):
            return self.send(op="call", call={"steps": [s.typed() for s in language.parse(text)]}, **kw)

        replay(send, skip=("31", "45"), matched=matched)

    def test_grammar_replay(self):
        l = self.engine.ctx.language
        for task in TASKS:
            parsed = [s.typed() for s in l.parse(task["proposed"])]
            self.assertEqual([s.typed() for s in l.call({"steps": parsed})], parsed)

    def test_conditionals(self):
        for text in (
            'create good then create "bad',
            "create good then read nope from 9 to 1",
            "create good then bad",
            "create good then save text to me from input",
            "create good then read value undeclared",
            "create good then cancel request R1",
            "create good then read next page of R1",
        ):
            self.assertEqual(self.send(text)["status"], "failed", text)
            self.assertFalse((self.root / "good").exists())
        self.ok("check file good otherwise create good then write in ok good")
        self.assertEqual((self.root / "good").read_bytes(), b"ok\n")
        self.ok("check file good otherwise create exists then create yes")
        self.assertFalse((self.root / "exists").exists())
        self.assertTrue((self.root / "yes").exists())
        self.assertEqual(self.send("change tier missing then create no; create still")["status"], "failed")
        self.assertFalse((self.root / "no").exists())
        self.assertTrue((self.root / "still").exists())

    def test_pages(self):
        data = ("ü\n" * 5100).encode()
        (self.root / "bulk").write_bytes(data)
        page = self.ok("read bulk with numbers")
        rows = []
        while True:
            rows.extend(page["items"])
            self.assertLessEqual(len(page["items"]), 200)
            if page["complete"]:
                break
            page = self.ok(op="page", cursor=page["next"])
        self.assertEqual([x["line"] for x in rows], list(range(1, 5101)))
        cursor = self.ok("read bulk")["next"]
        (self.root / "bulk").write_bytes(b"new")
        self.assertEqual(self.send(op="page", cursor=cursor)["code"], "stale_cursor")
        (self.root / "huge").write_bytes(b"xy" * 51000)
        frames = list(events(self.ok("read huge")))
        self.assertTrue(all(len(encode(f)) <= 32768 for f in frames))
        self.assertEqual(
            json.loads(b"".join(base64.b64decode(f["base64"]) for f in frames[:-1]))["text"], "xy" * 51000
        )

    def test_transactions(self):
        self.ok("create tier project/lib with parents")
        a = self.root / "project/api.py"
        b = self.root / "project/lib/settings.py"
        a.write_bytes(b"port = 7001\r\n")
        b.write_bytes(b"port = 7001\nport = 7001\n")
        command = (
            'replace "port = 7001" with "port = 7002" in project matching "*.py" once per file as a preview'
        )
        r = self.send(command)
        self.assertEqual(r["code"], "match_count")
        self.assertEqual([x["matches"] for x in r["items"]], [1, 2])
        self.assertEqual(a.read_bytes(), b"port = 7001\r\n")
        b.write_bytes(b"port = 7001\n")
        plan = self.ok(command)["steps"][0]["plan"]
        b.write_bytes(b"other")
        self.assertEqual(self.send("apply plan " + plan)["code"], "stale_revision")
        b.write_bytes(b"port = 7001\n")
        plan = self.ok(command)["steps"][0]["plan"]
        real = os.replace

        def fail_second(old, new):
            if Path(new) == b:
                raise OSError("injected")
            real(old, new)

        with patch("os.replace", fail_second):
            r = self.send("apply plan " + plan)
        self.assertEqual(r["code"], "publish_failed", r)
        self.assertEqual(a.read_bytes(), b"port = 7001\r\n")
        plan = self.ok(command)["steps"][0]["plan"]
        change = self.ok("apply plan " + plan)["steps"][0]["change"]
        self.assertEqual(a.read_bytes(), b"port = 7002\r\n")
        self.ok("undo change " + change)
        self.assertEqual(a.read_bytes(), b"port = 7001\r\n")

    def test_retries(self):
        r = self.ok("write in line notes", key="attempt")
        copy = Engine(root=self.root).run("write in line notes", key="attempt")
        self.assertEqual(r["steps"], copy["steps"])
        self.assertTrue(copy["replayed"])
        self.assertEqual(self.send("write in wrong notes", key="attempt")["code"], "key_conflict")
        self.assertEqual((self.root / "notes").read_bytes(), b"line\n")
        receipt = Engine(root=self.root).run("show receipt for attempt")
        self.assertEqual(receipt["items"][0]["steps"], r["steps"])
        self.assertEqual(self.send("forget receipt for attempt")["status"], "needs_approval")
        self.assertEqual(self.ok("forget receipt for attempt permanently")["code"], "forgotten")
        self.assertEqual(self.send("show receipt for attempt")["code"], "unknown_key")

    def test_receipt_failure_does_not_hide_committed_write(self):
        from brickcore import journal

        save = journal.persist

        def fail(path, record):
            if record.get("phase") == "complete":
                raise OSError("full")
            save(path, record)

        with patch.object(journal, "persist", fail):
            reply = self.send("write in line notes", key="pending")
        self.assertEqual(reply["status"], "partial")
        self.assertEqual(reply["steps"][0]["code"], "committed")
        for command in ("show receipt for pending", "forget receipt for pending permanently"):
            self.assertEqual(self.send(command)["code"], "outcome_unknown")
        self.assertEqual(self.send("write in line notes", key="pending")["code"], "outcome_unknown")
        self.assertEqual((self.root / "notes").read_bytes(), b"line\n")

    def test_private_state_hidden_even_with_hidden_files(self):
        self.ok("write in line notes")
        (self.root / ".brick2-another").mkdir()
        self.assertEqual(self.send("read .brick2-another/file")["status"], "denied")
        self.assertEqual(self.send("create .brick2-another/file")["status"], "denied")
        self.assertFalse(self.ok("list tiers including hidden")["items"])

    def test_upload(self):
        raw = bytes(range(256))
        key = self.ok(op="upload", size=len(raw), sha256=hashlib.sha256(raw).hexdigest())["upload"]
        self.ok(op="chunk", index=0, upload=key, base64=base64.b64encode(raw).decode())
        self.ok(op="finish", upload=key)
        self.ok("save bytes to binary from input", upload=key)
        self.assertEqual((self.root / "binary").read_bytes(), raw)


if __name__ == "__main__":
    unittest.main()
