"""Black-box tests for the installed Windows command and the unmodified Brick client.

Use a Lintel lab build for package/administration tests. Ordinary tests only
touch unique temporary names, never the physical One OS installation.
"""

import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/brick"))
from client import BrickClient, checked

EXE = os.getenv("LINTEL_TEST_EXE") or shutil.which("lintel.exe")


def command(*args, cwd=None, data=b"", code=0):
    proc = subprocess.run([EXE, *args], cwd=cwd, input=data, capture_output=True, timeout=45, check=False)
    if proc.returncode != code:
        raise AssertionError((args, proc.returncode, proc.stdout[:500], proc.stderr[:500]))
    return proc


def plain(*args, **options):
    proc = command(*args, **options)
    assert b"\x1b" not in proc.stdout and b"\0" not in proc.stdout
    return proc.stdout.decode("utf-8").rstrip("\r\n")


def receipt(text, *options, code=0):
    answer = json.loads(plain(*options, "execute", text, code=code))
    assert answer["v"] == answer["format"] == 2
    assert answer["passed"] == (code == 0)
    return answer


@contextlib.contextmanager
def session(*args):
    proc = subprocess.Popen([EXE, *args, "session", "--jsonl"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        with BrickClient(proc.stdout, proc.stdin) as client:
            yield client
        if proc.wait(timeout=10):
            raise AssertionError("unexpected session exit")
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=10)
        proc.stdin.close()
        proc.stdout.close()


def numbered(path):
    if path.drive.casefold() != os.environ["SystemDrive"].casefold():
        raise AssertionError("Test workspace must be on the Windows system volume")
    return "2/" + "/".join(path.parts[1:])


def quote(value):
    return '"' + value.replace('"', '""') + '"'


def scratch():
    return "1/master/development/lintel-" + uuid.uuid4().hex


@unittest.skipUnless(os.name == "nt" and EXE, "requires the Windows Lintel launcher")
class LintelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.info = json.loads(plain("--status"))

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="Lintel shell ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.tier = numbered(self.root)

    def test_numbered_roots_and_hardware(self):
        info = self.info
        self.assertEqual(info["shell"], "Brick")
        self.assertIn("WSL2", info["kernel"].upper())
        rows = info["drives"]
        self.assertEqual([row["number"] for row in rows], list(range(1, len(rows) + 1)))
        self.assertEqual(rows[1]["windows"].casefold(), os.environ["SystemDrive"].casefold())
        others = [r["windows"] for r in rows[2:]]
        self.assertEqual(others, sorted(others))
        if rows[0]["source"] == "usb":
            self.assertTrue(rows[0]["label"].upper().startswith("T1OS"))
            self.assertNotIn(rows[0]["windows"], others)
            self.assertEqual(
                plain("--usb", rows[0]["windows"], 'read "1/the one/settings/hardware-root.marker"'),
                "T1OS hardware root filesystem",
            )
        local = json.loads(plain("--local", "--status"))
        self.assertEqual(local["drives"][0]["source"], "local")
        self.assertIsNone(local["drives"][0]["windows"])
        self.assertEqual(local["catalogue"], info["catalogue"])
        self.assertEqual([r["windows"] for r in rows[1:]], [r["windows"] for r in local["drives"][1:]])
        with session() as client:
            for row in rows:
                self.assertEqual(checked(client.submit("change tier " + row["path"]))["cwd"], row["path"])
                checked(client.submit("open tier then count"))

    def test_windows_invocation_unicode_and_literals(self):
        name = "café ; create marker 🧱.txt"
        text = 'Brick  "quotes"   λ'
        (self.root / name).write_bytes((text + "\n").encode("utf-8"))
        self.assertEqual(plain("tier", cwd=self.root), self.tier)
        self.assertEqual(plain("--cd", str(self.root), "tier"), self.tier)
        self.assertEqual(plain("-e", "read", name, cwd=self.root), text)
        self.assertEqual(plain("read " + quote(name), cwd=self.root), text)
        self.assertFalse((self.root / "marker").exists())
        self.assertEqual(receipt("tier")["cwd"], "1/")
        self.assertEqual(receipt("tier", "--cd", self.tier)["cwd"], self.tier)
        self.assertEqual(
            plain("--local", "--cd", "1/", data=b"tier\r\nchange tier master\r\ntier\r\n").splitlines(),
            ["1/", "1/master", "1/master"],
        )

    def test_usb_compatibility(self):
        (self.root / "tree/branch").mkdir(parents=True)
        (self.root / "tree/branch/x.py").write_text("print(1)")
        (self.root / "tree/.hidden").touch()
        (self.root / "tree/a").touch()
        (self.root / "my notes.txt").write_text("original")
        for directive in ("ots", "ets"):
            lines = plain("--local", directive + " tree", cwd=self.root).splitlines()
            hidden = [".hidden"] if directive == "ets" else []
            self.assertEqual(lines, ["branch", "  x.py", *hidden, "a"])
        with session("--local", "--cd", self.tier) as client:
            checked(client.submit("copy my notes.txt"))
            checked(client.submit("copy my notes.txt"))
            for end in ("", " 2"):
                self.assertEqual((self.root / f"my notes - copy{end}.txt").read_text(), "original")
            paths = checked(client.submit("s files *.py in tree"))["items"]
            self.assertEqual([r["name"] for r in paths], ["x.py"])
            (self.root / "tree/.hidden.py").write_text("bad =")
            checked(client.submit("check syntax tree"))
            checked(client.submit("reveal"))
            self.assertEqual(client.submit("check syntax tree")["code"], "syntax_error")
            checked(client.submit("reveal"))
            (self.root / "tree/bad.PY").write_text("bad =")
            self.assertEqual(client.submit("check syntax tree")["code"], "syntax_error")
        self.assertIn(
            "files are different", plain("--local", "compare tree/a tree/bad.PY", cwd=self.root, code=1)
        )
        self.assertIn("files are identical", plain("--local", "compare tree/a tree/a", cwd=self.root))

    def test_follow_omits_old_output_and_keeps_both_streams(self):
        file = self.root / "tail.py"
        file.write_text(
            'import sys, time\nprint("before", flush=True)\ntime.sleep(1)\n'
            'print("after", flush=True)\nprint("warning", file=sys.stderr)\n'
        )
        with session("--local", "--cd", self.tier) as client:
            started = checked(client.submit("run tail.py behind"))
            job = started["steps"][0]["job"]
            for _ in range(100):
                if checked(client.submit("read log " + job))["items"]:
                    break
                time.sleep(0.01)
            else:
                self.fail("job did not write initial output")
            reply = checked(client.submit("follow log tail.py"))
            self.assertEqual(
                {r["stream"]: r["text"] for r in reply["items"]}, {"stdout": "after\n", "stderr": "warning\n"}
            )
            self.assertEqual(checked(client.submit("follow log %1 for 1 second"))["items"], [])

    def test_plain_tier_shows_names_only(self):
        file = self.root / "DumpStack.log"
        file.write_bytes(b"x" * 8192)
        (self.root / "folder").mkdir()
        (self.root / ".private").touch()
        (self.root / "Zebra").mkdir()
        (self.root / "a file").touch()
        for directive in ("open tier", "ot", "expose tier", "et"):
            listing = plain("--local", directive, cwd=self.root)
            hidden = [".private"] if directive.startswith("e") else []
            self.assertEqual(listing.splitlines(), ["folder", "Zebra", *hidden, "a file", "DumpStack.log"])
        self.assertEqual(plain("--local", "ot folder", cwd=self.root), "")
        listing = receipt("open tier", "--local", "--cd", self.tier)
        info = next(item for item in listing["items"] if item["path"] == numbered(file))
        self.assertEqual(info["size"], 8192)
        self.assertIn("size 8192", plain("--local", "show details DumpStack.log", cwd=self.root))

    def test_help_and_capabilities(self):
        lines = plain("help").splitlines()
        self.assertEqual(lines[:4], ["> available directives", "", "tiers", ""])
        self.assertRegex(lines[4], r"^directive +aliases +description$")
        self.assertTrue(any(re.fullmatch(r"change tier +ct +change to another tier", row) for row in lines))
        self.assertTrue(any(re.fullmatch(r"create +cr +create a file", row) for row in lines))
        self.assertIn("change tier  (ct)", plain("help", "ct"))
        self.assertNotIn("* unavailable here", lines)
        self.assertEqual(
            receipt("list directives available here then count")["items"][0]["count"], self.info["headless"]
        )
        self.assertEqual(self.info["directives"], self.info["headless"] + len(self.info["unavailable"]))
        self.assertEqual(receipt("not a directive", code=2)["code"], "unknown_directive")
        self.assertEqual(receipt("use network interface none", code=2)["code"], "provider_unavailable")

    def test_agent_client_and_complete_catalogue(self):
        with session("--local") as client:
            self.assertEqual(client.hello["catalogue"], self.info["catalogue"])
            self.assertEqual(
                checked(client.call({"id": "files.tier", "args": {}}))["items"], [{"path": "1/"}]
            )
            pages = list(client.pages(client.submit("list directives", page_rows=17)))
            names = [entry["name"] for page in pages for entry in page["items"]]
            self.assertEqual(len(set(names)), 235)
            self.assertEqual(len(names), 235)
            for name in names:
                detail = checked(client.submit("help " + name))["items"][0]
                self.assertEqual(detail["name"], name)
                self.assertTrue(detail["description"])
                self.assertEqual(detail["available"], name not in self.info["unavailable"], name)

    def test_session_binary_paging_and_repeat_key(self):
        data = bytes(range(256)) * 117
        (self.root / "rows").write_text("\n".join(str(i) for i in range(431)) + "\n", encoding="utf-8")
        with session("--local", "--cd", self.tier) as client:
            upload = client.upload(data)
            checked(client.submit("save bytes to sample.bin from input", upload=upload))
            self.assertEqual((self.root / "sample.bin").read_bytes(), data)
            digest = checked(client.submit("hash sample.bin"))["items"][0]
            self.assertEqual(digest["sha256"], hashlib.sha256(data).hexdigest())
            pages = client.pages(client.submit("read rows", page_rows=19))
            self.assertEqual([row["text"] for p in pages for row in p["items"]], [str(i) for i in range(431)])
            key = uuid.uuid4().hex
            checked(client.submit("write in once receipt.txt", key=key))
            self.assertTrue(checked(client.submit("write in once receipt.txt", key=key))["replayed"])
            self.assertEqual((self.root / "receipt.txt").read_bytes(), b"once\n")
            checked(client.submit("delete receipt.txt"))
            self.assertFalse((self.root / "receipt.txt").exists())
            checked(client.submit("restore last deletion"))
            self.assertEqual((self.root / "receipt.txt").read_bytes(), b"once\n")

    def test_local_to_windows_and_concurrent_undo(self):
        name = scratch() + ".txt"
        with session("--local") as second:
            change = receipt("write in local " + name, "--local")["steps"][0]["change"]
            try:
                destination = self.root / "out.txt"
                transfer = receipt("copy " + name + " to " + quote(numbered(destination)), "--local")
                self.assertEqual(destination.read_bytes(), b"local\n")
                undo = "undo change " + transfer["steps"][0]["change"]
                checked(second.submit(undo))
                self.assertFalse(destination.exists())
                updated = receipt("write in old " + quote(numbered(destination)), "--local")
                destination.write_bytes(b"updated from Windows")
                result = second.submit("undo change " + updated["steps"][0]["change"])
                self.assertEqual(result["code"], "stale_revision")
                self.assertEqual(destination.read_bytes(), b"updated from Windows")
            finally:
                checked(second.submit("undo change " + change))

    def test_move_between_local_and_windows(self):
        local = scratch() + ".txt"
        file = self.root / "round trip.txt"
        windows = quote(numbered(file))
        contents = "Brick → Windows → Brick".encode()
        file.write_bytes(contents)
        with session("--local") as client:
            inward = checked(client.submit("move " + windows + " to " + local))
            try:
                self.assertFalse(file.exists())
                self.assertEqual(plain("--local", "read " + local), contents.decode())
                checked(client.submit("move " + local + " to " + windows))
                self.assertEqual(file.read_bytes(), contents)
                self.assertFalse(checked(client.submit("check file " + local))["items"][0]["exists"])
            finally:
                if not file.exists():
                    checked(client.submit("undo change " + inward["steps"][0]["change"]))

    def test_usb_layer_when_write_protected(self):
        drive = self.info["drives"][0]
        if not drive.get("local_edits"):
            self.skipTest("no read-only One OS base")
        name = scratch() + ".txt"
        original = Path(drive["windows"] + "/") / name[2:]
        self.assertFalse(original.exists())
        change = receipt("write in local " + name)["steps"][0]["change"]
        try:
            self.assertEqual(plain("read " + name), "local")
            self.assertFalse(original.exists())
            self.assertFalse(receipt("check file " + name, "--local")["items"][0]["exists"])
        finally:
            receipt("undo change " + change)
        self.assertFalse(original.exists())

    def test_protected_paths_and_unsupported_batch(self):
        with session("--local", "--cd", self.tier) as client:
            for item in (
                "read 2/../bad",
                "read 1/.ephemeral/lintel/local/history",
                "create 2/NUL",
                "read 2/Windows/file:stream",
                'create "1/the one/denied"',
            ):
                self.assertIn(client.submit(item)["status"], ("failed", "denied"), item)
            response = client.submit("create unintended ; use network interface none")
            self.assertEqual(response["code"], "provider_unavailable")
            self.assertFalse((self.root / "unintended").exists())

    def test_io_exit_codes_and_jobs(self):
        file = self.root / "run me.py"
        file.write_text(
            "import sys\nprint(input(),sys.argv[1])\nprint('diagnostic',file=sys.stderr)\n"
            "raise SystemExit(7)\n",
            encoding="utf8",
        )
        result = command("-e", "run", file.name, "a b", data=b"hello\r\n", cwd=self.root, code=7)
        self.assertEqual(result.stdout, b"hello a b\n")
        self.assertEqual(result.stderr, b"diagnostic\n")
        file.write_text("print('hello from One OS')\n", encoding="utf8")
        run = receipt("run " + quote(numbered(file)) + " behind")
        job = run["steps"][0]["job"]
        self.assertEqual(receipt("wait for " + job + " up to 8 seconds")["items"][0]["exit"], 0)
        self.assertEqual(receipt("read log " + job)["items"][0]["text"], "hello from One OS\n")
        with session("--local") as client:
            self.assertEqual(client.submit("read log " + job)["code"], "job_unavailable")

    def test_python_runtime_dependencies(self):
        # Exercise extension loading without the OS desktop catalogue, networking
        # or a preinstalled Windows Python package.
        probe = self.root / "check.py"
        probe.write_text(
            "import bz2, ctypes, io, lzma, sqlite3, ssl, zlib\n"
            "from compression import zstd\n"
            "from PIL import Image\n"
            "data = b'Brick' * 20\n"
            "for codec in (bz2, lzma, zlib, zstd):\n"
            "    assert codec.decompress(codec.compress(data)) == data\n"
            "with sqlite3.connect(':memory:') as db:\n"
            "    assert db.execute('select 40+2').fetchone()[0] == 42\n"
            "for kind in ('PNG', 'JPEG', 'WEBP', 'GIF'):\n"
            "    out = io.BytesIO()\n"
            "    Image.new('RGB', (7, 9)).save(out, format=kind)\n"
            "    out.seek(0)\n"
            "    with Image.open(out) as image:\n"
            "        image.load()\n"
            "        assert image.size == (7, 9)\n"
            "assert ssl.create_default_context().get_ca_certs()\n"
            "print('ready')\n",
            encoding="utf8",
        )
        self.assertEqual(plain("--local", "-e", "run", probe.name, cwd=self.root), "ready")

    def test_cancel_and_keep_session(self):
        with session("--local") as client, ThreadPoolExecutor(max_workers=1) as pool:
            task = pool.submit(client.submit, "watch . for changes for 6 seconds")
            self.assertTrue(client.started.wait(3))
            self.assertTrue(client.cancel())
            self.assertEqual(task.result(timeout=3)["status"], "cancelled")
            self.assertEqual(client.last_cancel["code"], "interrupt_requested")
            self.assertEqual(checked(client.submit("tier"))["cwd"], "1/")

    def test_bad_frames_do_not_execute(self):
        raw = (
            b'{"id":"a","id":"b","op":"submit","text":"create bad"}\n'
            b'{"id":"wrong","v":1,"op":"submit","text":"create bad"}\n'
            b'{"id":"end","op":"close"}\n'
        )
        lines = plain("--local", "--cd", self.tier, "--jsonl", data=raw).splitlines()
        events = [json.loads(x) for x in lines]
        self.assertEqual(
            [e["code"] for e in events if e["kind"] == "result"],
            ["invalid_json", "version_mismatch", "closed"],
        )
        self.assertFalse((self.root / "bad").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
