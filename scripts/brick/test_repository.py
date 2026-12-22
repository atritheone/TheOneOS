import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "source/build software"))
from brickcore.protocol import Engine


@unittest.skipUnless(shutil.which("git"), "Git is required for the independent interoperability check")
class RepositoryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.engine = Engine(root=self.root)
        self.repo = self.root / "repo"
        self.ok("start repository in repo")

    def git(self, *args):
        return subprocess.run(
            ["git", "--no-optional-locks", "-c", "core.autocrlf=false", "-c", "core.fsmonitor=false", *args],
            cwd=self.repo,
            check=True,
            capture_output=True,
            encoding="utf8",
        ).stdout

    def ok(self, line):
        r = self.engine.run(line)
        self.assertEqual(r["status"], "ok", r)
        return r

    def test_staged_and_committed(self):
        self.ok("write in first repo/a.txt then stage repo/a.txt")
        self.assertEqual(self.git("ls-files"), "a.txt\n")
        self.assertEqual(self.git("show", ":a.txt"), "first\n")
        self.ok("create tier repo/src then write in second repo/src/b.txt then stage repo/src/b.txt")
        self.ok("unstage repo/a.txt")
        self.assertEqual(self.git("ls-files"), "src/b.txt\n")
        self.ok("stage repo/a.txt then commit staged changes in repo with message initial")
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.ok("create branch beta in repo")
        self.ok(
            "write in changed repo/a.txt then stage repo/a.txt then commit staged changes in repo with message next"
        )
        self.assertEqual(self.git("show", "main:a.txt"), "first\nchanged\n")
        self.assertEqual(self.git("show", "beta:a.txt"), "first\n")
        self.ok("switch to branch beta in repo")
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.git("symbolic-ref", "--short", "HEAD"), "beta\n")
        self.ok("write in dirty repo/a.txt")
        self.assertEqual(self.engine.run("switch to branch main in repo")["code"], "dirty_worktree")
        self.assertEqual(self.ok("show history of repo/a.txt")["items"][0]["message"], "initial")
        self.assertIn("dirty", self.ok("show difference in repo for a.txt")["items"][0]["diff"])
        self.git("fsck", "--strict")
        self.assertEqual(self.engine.run("stage repo/.git/config")["status"], "failed")
        self.assertEqual(self.engine.run('create branch "../bad" in repo')["code"], "invalid_branch")

    def test_native_index(self):
        (self.repo / "other.txt").write_bytes(b"original\n")
        self.git("add", "other.txt")
        self.ok("write in more repo/new.txt then stage repo/new.txt")
        self.assertEqual(self.git("ls-files").splitlines(), ["new.txt", "other.txt"])
        self.assertEqual(self.git("show", ":other.txt"), "original\n")


if __name__ == "__main__":
    unittest.main()
