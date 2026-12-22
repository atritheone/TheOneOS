"""Drive the installed Lintel prompt through a real Windows pseudoterminal."""

import os
import select
import shutil
import tempfile
import time
import unittest
from pathlib import Path

try:
    import pyte
    from winpty import Backend, PtyProcess
except ImportError:
    pyte = None

EXE = os.getenv("LINTEL_TEST_EXE") or shutil.which("lintel.exe")


@unittest.skipUnless(os.name == "nt" and EXE and pyte, "needs Lintel, pywinpty and pyte on Windows")
class InteractiveTier(unittest.TestCase):
    def setUp(self):
        self.screen = pyte.HistoryScreen(82, 14, history=3000)
        self.stream = pyte.Stream(self.screen)
        self.proc = PtyProcess.spawn(
            [EXE, "--local", "--cd", "1/"], dimensions=(14, 82), backend=Backend.ConPTY
        )
        self.addCleanup(self.close)
        # ConPTY may request the cursor position during a resize.
        self.screen.write_process_input = lambda text: self.proc.write(text) if text.endswith("R") else None
        self.wait_for_prompt("1/")

    def close(self):
        try:
            if self.proc.isalive():
                self.proc.write("\x15\x04")
                self.wait_for(lambda _: not self.proc.isalive(), timeout=5)
        finally:
            self.proc.close()
            # pywinpty 3.1 marks a process closed on EOF before closing
            # the two local sockets used by its reader thread.
            self.proc.fileobj.close()
            if hasattr(self.proc, "_server"):
                self.proc._server.close()

    def wait_for(self, condition, timeout=15):
        data = ""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if select.select([self.proc.fileobj], [], [], 0.1)[0]:
                try:
                    chunk = self.proc.read(65536)
                except EOFError:
                    break
                self.stream.feed(chunk)
                data += chunk
            if condition(data):
                return
        if not condition(data):
            self.fail(f"Unexpected terminal contents: {self.screen.display!r}")

    def wait_for_prompt(self, tier):
        def ready(data):
            cursor = self.screen.cursor
            return (
                "\x1b[?2004h" in data
                and cursor.y >= 4
                and cursor.x == 2
                and self.screen.display[cursor.y].startswith("> ")
            )

        self.wait_for(ready)
        self.assertEqual([s.rstrip() for s in self.screen.display[:4]], ["", tier, "", ""])

    def directive(self, text, tier):
        # Leading spaces keep these tests out of the user's history.
        self.proc.write(" " + text + "\r")
        self.wait_for_prompt(tier)

    def resize(self, columns, lines):
        screen = self.screen
        screen.set_margins()
        screen.resize(lines, columns)
        screen.cursor.y = min(lines - 1, max(0, screen.cursor.y))
        screen.cursor.x = min(columns - 1, screen.cursor.x)
        self.proc.setwinsize(lines, columns)

    def test_navigation_and_scrollback(self):
        self.directive("ot", "1/")
        self.directive("ct 2/", "2/")
        self.directive("ot", "2/")
        self.directive("ct 2/Users", "2/Users")
        self.directive("ct 1/unknown-lintel-tier-3639", "2/Users")
        self.directive("return to previous tier", "2/")
        self.directive("help", "2/")
        # Scroll into drive 1's old output while the header stays on drive 2.
        self.assertFalse(self.screen.history.top)
        self.proc.write("\x1b[1;5H")
        self.wait_for(lambda _: self.screen.display[4].rstrip() == ">  ot" and self.screen.cursor.hidden)
        self.assertEqual(self.screen.display[1].rstrip(), "2/")
        self.assertIn("master", [line.rstrip() for line in self.screen.display])
        self.assertNotIn("1/master/", [line.rstrip() for line in self.screen.display])
        self.proc.write("\x1b[6~")
        self.wait_for(lambda _: self.screen.display[4].rstrip() != ">  ot")
        self.assertEqual(self.screen.display[1].rstrip(), "2/")
        self.proc.write("\x1b[5~")
        self.wait_for(lambda _: self.screen.display[4].rstrip() == ">  ot")
        self.resize(42, 9)
        self.wait_for(lambda data: data and self.screen.display[4].rstrip() == ">  ot")
        self.assertEqual(self.screen.display[1].rstrip(), "2/")
        self.proc.write("\x1b[1;5F")
        self.wait_for(lambda _: self.screen.display[-1].rstrip() == ">" and not self.screen.cursor.hidden)
        self.assertEqual(self.screen.display[1].rstrip(), "2/")

    def test_wheel_and_draft(self):
        self.directive("ct 2/", "2/")
        self.directive("help", "2/")
        self.proc.write(" ct 1")
        self.wait_for(lambda _: self.screen.display[-1].startswith(">  ct 1") and self.screen.cursor.x == 7)
        bottom = self.screen.display.copy()
        self.proc.write("\x1b[<64;12;4M")
        self.wait_for(lambda _: self.screen.display[7:11] == bottom[4:8] and self.screen.cursor.hidden)
        self.assertEqual(self.screen.display[:4], bottom[:4])
        self.proc.write("\x1b[<65;12;4M")
        self.wait_for(lambda _: self.screen.display == bottom and self.screen.cursor.x == 7)
        self.proc.write("\x1b[5~")
        self.wait_for(lambda _: self.screen.cursor.hidden)
        self.proc.write("/\r")
        self.wait_for_prompt("1/")

    def test_follow_log_streams_and_ctrl_s_leaves_job_running(self):
        with tempfile.TemporaryDirectory(prefix="Lintel tail ") as folder:
            path = Path(folder).resolve() / "tail.py"
            if path.drive.casefold() != os.environ["SystemDrive"].casefold():
                self.skipTest("requires a temporary folder on the Windows drive")
            path.write_text(
                'import time\nfor i in range(200):\n    print("live output", i, flush=True)\n    time.sleep(0.1)\n'
            )
            self.directive('run "2/' + "/".join(path.parts[1:]) + '" behind', "1/")
            self.proc.write(" follow log %1\r")
            self.wait_for(lambda data: "live output" in data, timeout=6)
            self.proc.write("\x13")
            self.wait_for_prompt("1/")
            self.directive("operation details %1", "1/")
            self.assertIn("tail.py  running", "\n".join(self.screen.display))
            self.directive("stop operation %1", "1/")

    def test_program_transcript(self):
        with tempfile.TemporaryDirectory(prefix="Lintel display ") as folder:
            path = Path(folder).resolve() / "terminal.py"
            if path.drive.casefold() != os.environ["SystemDrive"].casefold():
                self.skipTest("requires a temporary folder on the Windows drive")
            path.write_text(
                'import sys\nprint("tty",sys.stdin.isatty(),sys.stdout.isatty(),sys.stderr.isatty())\n'
                'print("first line")\nvalue=input("Your word? ")\n'
                'print("reply",value)\nprint("last line", file=sys.stderr)\n'
            )
            self.proc.write(' run "2/' + "/".join(path.parts[1:]) + '"\r')
            self.wait_for(lambda data: "Your word?" in data)
            self.proc.write("test\r")
            self.wait_for_prompt("1/")
            self.directive("help", "1/")
            self.proc.write("\x1b[1;5H")
            self.wait_for(lambda _: "last line" in [line.rstrip() for line in self.screen.display])
            transcript = "\n".join(self.screen.display)
            self.assertIn("tty True True True", transcript)
            self.assertIn("first line", transcript)
            self.assertIn("reply test", transcript)
            self.assertEqual(self.screen.display[1].rstrip(), "1/")

    def test_resize_and_clear(self):
        self.directive("ct master then ct development", "1/master/development")
        self.directive("ct 1/master then ct missing-lintel-tier-3639", "1/master")
        self.directive("ct development", "1/master/development")
        self.directive("clear", "1/master/development")
        self.assertEqual(self.screen.cursor.y, 4)
        self.proc.write(" ct 2/Us")

        def check_draft(tier):
            def drawn(data):
                cursor = self.screen.cursor
                return (
                    data
                    and cursor.x == 10
                    and self.screen.display[1].rstrip() == tier
                    and self.screen.display[cursor.y].startswith(">  ct 2/Us")
                )

            self.wait_for(drawn)

        check_draft("1/master/development")
        self.resize(16, 8)
        check_draft("1/…/development")
        self.resize(66, 15)
        check_draft("1/master/development")
        self.proc.write("ers\r")
        self.wait_for_prompt("2/Users")
        self.proc.write("\x0c")
        self.wait_for(lambda data: data and self.screen.cursor.y == 4 and self.screen.cursor.x == 2)
        self.assertEqual(self.screen.display[1].rstrip(), "2/Users")
        self.assertEqual([s.rstrip() for s in self.screen.display[:5]], ["", "2/Users", "", "", ">"])


if __name__ == "__main__":
    unittest.main()
