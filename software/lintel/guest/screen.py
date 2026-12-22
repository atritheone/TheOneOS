"""Interactive Brick viewport. Only command and output lines enter scrollback."""

import re
import unicodedata
from collections import deque

ESC = "\x1b"
TEXT = ESC + "[38;2;239;239;239m"
RESET = ESC + "[0m"
ERASE = "\r" + ESC + "[2K"
SGR = re.compile(r"(\x1b\[[0-9;]*m)")
HIDE = ESC + "[?25l"
SHOW = ESC + "[?25h"
ENTER = ESC + "[?1049h" + ESC + "[2J" + ESC + "[H"
LEAVE = RESET + ESC + "[r" + SHOW + ESC + "[?1049l"
SCROLL = {"pageup", "pagedown", "wheelup", "wheeldown", "oldest", "latest"}


def safe(value):
    return "".join(c if c in "\n\t" or c.isprintable() else "�" for c in str(value))


def cells(c):
    return 0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in "FW" else 1


def width(text):
    return len(text) if text.isascii() else sum(map(cells, text))


def tier_label(value, columns):
    """Fit one line, keeping the drive number and the end of long paths."""
    text = safe(value).replace("\n", "�").replace("\t", "�")
    available = max(1, columns - 1)
    if width(text) <= available:
        return text
    prefix = text.partition("/")[0] + "/"
    if width(prefix) + 1 >= available:
        return prefix[:available]
    space = available - width(prefix) - 1
    start = len(text)
    while start and cells(text[start - 1]) <= space:
        space -= cells(text[start - 1])
        start -= 1
    return prefix + "…" + text[start:]


def wrap(line, columns):
    """Wrap trusted styling by display cells, including styling at a page boundary."""
    if "\t" not in line and width(SGR.sub("", line)) <= columns:
        yield line
        return
    parts = []
    ink = weight = ""
    used = 0
    for token in SGR.split(line):
        if token.startswith(ESC):
            if token == RESET:
                ink = weight = ""
            elif token in ("\x1b[1m", "\x1b[22m"):
                weight = token
            else:
                ink = token
            parts.append(token)
            continue
        for char in token:
            count = cells(char)
            if used and used + count > columns:
                yield "".join(parts)
                parts = [ink, weight]
                used = 0
            if char == "\t":
                count = min(columns - used, 8 - used % 8)
                char = " " * count
            if count > columns:
                char, count = "�", 1
            parts.append(char)
            used += count
    yield "".join(parts)


class Screen:
    """Keep a bounded transcript and a separate title and editable prompt."""

    HEADER_TOP = 1
    HEADER_GAP = 2
    MAX_ROWS = 10_000
    MAX_CHARS = 4 * 1024 * 1024

    def __init__(self, size):
        self.columns, self.height = size
        self.clear()

    def clear(self):
        self.lines = deque()
        self.count = self.chars = self.back = self.evicted = 0
        self.previous = None

    @property
    def header(self):
        return min(self.HEADER_TOP + 1 + self.HEADER_GAP, max(0, self.height - 1))

    @property
    def body(self):
        return self.height - self.header

    @property
    def limit(self):
        # The live prompt occupies one row at the end of the transcript.
        return max(0, self.count + 1 - self.body)

    def add(self, line):
        # Bound even a single enormous line on a narrow terminal.
        rows = deque(wrap(line, self.columns), maxlen=self.MAX_ROWS)
        if len(rows) == self.MAX_ROWS or len(line) > self.MAX_CHARS:
            for row in rows:
                self._append(row, [row])
        else:
            self._append(line, list(rows))

    def _append(self, line, rows):
        self.lines.append((line, rows))
        self.count += len(rows)
        self.chars += len(line)
        while self.count > self.MAX_ROWS or self.chars > self.MAX_CHARS:
            old, removed = self.lines.popleft()
            self.count -= len(removed)
            self.evicted += len(removed)
            self.chars -= len(old)
        self.back = 0

    def resize(self, size):
        if size == (self.columns, self.height):
            return
        # Anchor the first visible logical line while reading old output.
        reading = self.back > 0
        start = self.limit - self.back
        old_width = self.columns
        self.columns, self.height = size
        if self.columns != old_width:
            old = self.lines
            self.clear()
            anchor = None
            for line, rows in old:
                if anchor is None and start < len(rows):
                    anchor = self.evicted + self.count + start * old_width // self.columns
                start -= len(rows)
                self.add(line)
            start = max(0, (anchor or 0) - self.evicted)
        self.back = min(self.limit, max(0, self.limit - start)) if reading else 0
        self.previous = None

    def scroll(self, key):
        page = max(1, self.body - 1)
        amount = {
            "pageup": page,
            "pagedown": -page,
            "wheelup": 3,
            "wheeldown": -3,
            "oldest": self.limit,
            "latest": -self.limit,
        }
        self.back = max(0, min(self.limit, self.back + amount[key]))

    def visible(self):
        skip = max(0, self.back - 1)
        remaining = self.body if self.back else self.body - 1
        result = []
        for _, rows in reversed(self.lines):
            if not remaining:
                break
            if skip >= len(rows):
                skip -= len(rows)
                continue
            end = len(rows) - skip
            take = min(remaining, end)
            result.extend(reversed(rows[end - take : end]))
            remaining -= take
            skip = 0
        return list(reversed(result))

    def frame(self, tier):
        body = self.visible()
        title = [""] * self.header
        if title:
            title[min(self.HEADER_TOP, len(title) - 1)] = TEXT + tier_label(tier, self.columns)
        rows = title + body + [""] * (self.body - len(body))
        # Only change the header when the path or terminal geometry changed.
        out = [HIDE]
        if self.previous is None:
            out.append(ESC + f"[{self.header + 1};{self.height}r" if self.body > 1 else ESC + "[r")
        for i, row in enumerate(rows):
            if self.previous is None or self.previous[i] != row:
                out.extend((ESC + f"[{i + 1};1H", ERASE, row, RESET))
        self.previous = rows
        if not self.back:
            prompt = self.header + len(body)
            # Editing overwrites this row outside of frame().
            rows[prompt] = None
            out.extend((ESC + f"[{prompt + 1};1H", ERASE, SHOW))
        return "".join(out)
