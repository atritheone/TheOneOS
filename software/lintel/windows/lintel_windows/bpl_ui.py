"""BPL presentation. Never interpret script data as terminal control sequences."""
import json
import os
import shutil
import sys
import time
from contextlib import contextmanager

from windows_brick import Fault
from .screen import safe, width


def label(value):
    return safe(value).replace("\n", " ").replace("\t", " ")[:1024]


def fit(text, budget):
    if width(text) <= budget:
        return text
    used = 1
    for i, char in enumerate(text):
        used += width(char)
        if used > budget:
            return text[:i] + "…"
    return text


def bar(item, columns, now):
    done, total = item["current"], item["total"]
    if total is None:
        meter = "|/-\\"[int(now * 8) % 4] + " " + str(done)
    else:
        fraction = done / total if total else 1
        size = min(32, max(6, columns // 4))
        n = int(size * fraction)
        meter = "[" + "#" * n + "-" * (size - n) + f"] {done}/{total}"
    title = item["title"]
    if item["message"]:
        title += " · " + item["message"]
    return fit(meter + "  " + title, max(1, columns - 1))


class UI:
    def __init__(self, options):
        self.options = options
        self.active = {}
        self.sequence = 0
        self.run = os.urandom(6).hex()
        self.tty = sys.stderr.isatty() and "events" not in options
        self.live = self.tty and "plain" not in options and os.getenv("TERM") != "dumb"
        self.interactive = self.tty and sys.stdin.isatty() and "unattended" not in options
        self.drawn = 0
        self.last = float("-inf")
        self.window = None
        if "desktop" in options:
            if options & {"events", "unattended"}:
                raise Fault("invalid_options")
            from .bpl_window import Window
            self.window = Window()
            self.interactive = True
            self.live = False

    def clear(self):
        if self.drawn:
            length = min(self.drawn, max(0, shutil.get_terminal_size().columns - 1))
            sys.stderr.write("\r" + " " * length + "\r")
            sys.stderr.flush()
            self.drawn = 0

    def event(self, kind, **fields):
        self.sequence += 1
        if "events" in self.options:
            if kind == "progress":
                total = fields["total"]
                fields["type"] = "progress"
                if total is not None:
                    fields["progress"] = int(fields["current"] * 100 / total) if total else 100
                if not fields["message"]:
                    fields["message"] = fields["title"]
            print(json.dumps(dict(version=1, run=self.run, seq=self.sequence, kind=kind, **fields)),
                  file=sys.stderr, flush=True)

    def message(self, level, text):
        if level in ("debug", "verbose") and not self.options & {"verbose", "debug", "trace"}:
            return
        if "quiet" in self.options and level not in ("warning", "error", "plan"):
            return
        text = safe(text)
        self.event("message", level=level, message=text)
        if self.window:
            self.window.message(level, text)
        elif "events" not in self.options:
            self.clear()
            marks = dict(heading="==", warning="Warning", error="Error", success="OK", plan="Plan")
            prefix = marks.get(level, "")
            line = (prefix + "  " if prefix else "") + text
            if self.live and "NO_COLOR" not in os.environ:
                import ctypes
                from .storage import k
                mode = ctypes.c_uint()
                if k.GetConsoleMode(ctypes.c_void_p(k.GetStdHandle(-12)), ctypes.byref(mode)) and mode.value & 4:
                    color = dict(heading=96, warning=93, error=91, success=92).get(level, 0)
                    line = f"\033[{color}m{line}\033[0m"
            print(line, file=sys.stderr, flush=True)

    def tick(self, force=False):
        now = time.monotonic()
        if not self.active or (not force and now - self.last < .1):
            return
        if self.options & {"no-progress", "quiet"}:
            return
        self.last = now
        item = next(reversed(self.active.values()))
        if self.window and not self.window.cancelled:
            self.window.update(item)
        elif self.live:
            self.clear()
            line = bar(item, shutil.get_terminal_size().columns, now)
            sys.stderr.write("\r" + line)
            sys.stderr.flush()
            self.drawn = width(line)

    def progress(self, action, key, text="", amount=None, parent=None, unit="steps"):
        if action == "start":
            if key in self.active or parent and parent not in self.active:
                raise Fault("invalid_activity", key)
            if amount is not None and (type(amount) is not int or amount < 0):
                raise Fault("invalid_total")
            self.active[key] = dict(id=key, title=label(text), current=0, total=amount,
                                    parent=parent, message="", unit=unit, state="running")
        elif key not in self.active:
            raise Fault("unknown_activity", key)
        item = self.active[key]
        final = action in ("finish", "fail", "cancel")
        if action != "start":
            item["message"] = label(text)
            if final:
                for name, child in list(self.active.items()):
                    if child["parent"] == key:
                        if action == "finish":
                            raise Fault("active_children")
                        self.progress(action, name)
                item["state"] = dict(finish="done", fail="failed", cancel="cancelled")[action]
            else:
                if type(amount) is not int:
                    raise Fault("invalid_position")
                current = amount + (item["current"] if action == "advance" else 0)
                if current < item["current"] or item["total"] is not None and current > item["total"]:
                    raise Fault("invalid_position")
                item["current"] = current
        if final:
            self.clear()
            del self.active[key]
        if self.options & {"quiet", "no-progress"}:
            return
        lifecycle = final or action == "start"
        if lifecycle or "_last" not in item or time.monotonic() - item["_last"] >= .1:
            self.event("progress", **{k: v for k, v in item.items() if not k.startswith("_")})
            if not lifecycle:
                item["_last"] = time.monotonic()
        step = item["current"] * 20 // item["total"] if item["total"] else 0
        if final or not self.live and (lifecycle or step > item.get("_step", 0)):
            item["_step"] = step
            if "events" not in self.options:
                state = item["state"] if lifecycle else f"{step * 5}%"
                self.message("info", f"{item['title']} [{state}] {item['message']}".rstrip())
        self.tick(lifecycle)

    @contextmanager
    def measured(self, ctx, title):
        # Only the calling thread emits activity updates.
        key = "@bytes"
        def update(label, current, total):
            if total is not None and (total < 262144 or current > total):
                return
            if key in self.active and (self.active[key]["current"] >= current or
                                       self.active[key]["total"] != total):
                self.progress("finish", key)
            if key not in self.active:
                parent = next(reversed(self.active), None)
                self.progress("start", key, title, total, parent, "bytes")
            self.progress("set", key, label, current)
        ctx.byte_progress = update
        try:
            yield
        finally:
            ctx.byte_progress = None
            if key in self.active:
                self.progress("fail" if sys.exception() else "finish", key)

    def ask(self, question, choices=(), default=None, private=False, kind="text"):
        if not self.interactive:
            if default is not None and not private:
                return default
            raise Fault("answer_required", label(question))
        self.clear()
        if self.window:
            return self.window.ask(label(question), choices, default, private, kind)
        while True:
            print("\n" + label(question), file=sys.stderr)
            for i, choice in enumerate(choices, 1):
                print(f"  {i}   {label(choice)}", file=sys.stderr)
            if kind == "selection":
                print("Choose one or more numbers separated by commas.", file=sys.stderr)
            prompt = (f"[{label(default)}] " if default is not None else "") + "> "
            if private:
                from getpass import getpass
                answer = getpass(prompt)
            else:
                print(prompt, end="", file=sys.stderr, flush=True)
                answer = input()
            if not answer and default is not None:
                return default
            if not private and answer.casefold() in (":cancel", ":quit"):
                raise Fault("cancelled", status="cancelled")
            if kind == "selection":
                parts = [part.strip() for part in answer.split(",")]
                if all(v.isascii() and v.isdigit() and len(v) < 4 and 1 <= int(v) <= len(choices) for v in parts):
                    selected = {int(v) for v in parts}
                    if len(selected) == len(parts):
                        return [choice for i, choice in enumerate(choices, 1) if i in selected]
                self.message("warning", "Enter distinct listed numbers or :cancel.")
                continue
            if not choices or answer in choices:
                return answer
            if answer.isascii() and answer.isdigit() and len(answer) < 6 and 1 <= int(answer) <= len(choices):
                return choices[int(answer)-1]
            self.message("warning", "Enter a listed choice or :cancel.")

    def close(self, state):
        self.clear()
        while self.active:
            self.progress(state, next(reversed(self.active)))
        if self.window:
            self.window.close()


@contextmanager
def activity(ui, key, title, total=None, unit="steps"):
    ui.progress("start", key, title, total, unit=unit)
    try:
        yield
    except BaseException as error:
        ui.progress("cancel" if isinstance(error, KeyboardInterrupt) else "fail", key)
        raise
    else:
        ui.progress("finish", key)
