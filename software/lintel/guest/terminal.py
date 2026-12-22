"""The Brick prompt on a VT terminal. Piped output never carries styling."""

import base64
import codecs
import contextlib
import fcntl
import io
import os
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import termios
import tty
from pathlib import Path

from brickcore import entry
from brickcore.approvals import quote
from brickcore.context import Fault, result
from brickcore.journal import Change
from brickcore.language import tokens
from host import history
from operations import invocation
from screen import (
    ENTER,
    ERASE,
    ESC,
    LEAVE,
    RESET,
    SCROLL,
    SGR,
    TEXT,
    Screen,
    safe,
    width,
)

HINT = ESC + "[38;2;106;106;106m"
RED = ESC + "[38;2;255;0;0m"
BOLD = ESC + "[1m"
NORMAL = ESC + "[22m"
KEYS = {
    "[A": "up",
    "[B": "down",
    "[C": "right",
    "[D": "left",
    "OA": "up",
    "OB": "down",
    "OC": "right",
    "OD": "left",
    "[H": "home",
    "[F": "end",
    "OH": "home",
    "OF": "end",
    "[3~": "delete",
    "[1~": "home",
    "[4~": "end",
    "[1;5D": "prev",
    "[1;5C": "next",
    "[5~": "pageup",
    "[6~": "pagedown",
    "[1;5H": "oldest",
    "[1;5F": "latest",
    "[200~": "paste",
    "[201~": "endpaste",
}


def emit(text):
    sys.stdout.write(text)
    sys.stdout.flush()


@contextlib.contextmanager
def resize_events():
    # A resize can arrive while read() is waiting for a key. Defer terminal
    # writes to the input loop so a signal cannot corrupt a partial redraw.
    reader, writer = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)

    def wake(*_):
        with contextlib.suppress(BlockingIOError):
            os.write(writer, b"r")

    prior = signal.signal(signal.SIGWINCH, wake)
    try:
        yield reader
    finally:
        signal.signal(signal.SIGWINCH, prior)
        os.close(writer)
        os.close(reader)


def keys(resize=None):
    decoder = codecs.getincrementaldecoder("utf8")("replace")
    pending = ""
    while True:
        if not pending:
            if resize is not None and resize in select.select([0, resize], [], [])[0]:
                os.read(resize, 4096)
                yield "resize"
                continue
            part = os.read(0, 4096)
            if not part:
                yield "eof"
                return
            pending = decoder.decode(part)
            if not pending:
                continue
        c, pending = pending[0], pending[1:]
        if c != ESC:
            yield c
            continue
        sequence = ""
        while len(sequence) < 24:
            if not pending:
                if not select.select([0], [], [], 0.05)[0]:
                    break
                pending = decoder.decode(os.read(0, 64))
                if not pending:
                    break
            sequence, pending = sequence + pending[0], pending[1:]
            if sequence not in ("[", "O") and "@" <= sequence[-1] <= "~":
                break
        mouse = re.fullmatch(r"\[<(\d+);\d+;\d+[Mm]", sequence)
        if mouse:
            button = int(mouse[1]) & ~28
            yield {64: "wheelup", 65: "wheeldown"}.get(button, "ignore")
        else:
            yield KEYS.get(sequence, "ignore")


@contextlib.contextmanager
def prompt():
    old = termios.tcgetattr(0)
    try:
        tty.setraw(0, termios.TCSANOW)
        emit("\x1b[?1006h\x1b[?1000h\x1b[?2004h")
        yield
    finally:
        termios.tcsetattr(0, termios.TCSANOW, old)
        emit(RESET + "\x1b[?2004l\x1b[?1000l\x1b[?1006l")


