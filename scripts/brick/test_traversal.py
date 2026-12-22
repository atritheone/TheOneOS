"""Check that cheaper listings keep the same rows, limits and file guards."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from catalogue import BUILD

sys.path.insert(0, str(BUILD))
from brickcore.context import LIMITS
from brickcore.protocol import Engine


class TraversalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.shell = Engine(root=self.root)
        self.send = self.shell.run
        (self.root / "src").mkdir()
        for name in ("src/a", "src/b", "src/.dot", "c"):
            (self.root / name).write_bytes(name.encode())

    def test_only_requested_metadata(self):
        # A reader which only counts rows should never need formatted calendar dates.
        cmd = "list files recursively then "
        with patch("brickcore.files.datetime") as dt:
            dt.fromtimestamp.side_effect = AssertionError("unused time format")
            plain = self.send(cmd + "count")
            self.assertEqual(plain["items"], [{"count": 3}], plain)
            self.assertTrue(plain["steps"][0]["exhausted"])
            self.assertEqual(plain["steps"][0]["rows"], 3)
            self.assertEqual(plain["entries"], 5)
            self.assertEqual(
                self.send(cmd + "count by depth")["items"],
                [{"depth": 1, "count": 1}, {"depth": 2, "count": 2}],
            )
            selected = self.send(cmd + "keep name and size")
            self.assertEqual(
                selected["items"],
                [{"name": "c", "size": 1}, {"name": "a", "size": 5}, {"name": "b", "size": 5}],
            )
            dt.fromtimestamp.assert_not_called()
        self.assertEqual(self.send(cmd + "keep missing")["code"], "missing_field")
        rows = self.send("list files recursively")["items"]
        self.assertEqual([r["path"] for r in rows], ["1/c", "1/src/a", "1/src/b"])
        for field in rows[0]:
            self.assertEqual(self.send(cmd + "keep " + field)["items"], [{field: r[field]} for r in rows])
        saved = self.send("expose tier src then count also list files then keep path")
        self.assertEqual(saved["items"], [{"count": 3}, {"path": "1/c"}])

    def test_count_keeps_its_versions_and_limits(self):
        cmd = "list files recursively then count"
        r = self.send(cmd + " then save as total as a preview")
        self.assertEqual(r["status"], "ok", r)
        (self.root / "src/a").write_bytes(b"longer")
        self.assertEqual(self.send("apply plan " + r["steps"][-1]["plan"])["code"], "stale_revision")
        self.assertFalse((self.root / "total").exists())
        with patch.dict(LIMITS, rows=3):
            r = self.send(cmd + " then save as total")
            self.assertEqual(r["code"], "limit_exceeded", r)
            self.assertFalse((self.root / "total").exists())
        r = self.send("list files recursively then keep name", page_rows=1)
        self.assertFalse(r["complete"])
        (self.root / "src/b").write_bytes(b"v2")
        self.assertEqual(self.send(op="page", cursor=r["next"])["code"], "stale_cursor")

    def test_path_outside_drive_has_a_receipt(self):
        self.shell.ctx.cwd = self.root.parent
        r = self.send("tier")
        self.assertEqual(r["code"], "outside_drive", r)
        self.assertEqual(r["status"], "denied")
        self.assertIsNone(r["cwd"])
        self.assertNotIn(str(self.root.parent), str(r))

    def test_signed_out_entry_point(self):
        # Run the actual entry point on a development host without an active T1OS login.
        script = BUILD / "brick/brick.py"
        p = subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-X",
                "importtime",
                str(script),
                "execute",
                "tier",
            ],
            env={**os.environ, "T1OS_SOURCE_BUILD": str(BUILD)},
            cwd=self.root,
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
            encoding="utf8",
            errors="replace",
        )
        self.assertEqual(p.returncode, 3, p.stderr[-600:])
        self.assertEqual(json.loads(p.stdout)["status"], "denied")
        names = {line.rsplit("|", 1)[-1].strip() for line in p.stderr.splitlines()}
        self.assertIn("brickcore.protocol", names)
        self.assertGreater(json.loads(p.stdout)["setup_ms"], 0)
        self.assertNotIn("reign.reign", names)
        self.assertNotIn("GODDESS.GODDESS", names)
        self.assertNotIn("graphics.graphics", names)
