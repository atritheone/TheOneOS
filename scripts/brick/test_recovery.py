"""Terminate a real writer between file publications and restart in a new session."""

import os
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "source/build software"))
from brickcore import journal
from brickcore.protocol import Engine

ACTION = 'replace old with new in project matching "*.txt" once per file'


def interrupt(root, boundary):
    """Called only by the subprocess path. Do not run the atexit/cleanup handlers."""
    advance, replace, persist, stage = journal.progress, os.replace, journal.persist, journal.stage

    def stop(label):
        if label == boundary:
            os._exit(93)

    def checkpoint(log, number, entry):
        advance(log, number, entry)
        stop(entry["state"] + str(number))

    def rename(temp, path):
        replace(temp, path)
        stop("published-" + Path(path).name)

    def save(path, doc):
        persist(path, doc)
        stop(doc.get("state", doc.get("phase")))

    def prepare(path, data, mode, **kwargs):
        value = stage(path, data, mode, **kwargs)
        stop("staged-" + Path(path).name)
        return value

    journal.progress = checkpoint
    journal.persist = save
    journal.stage = prepare
    os.replace = rename
    raise AssertionError(Engine(root=root).run(ACTION, key="crash"))


class RecoveryTests(unittest.TestCase):
    def crash(self, boundary):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        project = root / "project"
        project.mkdir()
        for name in ("a.txt", "b.txt"):
            (project / name).write_bytes(b"old\n")
        proc = subprocess.run(
            [sys.executable, "-B", __file__, "--interrupt", root, boundary],
            capture_output=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(proc.returncode, 93, proc.stderr)
        return Engine(root=root), project

    def test_each_durable_boundary(self):
        for boundary in (
            "prepared",
            "pending",
            "staged-a.txt",
            "staged-b.txt",
            "publishing0",
            "published-a.txt",
            "committed0",
            "publishing1",
            "published-b.txt",
            "committed1",
            "committed",
            "complete",
        ):
            with self.subTest(boundary=boundary):
                engine, project = self.crash(boundary)
                final = boundary in ("committed", "complete")
                hello = engine.run(op="hello")
                self.assertEqual(bool(hello["pending_changes"]), not final and boundary != "prepared", hello)
                reply = engine.run("recover changes")
                self.assertEqual(reply["code"], "recovered", reply)
                self.assertFalse(engine.run(op="hello")["pending_changes"])
                self.assertFalse(list(project.glob(".brick-*")))
                self.assertEqual(
                    [f.read_bytes() for f in project.iterdir()], [b"new\n" if final else b"old\n"] * 2
                )
                again = engine.run(ACTION, key="crash")
                if boundary == "complete":
                    self.assertTrue(again["replayed"])
                else:
                    self.assertEqual(again["code"], "outcome_unknown", again)

    def test_recovery_preserves_newer_edit(self):
        engine, project = self.crash("committed1")
        (project / "a.txt").write_bytes(b"other")
        reply = engine.run("recover changes")
        self.assertEqual(reply["code"], "recovery_required", reply)
        self.assertTrue(reply["items"][0]["conflicts"][0]["path"].endswith("a.txt"))
        self.assertEqual((project / "b.txt").read_bytes(), b"old\n")
        self.assertEqual((project / "a.txt").read_bytes(), b"other")
        self.assertEqual(len(Engine(root=project.parent).run(op="hello")["pending_changes"]), 1)

    def test_login_only_metadata_refresh(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "a"
            path.write_bytes(b"text")
            live = journal.stamp(path)
            entry = {"revision": [*live[:4], live[4] - 1], "attributes": journal.attributes(path)}
            self.assertFalse(journal.revision_matches(path, entry, live, False))
            self.assertTrue(journal.revision_matches(path, entry, live, True))
            for index in range(4):
                stale = list(live)
                stale[index] -= 1
                self.assertFalse(journal.revision_matches(path, entry, tuple(stale), True))
                with patch.object(journal, "attributes", return_value=[-1, -1, 0, 0]):
                    self.assertFalse(journal.revision_matches(path, entry, live, True))

    def test_post_boot_undo_rechecks_contents(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = Engine(root=folder)
            with patch.object(journal, "boot_id", return_value="first"):
                change = engine.run("write in old file.txt")["steps"][0]["change"]
            path = Path(folder) / "file.txt"
            path.write_bytes(b"new\n")
            with patch.object(journal, "boot_id", return_value="second"):
                self.assertEqual(engine.run("undo change " + change)["code"], "stale_revision")
            self.assertEqual(path.read_bytes(), b"new\n")

    def test_create_if_missing_race(self):
        with tempfile.TemporaryDirectory() as temp:
            group = threading.Barrier(8)

            def create(_):
                engine = Engine(root=temp)
                group.wait(timeout=15)
                return engine.run("create concurrent if missing")["code"]

            with ThreadPoolExecutor(max_workers=8) as pool:
                observed = list(pool.map(create, range(8)))
            self.assertEqual(sorted(observed), ["committed"] + ["unchanged"] * 7)
            self.assertEqual((Path(temp) / "concurrent").read_bytes(), b"")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--interrupt":
        interrupt(*sys.argv[2:])
    else:
        unittest.main()
