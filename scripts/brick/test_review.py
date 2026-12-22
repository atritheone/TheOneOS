import hashlib
import unittest

from client import BrickError, ProtocolError
from review import ClarificationRequired, OutsideRequest, Transfer
from test_client import pipes


class ReviewTests(unittest.TestCase):
    def test_reject_before_preview(self):
        with self.assertRaises(ClarificationRequired):
            Transfer("1/", "files.copy", "cedar.log", "")
        request = Transfer("1/", "files.copy", "cedar.log", "spare.log")
        self.assertEqual(request.schema()["enum"], [request.call(), "ASK"])
        with self.assertRaises(ClarificationRequired):
            request.preview(None, "ASK")
        for proposal in (
            {"id": "files.copy", "args": {"source": "cedar.log", "destination": "backup.log"}},
            {"id": "files.move", "args": {"source": "cedar.log", "destination": "spare.log"}},
            {**request.call(), "link": "then"},
            {"id": "files.copy", "args": {**request.call()["args"], "wildcard": True}},
            {"steps": [request.call()]},
        ):
            with self.subTest(proposal=proposal), self.assertRaises(OutsideRequest):
                request.preview(None, proposal)
        for bad in (".", "../other", "a/b", "x\nthen tier"):
            with self.assertRaises(OutsideRequest):
                Transfer("1/", "files.copy", "a", bad)

    def test_review_and_repeat(self):
        with pipes() as (root, shell):
            original = root / "x.log"
            original.write_bytes(b"first\n")
            for action in ("copy", "rename", "move"):
                with self.subTest(action=action):
                    expected = "then " + action + ".log"
                    request = Transfer("1/", "files." + action, original.name, expected)
                    preview = request.preview(shell, request.call())
                    self.assertEqual(preview.content_sha256, hashlib.sha256(b"first\n").hexdigest())
                    self.assertFalse((root / expected).exists())
                    with self.assertRaises(OutsideRequest):
                        preview.apply("wrong", key=action)
                    self.assertFalse((root / expected).exists())
                    first = preview.apply(preview.digest, key=action)
                    repeated = preview.apply(preview.digest, key=action)
                    self.assertTrue(repeated["replayed"])
                    self.assertEqual(first["steps"], repeated["steps"])
                    self.assertEqual((root / expected).read_bytes(), b"first\n")
                    self.assertEqual(original.exists(), action == "copy")
                    if action != "copy":
                        original = root / expected

    def test_review_must_still_match(self):
        with pipes() as (root, shell):
            source = root / "data"
            source.write_bytes(b"first")
            request = Transfer("1/", "files.copy", "data", "new")
            accepted = request.preview(shell, request.call())
            source.write_bytes(b"second")
            with self.assertRaises(BrickError) as stale:
                accepted.apply(accepted.digest, key="old")
            self.assertEqual(stale.exception.reply["code"], "stale_revision")
            second = request.preview(shell, request.call())
            second.discard()
            with self.assertRaises(BrickError):
                second.apply(second.digest, key="discarded")
            self.assertFalse((root / "new").exists())
            (root / "new").mkdir()
            with self.assertRaises(ProtocolError):
                request.preview(shell, request.call())
            self.assertEqual(list((root / "new").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
