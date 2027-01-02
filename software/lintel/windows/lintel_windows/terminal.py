"""The Brick prompt on a VT terminal. Piped output never carries styling."""

import base64
import contextlib
from .storage import exclusive
import io
import os
import re
import shutil
import sys
import secrets
import ctypes
import msvcrt
from .storage import BAD, k
from pathlib import Path

import windows_brick as brick
from windows_brick import Change, Fault, quote, result, tokens
from .host import history
from .screen import ENTER, ERASE, ESC, LEAVE, RESET, SCROLL, TEXT, Screen, safe, width

HINT = ESC + "[38;2;106;106;106m"
RED = ESC + "[38;2;255;0;0m"
BOLD = ESC + "[1m"
# VT has no intermediate font weight. Soften bold for connectors.
SEMIBOLD = BOLD + ESC + "[38;2;200;200;200m"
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
def raw():
    handle = ctypes.c_void_p(msvcrt.get_osfhandle(0))
    mode = ctypes.c_uint()
    if not k.GetConsoleMode(handle, ctypes.byref(mode)) or not k.SetConsoleMode(handle, 0x280):
        raise ctypes.WinError()
    try:
        yield
    finally:
        k.SetConsoleMode(handle, mode.value)


def read_input(wait):
    import time

    until = time.monotonic() + wait
    while not msvcrt.kbhit():
        if time.monotonic() >= until:
            return ""
        time.sleep(0.008)
    c = msvcrt.getwch()
    if c in ("\0", "\xe0"):
        return {
            "H": "\x1b[A",
            "P": "\x1b[B",
            "K": "\x1b[D",
            "M": "\x1b[C",
            "I": "\x1b[5~",
            "Q": "\x1b[6~",
            "G": "\x1b[H",
            "O": "\x1b[F",
            "S": "\x1b[3~",
        }.get(msvcrt.getwch(), "")
    if 0xD800 <= ord(c) <= 0xDBFF:
        return (c + msvcrt.getwch()).encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
    return c


def keys():
    size = os.get_terminal_size()
    pending = ""
    while True:
        if size != os.get_terminal_size():
            size = os.get_terminal_size()
            yield "resize"
        if not pending:
            pending = read_input(0.07)
            if not pending:
                continue
        c, pending = pending[0], pending[1:]
        if c != ESC:
            yield c
            continue
        sequence = ""
        while len(sequence) < 24:
            if not pending:
                pending = read_input(0.04)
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
    with raw():
        try:
            emit("\x1b[?1006h\x1b[?1000h\x1b[?2004h")
            yield
        finally:
            emit(RESET + "\x1b[?2004l\x1b[?1000l\x1b[?1006l")


def history_stream(path, *, lock=False):
    """Keep the same account's history usable across elevated and ordinary prompts."""
    from .execution import checked
    from .files import check_handle
    from .quick import identity

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [("size", ctypes.c_ulong), ("descriptor", ctypes.c_void_p), ("inherit", ctypes.c_int)]

    # An elevated token can default to Administrators as owner. OWNER RIGHTS
    # alone then excludes the same user's ordinary token after the next save.
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    sid = ctypes.c_wchar_p()
    checked(adv.ConvertSidToStringSidW(identity(os.getpid())[0], ctypes.byref(sid)))
    try:
        acl = f"O:{sid.value}D:P(A;;FA;;;SY)(A;;FA;;;BA)(A;;FA;;;{sid.value})"
    finally:
        k.LocalFree(sid)
    descriptor = ctypes.c_void_p()
    checked(adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(acl, 1, ctypes.byref(descriptor), None))
    try:
        attrs = SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False)
        # OPEN_ALWAYS for the shared lock. CREATE_NEW for a private replacement.
        h = k.CreateFileW(str(path), 0x40000000, 3 if lock else 0, ctypes.byref(attrs),
                          4 if lock else 1, 0x00200080, None)
        if h == BAD:
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        k.LocalFree(descriptor)
    try:
        check_handle(h)
        fd = msvcrt.open_osfhandle(h, os.O_WRONLY | os.O_BINARY | os.O_NOINHERIT)
    except BaseException:
        k.CloseHandle(h)
        raise
    return os.fdopen(fd, "wb" if lock else "w", encoding=None if lock else "utf-8")


