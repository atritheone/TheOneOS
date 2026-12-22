"""Compare sparse and cached byte offsets to independent LF splitting."""

import os
import random
import sys
import tempfile
import unittest
from pathlib import Path

from catalogue import BUILD

sys.path.insert(0, str(BUILD))
from brickcore.files import BLOCK_SIZE
from brickcore.protocol import Engine


class LineWindowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.file = self.root / "sample"
        self.shell = Engine(root=self.root)

    def compare(self, raw, cases):
        self.file.write_bytes(raw)
        lines = raw.decode("utf-8-sig").split("\n")
        if not lines[-1]:
            lines.pop()
        expected = [
            (i, line.removesuffix("\r") if i < len(lines) or raw.endswith(b"\n") else line)
            for i, line in enumerate(lines, 1)
        ]
        for cmd, window in cases:
            actual = self.shell.run(cmd)
            self.assertEqual(actual["status"], "ok", actual.get("code"))
            rows = list(actual["items"])
            while not actual["complete"]:
                actual = self.shell.run(op="page", cursor=actual["next"])
                self.assertEqual(actual["status"], "ok", actual.get("code"))
                rows.extend(actual["items"])
            self.assertEqual([(r["line"], r["text"]) for r in rows], expected[window], cmd)

    def test_boundaries(self):
        rng = random.Random(310)
        data = b"\xef\xbb\xbf" + b"".join(
            (rng.choice(("東京", "café", "", "🙂", "aa")) * rng.randrange(1, 13)).encode()
            + rng.choice((b"\r\n", b"\n"))
            for _ in range(7200)
        )
        queries = [
            (f"read sample from {a} to {a + 8}", slice(a - 1, a + 8))
            for a in (1, 2, 511, 512, 513, 570, 5300, 6200, 7000, 7188, 7199, 7200, 7201, 8005, 513)
        ]
        queries.extend((f"read last {n} from sample", slice(-n, None)) for n in (1, 8, 2, 125, 2))
        for raw in (b"", b"\n", b"line", b"\r\n", b"\n\nlast\r", data, data.rstrip(b"\n\r"), data + b"x"):
            self.compare(raw, queries)

    def test_byte_boundary_and_sparse_lfs(self):
        cases = [
            ("read sample from 513 to 514", slice(512, 514)),
            ("read last 1 from sample", slice(-1, None)),
        ]
        for count in (BLOCK_SIZE, 2 * BLOCK_SIZE):
            for shift in (-2, -1, 0, 1, 2):
                raw = (
                    b"\n" * 511
                    + b"x" * (count - 512 + shift)
                    + b"\n"
                    + ("東京" * 25000).encode()
                    + b"\nfinal"
                )
                self.compare(raw, cases)
        for last in (b"", b"\n", b"\r\n"):
            self.compare(b"\n" * (BLOCK_SIZE * 2) + last, cases)

    def test_replace_and_bound_memory(self):
        self.file.write_bytes(b"one\n" * 50000)
        first = self.shell.run("read sample from 49991 to 50000")
        self.assertEqual(first["items"][0]["text"], "one")
        again = self.shell.run("read sample from 49991 to 50000")
        self.assertEqual(first["items"], again["items"])
        if os.name == "posix":
            self.assertEqual(again["bytes_read"], 40)
        before = self.file.stat()
        # Same size and mtime, different line boundaries. Replacement changes the inode.
        other = self.root / "new"
        other.write_bytes(b"foo\nbar\n" * 24999 + b"lastone\n")
        os.utime(other, ns=(before.st_atime_ns, before.st_mtime_ns))
        os.replace(other, self.file)
        self.assertEqual(self.shell.run("read last 1 from sample")["items"][0]["line"], 49999)
        replaced = self.shell.run("read sample from 49991 to 50000")
        self.assertEqual(replaced["items"][-1]["text"], "lastone")
        self.assertEqual(len(replaced["items"]), 9)
        for n in range(40):
            self.shell.run(f"read sample from {n + 1000} to {n + 1000}")
        for n in range(17):
            (self.root / f"other{n}").write_bytes(b"b\n" * 5000)
            self.shell.run(f"read last 3 from other{n}")
        cache = getattr(self.shell.ctx, "offsets", {})
        self.assertLessEqual(len(cache), 16)
        self.assertNotIn(self.file, cache)
        self.assertTrue(all(len(x.exact) <= 32 for x in cache.values()))

    def test_skipping_long_lines(self):
        self.file.write_bytes(b"x" * (16 * 1024 * 1024 + 1) + b"\n" * 600)
        for cmd in ("read sample from 513 to 514", "read last 2 from sample"):
            response = self.shell.run(cmd)
            self.assertEqual(response["code"], "line_too_long")
            self.assertEqual(response["steps"][0]["line"], 1)