class Console:
    def __init__(self, engine):
        self.engine = engine
        self.ctx = engine.ctx
        self.host = self.ctx.host
        self.terminal = sys.stdout.isatty()
        self.path = Path(self.host.HISTFILE)
        self.history = history(self.path) if self.ctx.gui else []
        self.keys = keys()
        self.screen = Screen(shutil.get_terminal_size((80, 24))) if self.terminal and self.ctx.gui else None
        self.batching = False

    def remember(self, text):
        if not text or text.startswith(" ") or text in ("clear history", "exit", "log out"):
            return
        with (self.path.parent / "history.lock").open("ab") as guard:
            fcntl.flock(guard, fcntl.LOCK_EX)
            values = history(self.path)
            if not values or values[-1] != text:
                values.append(text)
            self.history = values[-2000:]
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text("\n".join(self.history) + "\n", encoding="utf-8")
            tmp.replace(self.path)

    def write(self, value, colour=None, *, bold=False):
        if not self.terminal:
            print(value, file=sys.stderr if colour == self.host.ERRORCOLOUR else sys.stdout, flush=True)
            return
        ink = RED if colour == self.host.ERRORCOLOUR else TEXT
        self.output(ink + (BOLD if bold else "") + safe(value) + RESET + "\n")

    def redraw(self):
        self.screen.resize(shutil.get_terminal_size((80, 24)))
        emit(self.screen.frame(self.ctx.display()))

    def output(self, text):
        if not self.screen:
            emit(text)
            return
        # Only our own SGR styling can reach the screen. File contents
        # and directive data have already passed through safe().
        text = text.removeprefix(ERASE).replace("\r", "").removesuffix("\n")
        for line in text.split("\n"):
            self.screen.add(line)
        if not self.batching:
            self.redraw()

    @contextlib.contextmanager
    def batch(self):
        self.batching = True
        try:
            yield
        finally:
            self.batching = False
            if self.screen:
                self.redraw()

    def view(self, ctx, name):
        # The same One OS Pillow build as Viewer. A VT cell holds two pixels
        # using the foreground and background of an upper half block.
        from PIL import Image, ImageOps

        terminal = shutil.get_terminal_size((80, 24))
        # Leave a row each for the result and the next prompt.
        rows = self.screen.body if self.screen else terminal.lines
        frame = (max(1, min(240, terminal.columns - 1)), max(2, min(240, (rows - 2) * 2)))
        raw = ctx.read(ctx.resolve(name))
        try:
            with Image.open(io.BytesIO(raw)) as image:
                if image.width * image.height > 32_000_000:
                    raise Fault("image_too_large")
                image.thumbnail(frame)
                image = ImageOps.exif_transpose(image).convert("RGBA")
                canvas = Image.new("RGB", (image.width, image.height + image.height % 2))
                canvas.paste(image, mask=image.getchannel("A"))
        except (Image.DecompressionBombError, OSError, ValueError) as error:
            raise Fault("invalid_image") from error
        pixels = canvas.load()
        rows = []
        for y in range(0, canvas.height, 2):
            cells = []
            for x in range(canvas.width):
                r, g, b = pixels[x, y]
                r2, g2, b2 = pixels[x, y + 1]
                cells.append(f"\x1b[38;2;{r};{g};{b};48;2;{r2};{g2};{b2}m▀")
            rows.append("".join(cells) + RESET)
        self.output("\n".join(rows) + "\n")
        return result(code="displayed")

    def copy(self, text):
        raw = text.encode("utf-8")
        if len(raw) > 65536:
            raise Fault("clipboard_limit")
        emit(ESC + "]52;c;" + base64.b64encode(raw).decode("ascii") + "\x07")

    def clear(self):
        if self.screen:
            self.screen.clear()
            self.redraw()
        elif self.terminal:
            emit(ESC + "[2J" + ESC + "[H")

    def suggest(self, text):
        if not text:
            return ""
        proposal = next((s for s in reversed(self.history) if s.startswith(text) and len(s) > len(text)), "")
        if proposal:
            return proposal[len(text) :]
        names = self.ctx.language.by_name
        return next((n[len(text) :] for n in names if n.startswith(text.casefold())), "")

    def complete(self, left, right):
        language = self.ctx.language
        words = list(tokens(left, partial=True))
        last = max((i for i, w in enumerate(words) if w.key in language.links), default=-1)
        start = words[last].end if last >= 0 else 0
        if last >= 0 and words[last].key != ";" and start == len(left):
            return left + (" " if not right else ""), []
        prefix = left[start:].lstrip()
        proposals = language.complete(left)
        choices = [n for n in proposals if n.startswith(prefix.casefold())]
        if choices:
            common = os.path.commonprefix(choices)
            if len(common) > len(prefix) or len(choices) == 1:
                gap = " " if len(choices) == 1 and not right else ""
                return left[: len(left) - len(prefix)] + common + gap, []
            return left, choices
        words = words[last + 1 :]
        spec, count = language.head(words)
        if not spec or not words:
            return left, []
        if words[-1].end < len(left):
            return left, proposals
        if len(words) <= count or (right and not right[0].isspace() and right[0] != ";"):
            return left, []
        token = words[-1]
        base, slash, name = token.text.rpartition("/")
        folder = self.ctx.resolve(base + slash if slash else ".")
        paths = []
        with os.scandir(folder) as entries:
            for item in entries:
                if (
                    not item.name.casefold().startswith(name.casefold())
                    or not item.name.isprintable()
                    or self.ctx.omit_entry(folder, item)
                ):
                    continue
                paths.append(base + slash + item.name + ("/" if item.is_dir(follow_symlinks=False) else ""))
                if len(paths) > 256:
                    return left, ["Type more of the name"]
        if len(paths) == 1:
            return left[: token.start] + quote(paths[0]), []
        if paths:
            common = os.path.commonprefix(paths)
            if (
                len(common) > len(token.text)
                and not token.quoted
                and common.casefold() not in language.links
                and all(c.isalnum() or c in "._-/" for c in common)
            ):
                return left[: token.start] + common, []
        return left, sorted(paths, key=str.casefold)

    def heads(self, text):
        language = self.ctx.language
        words = list(tokens(text, partial=True))
        start = 0
        for i in range(len(words) + 1):
            if i == len(words) or words[i].key in language.links:
                spec, count = language.head(words[start:i])
                if spec:
                    yield words[start].start, words[start + count - 1].end
                start = i + 1

    def draw(self, text, pos, *, final=False):
        # Horizontally scroll only the input while editing. Show the entire
        # original line in scrollback on Enter, even after a terminal resize.
        cells = max(1, shutil.get_terminal_size((80, 24)).columns - 3)
        start, end = 0, len(text)
        hint = ""
        if not final:
            if pos == len(text):
                hint = self.suggest(text)
            if len(text) * 2 > cells:
                size = width(text[:pos])
                while start < pos and size >= cells:
                    size -= width(text[start])
                    start += 1
                end = pos
                while end < len(text) and size + width(text[end]) <= cells:
                    size += width(text[end])
                    end += 1
            room = max(0, cells - width(text[start:end]))
            hint = hint[:room]
            while width(hint) > room:
                hint = hint[:-1]
        styled = text[start:end]
        with contextlib.suppress(Fault):
            for a, b in reversed(list(self.heads(text))):
                if a < end and b > start:
                    a, b = max(a - start, 0), min(b, end) - start
                    styled = styled[:a] + BOLD + styled[a:b] + NORMAL + styled[b:]
        line = ERASE + TEXT + "> " + styled + HINT + hint + RESET
        if final:
            self.output(line + "\r\n")
        else:
            emit(line + "\r" + ESC + f"[{2 + width(text[start:pos])}C")

    def read(self):
        text, draft = "", ""
        index, pos = len(self.history), 0
        pasting = False
        with prompt():
            self.draw("", 0)
            for key in self.keys:
                if key == "eof":
                    return None
                if key == "resize":
                    if self.screen:
                        self.redraw()
                        if not self.screen.back:
                            self.draw(text, pos)
                    continue
                if key == "ignore":
                    continue
                if self.screen and key in SCROLL and not pasting:
                    self.screen.scroll(key)
                    self.redraw()
                    if not self.screen.back:
                        self.draw(text, pos)
                    continue
                if self.screen and self.screen.back:
                    self.screen.scroll("latest")
                    self.redraw()
                if key == "paste":
                    pasting = True
                    continue
                if key == "endpaste":
                    pasting = False
                elif pasting:
                    if len(text) < 8192 and len(key) == 1 and (key.isprintable() or key.isspace()):
                        text = text[:pos] + (" " if key.isspace() else key) + text[pos:]
                        pos += 1
                    continue
                elif key in ("\r", "\n"):
                    self.draw(text, pos, final=True)
                    return text
                elif key == "\x03":
                    self.output(ERASE + "> ^C\r\n")
                    return ""
                elif key == "\x04" and not text:
                    return None
                elif key == "\x0c":
                    self.clear()
                elif key in ("left", "\x02"):
                    pos = max(0, pos - 1)
                elif key in ("right", "\x06"):
                    if pos == len(text):
                        text += self.suggest(text)
                        pos = len(text)
                    else:
                        pos += 1
                elif key in ("home", "\x01"):
                    pos = 0
                elif key in ("end", "\x05"):
                    pos = len(text)
                elif key == "prev":
                    while pos and text[pos - 1].isspace():
                        pos -= 1
                    while pos and not text[pos - 1].isspace():
                        pos -= 1
                elif key == "next":
                    while pos < len(text) and not text[pos].isspace():
                        pos += 1
                    while pos < len(text) and text[pos].isspace():
                        pos += 1
                elif key in ("up", "down", "\x10", "\x0e"):
                    if index == len(self.history):
                        draft = text
                    index = min(len(self.history), max(0, index + (-1 if key in ("up", "\x10") else 1)))
                    text = safe(self.history[index])[:8192] if index < len(self.history) else draft
                    pos = len(text)
                elif key in ("\x7f", "\b") and pos:
                    text, pos = text[: pos - 1] + text[pos:], pos - 1
                elif key in ("delete", "\x04"):
                    text = text[:pos] + text[pos + 1 :]
                elif key == "\x15":
                    text, pos = text[pos:], 0
                elif key == "\x0b":
                    text = text[:pos]
                elif key == "\x17" and pos:
                    prev = text[:pos].rstrip().rfind(" ") + 1
                    text, pos = text[:prev] + text[pos:], prev
                elif key == "\t":
                    with contextlib.suppress(Fault, OSError):
                        left, choices = self.complete(text[:pos], text[pos:])
                        if choices:
                            self.output(ERASE + safe("   ".join(choices[:60])) + "\r\n")
                        if len(left) + len(text) - pos <= 8192:
                            text, pos = left + text[pos:], len(left)
                elif len(key) == 1 and key.isprintable() and len(text) < 8192:
                    text = text[:pos] + key + text[pos:]
                    pos += 1
                self.draw(text, pos)

    def foreground(self, arguments, options):
        # Keep all three terminal handles intact. Only program writes go
        # into the transcript, never keystrokes or terminal echo.
        reader, writer = socket.socketpair()
        with reader, writer:
            fd = writer.fileno()
            command = invocation(["--transcript", str(fd), *arguments])
            with subprocess.Popen(command, pass_fds=(fd,), **options) as program:
                writer.close()
                try:
                    self.record_program(program, reader)
                    return program.wait()
                except KeyboardInterrupt:
                    program.kill()
                    raise Fault("cancelled", status="cancelled") from None
                except BaseException:
                    program.kill()
                    raise

    def record_program(self, program, reader):
        decoder = codecs.getincrementaldecoder("utf8")("replace")
        tail = ""

        def record(line):
            self.screen.add(safe(SGR.sub("", line.removesuffix("\r").rsplit("\r", 1)[-1])))

        try:
            while True:
                if not select.select([reader], [], [], 0.1)[0]:
                    if program.poll() is not None:
                        break
                    continue
                data = reader.recv(65536)
                if not data:
                    break
                *lines, tail = (tail + decoder.decode(data)).split("\n")
                for line in lines:
                    record(line)
                if len(tail) > 65536:
                    record(tail)
                    tail = ""
        finally:
            tail += decoder.decode(b"", final=True)
            if tail:
                record(tail)
            self.screen.previous = None
            self.redraw()

    def edit(self, ctx, name):
        path = ctx.resolve(name, write=True)
        old = ctx.read(path).decode("utf-8") if path.is_file() else ""
        if old:
            self.write(old.rstrip("\n"))
        self.write("> Type lines to append. Save with a single dot or cancel with Ctrl+C.")
        lines = []
        try:
            while True:
                line = input()
                if self.screen:
                    self.screen.add(safe(line))
                    self.screen.previous = None
                if line == ".":
                    break
                lines.append(line)
        except (KeyboardInterrupt, EOFError):
            raise Fault("cancelled", status="cancelled") from None
        if not lines:
            return result(code="unchanged")
        tx = Change(ctx, "write")
        tx.put(path, (old + "\n".join(lines) + "\n").encode(), replace=True)
        return tx.finish()

    @contextlib.contextmanager
    def follow_keys(self):
        if not self.terminal or not sys.stdin.isatty():
            yield None
            return
        # Raw input disables the terminal's Ctrl+S flow control while following.
        old = termios.tcgetattr(0)
        try:
            tty.setraw(0, termios.TCSANOW)

            def stopped():
                if not select.select([0], [], [], 0)[0]:
                    return False
                data = os.read(0, 64)
                return not data or b"\x13" in data or b"\x03" in data

            yield stopped
        finally:
            termios.tcsetattr(0, termios.TCSANOW, old)

    def submit(self, text):
        reply = self.engine.run(text)
        if self.host.exit:
            return 0
        reply = entry.human_reply(self.engine, reply)
        # Plain foreground programs keep their two byte streams and exit
        # code when a Windows process calls Lintel. JSON always uses receipts.
        steps = reply["steps"]
        if (
            not self.ctx.gui
            and len(steps) == 1
            and steps[0]["directive"] == "run"
            and reply["code"] in ("exited", "nonzero_exit")
            and reply["status"] != "partial"
        ):
            for row in reply["items"]:
                target = sys.stderr if row["stream"] == "stderr" else sys.stdout
                if target.isatty():
                    print(safe(row.get("text", "[binary output]")), end="", file=target, flush=True)
                else:
                    raw = row["text"].encode() if "text" in row else base64.b64decode(row["base64"])
                    target.buffer.write(raw)
                    target.buffer.flush()
            return steps[0].get("exit") or 0
        with self.batch():
            self.render(reply)
        if reply["status"] == "ok":
            return 0
        if not reply["steps"] and reply["status"] == "failed":
            return 2
        return {"denied": 3, "timed_out": 4, "cancelled": 5, "needs_approval": 6}.get(reply["status"], 1)

    def render(self, reply):
        if reply["code"] == "drives":
            for row in reply["items"]:
                self.write(
                    f"{row['path']}   {row['windows'] or '  '}   {row['label']}   {row['filesystem']}"
                    + ("   (local edits)" if row.get("local_edits") else "")
                )
        else:
            columns = shutil.get_terminal_size((110, 24)).columns - 1 if self.terminal else 110
            entry.render(self.host, reply, context=self.ctx, columns=columns)

    def interact(self):
        if not self.screen:
            return self.loop()
        with resize_events() as resize:
            self.keys = keys(resize)
            try:
                emit(ENTER)
                self.redraw()
                return self.loop()
            finally:
                emit(LEAVE)

    def loop(self):
        self.host.services.start(self)
        while not self.host.exit:
            try:
                text = self.read()
                if text is None:
                    break
                if not text.strip():
                    continue
                self.remember(text)
                self.submit(text)
            except KeyboardInterrupt:
                self.write("^C")
            except (OSError, Fault) as error:
                self.write("> " + str(error), colour=self.host.ERRORCOLOUR)
        return 0