class Console:
    def __init__(self, engine):
        self.engine = engine
        self.ctx = engine.ctx
        self.host = self.ctx.host
        self.aliases = getattr(self.ctx, "aliases", None)
        self.terminal = sys.stdout.isatty()
        self.path = Path(self.host.HISTFILE)
        self.history = []
        self.save_history = True
        if self.ctx.gui:
            try:
                self.history = history(self.path)
            except (OSError, UnicodeError):
                # An unreadable history is not an empty one. Never overwrite it.
                self.save_history = False
        self.keys = keys()
        self.screen = Screen(shutil.get_terminal_size((80, 24))) if self.terminal and self.ctx.gui else None
        self.batching = False

    def remember(self, text):
        if (not text or text.startswith(" ") or text in ("clear history", "exit", "log out")
                or "\n" in text or "\r" in text or len(text) > 8192
                or re.search(r"\b(?:set|with)\s+environment\b", text, re.I)):
            return
        if self.aliases:
            text = self.aliases.sentence(text)
            if text == self.aliases.name("clear history"):
                return
        if self.save_history:
            try:
                self.store_history(text)
                return
            except (OSError, UnicodeError, Fault):
                self.save_history = False
                self.write("Cannot save history. Keeping commands in this session only.")
        self.append_history(self.history, text)

    def append_history(self, values, text):
        if not values or values[-1] != text:
            values.append(text)
        self.history = values[-2000:]

    def store_history(self, text):
        with history_stream(self.path.parent / "history.lock", lock=True) as guard:
            exclusive(guard)
            self.append_history(history(self.path), text)
            tmp = self.path.with_name(f"history-{secrets.token_hex(12)}.tmp")
            stream = history_stream(tmp)
            try:
                with stream:
                    stream.write("\n".join(self.history) + "\n")
                os.replace(tmp, self.path)
            finally:
                tmp.unlink(missing_ok=True)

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
        # The same Pillow build as Viewer on The One OS. A VT cell holds two pixels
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
        if self.aliases:
            names = dict.fromkeys(map(self.aliases.name, names))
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
        if self.aliases:
            choices = list(dict.fromkeys(map(self.aliases.completion, choices)))
            proposals = list(dict.fromkeys(map(self.aliases.completion, proposals)))
        if choices:
            common = os.path.commonprefix(choices)
            if self.aliases and len(choices) > 1 and not common.startswith(prefix.casefold()):
                return left, choices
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
        base, slash, name = token.text.replace("\\", "/").rpartition("/")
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
                and all(c.isalnum() or c in "._-/:" for c in common)
            ):
                return left[: token.start] + common, []
        return left, sorted(paths, key=str.casefold)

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
        parts = []
        for left, right, bold, semi in brick.promptstylespans(text, language=self.ctx.language, paths=False):
            if right <= start or left >= end:
                continue
            part = text[max(start, left):min(end, right)]
            if bold:
                part = BOLD + part + NORMAL
            elif semi:
                part = SEMIBOLD + part + NORMAL + TEXT
            parts.append(part)
        styled = "".join(parts)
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
                    if len(text) < brick.LIMITS["text_characters"] and len(key) == 1 and (key.isprintable() or key.isspace()):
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
                    text = safe(self.history[index])[:brick.LIMITS["text_characters"]] if index < len(self.history) else draft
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
                        if len(left) + len(text) - pos <= brick.LIMITS["text_characters"]:
                            text, pos = left + text[pos:], len(left)
                elif len(key) == 1 and key.isprintable() and len(text) < brick.LIMITS["text_characters"]:
                    text = text[:pos] + key + text[pos:]
                    pos += 1
                self.draw(text, pos)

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
        with raw():
            yield lambda: read_input(0) in ("\x13", "\x03")

    def submit(self, text, *, upload=None):
        reply = self.engine.run(text, **({"upload": upload} if upload else {}))
        return self.display(reply)

    def display(self, reply):
        if self.host.exit:
            return 0
        if reply.get("schema") == "native.v1" and not self.ctx.gui:
            while True:
                row = reply["items"][0]
                for key, target in (("stdout", sys.stdout), ("stderr", sys.stderr)):
                    if target.isatty():
                        value = "[binary output]" if key+"_base64" in row else row[key]
                        print(safe(value), end="", file=target, flush=True)
                    else:
                        raw = (base64.b64decode(row[key+"_base64"]) if key+"_base64" in row
                               else row[key].encode(row.get(key+"_encoding", "utf-8")))
                        target.buffer.write(raw)
                        target.buffer.flush()
                if not reply["next"]:
                    if reply["status"] != "ok" and reply["code"] != "nonzero_exit":
                        print("lintel:", reply["code"], file=sys.stderr)
                        return 4 if reply["code"] == "timed_out" else 1
                    return row["exit"] or 0
                reply = self.engine.run(op="page", cursor=reply["next"])
                if reply.get("schema") != "native.v1":
                    print("lintel:", reply["code"], file=sys.stderr)
                    return 1
        reply = brick.human_reply(self.engine, reply)
        if (not self.ctx.gui and not sys.stdout.isatty() and reply.get("schema") == "text.v1"
                and reply["status"] == "ok" and not reply.get("pending_changes")
                and reply["steps"][-1]["directive"] in ("format as", "emit", "parse as", "parse input as", "show time")):
            for row in reply["items"]:
                sys.stdout.buffer.write(row["text"].encode("utf-8"))
            sys.stdout.buffer.flush()
            return 0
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
            self.render(self.aliases.present(reply) if self.aliases else reply)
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
            brick.render(self.host, reply, context=self.ctx, columns=columns)

    def interact(self):
        if not self.screen:
            return self.loop()
        handle = ctypes.c_void_p(msvcrt.get_osfhandle(1))
        mode = ctypes.c_uint()
        if not k.GetConsoleMode(handle, ctypes.byref(mode)) or not k.SetConsoleMode(handle, mode.value | 5):
            raise ctypes.WinError()
        try:
            try:
                emit(ENTER)
                self.redraw()
                return self.loop()
            finally:
                emit(LEAVE)
        finally:
            k.SetConsoleMode(handle, mode.value)

    def loop(self):
        self.host.services.start(self)
        if not self.save_history:
            self.write("Cannot read saved history. Keeping commands in this session only.")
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
