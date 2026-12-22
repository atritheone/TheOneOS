"""Confirm a model cannot expand a menu by supplying its own path, link or extra step."""

import unittest

from catalogue import shipped
from choices import creation_choice, read_choice, transfer_choice
from client import BrickError
from review import ClarificationRequired, NewFile, OutsideRequest, Transfer
from test_client import pipes


class ChoiceTests(unittest.TestCase):
    def setUp(self):
        self.lang = shipped()
        self.digest = self.lang.digest
        self.offer = [
            "read last 2 from app.log",
            "hash app.log",
            "read first 1 from app.log also hash app.log",
        ]

    def test_read_requires_the_exact_approved_chain(self):
        for text in (
            "read last 3 from app.log",
            "hash APP.log",
            "hash app.log; hash app.log",
            "read first 1 from app.log then hash app.log",
            "copy app.log to x",
            "hash app.log then create x",
            "hash",
            "hash 'app.log",
            "",
        ):
            with self.subTest(text=text), self.assertRaises(OutsideRequest):
                read_choice(text, self.offer, digest=self.digest)
        with self.assertRaises(ClarificationRequired):
            read_choice("ASK", self.offer, digest=self.digest)
        with self.assertRaises(OutsideRequest):
            read_choice("hash app.log", self.offer, digest="unknown")
        with self.assertRaises(OutsideRequest):
            read_choice("hash app.log", [*self.offer, "create other"], digest=self.digest)
        with self.assertRaises(OutsideRequest):
            read_choice("read log 27", ['read "log 27"'], digest=self.digest)

    def test_choose_whole_chain(self):
        with pipes() as (root, shell):
            (root / "app.log").write_bytes(b"one\ntwo\nthree\n")
            payload = read_choice('READ last 2 from "app.log"', self.offer, digest=shell.hello["catalogue"])
            self.assertEqual([r["text"] for r in shell.call(payload, cwd="1/")["items"]], ["two", "three"])
            result = shell.call(read_choice(self.offer[2], self.offer, digest=self.digest), cwd="1/")
            groups = shell.groups(result)
            self.assertEqual(groups[0]["items"][0]["text"], "one")
            self.assertEqual(len(groups[1]["items"][0]["sha256"]), 64)

    def test_transfer_requires_exact_names_and_preview(self):
        intent = Transfer("1/", "files.copy", "app.log", "out; then create")
        for proposal in (
            "move app.log to backup.log",
            'copy app.log to "out; then create" replacing',
            'copy app.log to "out; then create"; tier',
            "copy app.log to out; then create",
            'copy *.log to "out; then create"',
        ):
            with self.subTest(proposal=proposal), self.assertRaises(OutsideRequest):
                transfer_choice(proposal, intent, digest=self.digest)
        accepted = transfer_choice('copy "app.log" to "out; then create"', intent, digest=self.digest)
        self.assertEqual(accepted, intent.call())
        with pipes() as (root, shell):
            (root / intent.source).write_bytes(b"first")
            review = intent.preview(shell, accepted)
            self.assertFalse((root / intent.destination).exists())
            review.discard()

    def test_create_requires_the_selected_dependency(self):
        for bad in ("..", ".", "../tier", "/other", "other\ncreate x"):
            with self.assertRaises(OutsideRequest):
                NewFile("1/", bad, "a")
            with self.assertRaises(OutsideRequest):
                NewFile("1/", "work", bad)
        with self.assertRaises(ClarificationRequired):
            NewFile("1/", "work", "")
        intent = NewFile("1/", "work", "a")
        for proposal in (
            "change tier work; create a",
            "change tier work\ncreate a",
            "change tier work otherwise create a",
            "change tier work then create a if missing",
            "change tier work then create A",
            "change tier other then create a",
            "change tier work then create a; tier",
        ):
            with self.subTest(proposal=proposal), self.assertRaises(OutsideRequest):
                creation_choice(proposal, intent, digest=self.digest)
        changed = intent.call()
        changed["steps"][1]["link"] = ";"
        with self.assertRaises(OutsideRequest):
            intent.preview(None, changed)
        with self.assertRaises(ClarificationRequired):
            intent.preview(None, "ASK")

    def test_create_missing_success_and_replay(self):
        with pipes() as (root, shell):
            intent = NewFile("1/", "work", "a; create b")
            proposal = creation_choice(
                'change tier "work" then create "a; create b"', intent, digest=self.digest
            )
            with self.assertRaises(BrickError) as missing:
                intent.preview(shell, proposal)
            self.assertEqual(missing.exception.reply["steps"][1]["status"], "skipped")
            self.assertFalse((root / intent.name).exists())
            child = root / "work"
            child.mkdir()
            plan = intent.preview(shell, proposal)
            self.assertEqual(shell.submit("tier")["cwd"], "1/work")
            self.assertEqual(list(child.iterdir()), [])
            with self.assertRaises(OutsideRequest):
                plan.apply("wrong", key="wrong")
            result = plan.apply(plan.digest, key="once")
            again = plan.apply(plan.digest, key="once")
            self.assertTrue(again["replayed"])
            self.assertEqual(again["steps"], result["steps"])
            self.assertEqual(list(child.iterdir()), [child / intent.name])
            self.assertEqual((child / intent.name).read_bytes(), b"")

    def test_creation_discard_conflict_and_stale_cwd(self):
        with pipes() as (root, shell):
            child = root / "work"
            child.mkdir()
            intent = NewFile("1/", "work", "a")
            old = intent.preview(shell, intent.call())
            with self.assertRaises(BrickError):
                intent.preview(shell, intent.call())
            old.discard()
            with self.assertRaises(BrickError):
                old.apply(old.digest, key="discarded")
            shell.submit("return to previous tier")
            plan = intent.preview(shell, intent.call())
            (child / "a").write_bytes(b"someone else")
            with self.assertRaises(BrickError):
                plan.apply(plan.digest, key="stale")
            self.assertEqual((child / "a").read_bytes(), b"someone else")
