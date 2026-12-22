"""Viewport invariants independent of the Windows integration tests."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "guest"))
from screen import SGR, TEXT, Screen, safe, tier_label, width, wrap


class ViewportTests(unittest.TestCase):
    def test_header_is_never_part_of_scrollback(self):
        screen = Screen((20, 8))
        self.assertEqual(screen.header, 4)
        for i in range(10):
            screen.add(str(i))
        self.assertIn("1/master", screen.frame("1/master"))
        self.assertEqual(screen.visible(), ["7", "8", "9"])
        screen.scroll("pageup")
        self.assertEqual(screen.visible(), ["4", "5", "6", "7"])
        self.assertNotIn("1/master", screen.frame("1/master"))
        screen.scroll("oldest")
        self.assertEqual(screen.visible(), ["0", "1", "2", "3"])
        self.assertIn("2/", screen.frame("2/"))
        screen.scroll("latest")
        self.assertEqual(screen.visible(), ["7", "8", "9"])
        screen.clear()
        self.assertEqual(screen.visible(), [])
        self.assertEqual(screen.back, 0)

    def test_reflow_retains_top_line_and_clamps_history(self):
        screen = Screen((10, 8))
        screen.MAX_ROWS = 12
        for i in range(20):
            screen.add(f"{i:02d}-abcdef")
        screen.scroll("oldest")
        self.assertEqual(screen.visible()[0], "08-abcdef")
        screen.resize((5, 8))
        self.assertLessEqual(screen.count, 12)
        self.assertEqual(screen.visible(), ["14-ab", "cdef", "15-ab", "cdef"])
        screen.scroll("pagedown")
        screen.resize((11, 8))
        self.assertEqual(screen.visible()[0], "15-abcdef")
        screen.scroll("latest")
        self.assertEqual(screen.visible()[-1], "19-abcdef")

    def test_wide_text_styles_and_controls(self):
        self.assertEqual(tier_label("2/文書/abc", 8), "2/…/abc")
        self.assertNotIn("\x1b", tier_label("1/\x1b[2J", 40))
        self.assertEqual(safe("\x1b[H"), "�[H")
        rows = list(wrap(TEXT + "AB界ĆD\tEF", 4))
        self.assertTrue(all(width(SGR.sub("", row)) <= 4 for row in rows))
        self.assertTrue(all(row.startswith(TEXT) for row in rows))
        self.assertEqual([SGR.sub("", row) for row in rows], ["AB界", "ĆD  ", "EF"])

    def test_header_spacing_collapses_before_the_prompt(self):
        for height, title_row in [(2, 0), (3, 1), (4, 1), (5, 1), (24, 1)]:
            screen = Screen((40, height))
            screen.frame("2/")
            self.assertEqual(screen.previous[title_row], TEXT + "2/")
            self.assertIsNone(screen.previous[min(4, height - 1)])
            self.assertGreaterEqual(screen.body, 1)

    def test_bounded_single_line_and_small_windows(self):
        screen = Screen((3, 3))
        screen.MAX_ROWS = 5
        screen.add("abc" * 50)
        self.assertEqual(screen.count, 5)
        screen.scroll("oldest")
        self.assertEqual(screen.visible(), ["abc"])
        screen.resize((50, 15))
        self.assertFalse(screen.back)
        self.assertIn("1/", screen.frame("1/"))
        screen.add("one more")
        self.assertLessEqual(screen.count, screen.MAX_ROWS)


if __name__ == "__main__":
    unittest.main()
