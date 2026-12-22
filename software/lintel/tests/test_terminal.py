"""Drive the installed Lintel prompt through a real Windows pseudoterminal."""

import os
import select
import shutil
import time
import unittest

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
                and cursor.y >= 2
                and cursor.x == 2
                and self.screen.display[cursor.y].startswith("> ")
            )

        self.wait_for(ready)
        self.assertEqual(self.screen.display[0].rstrip(), tier)
        self.assertEqual(self.screen.display[1].rstrip(), "")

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
        # A fixed scrolling region alone can leave the title in place but
        # silently lose everything that has scrolled above the prompt.
        history = ["".join(row[k].data for k in sorted(row)).rstrip() for row in self.screen.history.top]
        self.assertIn("1/master/", history)
        self.assertIn("2/Users/", history)
        self.assertFalse(any(" bytes" in line for line in history if line.startswith("2/")))

    def test_resize_and_clear(self):
        self.directive("ct master then ct development", "1/master/development")
        self.directive("ct 1/master then ct missing-lintel-tier-3639", "1/master")
        self.directive("ct development", "1/master/development")
        self.directive("clear", "1/master/development")
        self.assertEqual(self.screen.cursor.y, 2)
        self.proc.write(" ct 2/Us")

        def check_draft(tier):
            def drawn(data):
                cursor = self.screen.cursor
                return (
                    data
                    and cursor.x == 10
                    and self.screen.display[0].rstrip() == tier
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
        self.wait_for(lambda data: data and self.screen.cursor.y == 2 and self.screen.cursor.x == 2)
        self.assertEqual(self.screen.display[0].rstrip(), "2/Users")
        self.assertEqual([s.rstrip() for s in self.screen.display[1:3]], ["", ">"])


if __name__ == "__main__":
    unittest.main()
