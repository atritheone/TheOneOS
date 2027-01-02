"""Signal an interruption to the inline history without storing tool arguments."""

import _winapi as win
import hashlib
import json
import sys


def event_name(key):
    # Some clients only supply a session ID. Never share a global fallback.
    thread, turn = key
    if not turn and not thread:
        return None
    identity = "turn:" + turn if turn else "thread:" + thread
    return "Local\\Lintel.Brick." + hashlib.sha256(identity.encode()).hexdigest()


class Switch:
    """An auto-reset event coalesces any number of intervening calls."""

    def __init__(self, key):
        self.handle = None
        name = event_name(key)
        if name:
            try:
                self.handle = win.CreateEventW(0, False, False, name)
            except OSError:
                pass  # The explicit newPanel argument still works.

    def consume(self):
        """Return None if the listener is unavailable, distinct from a quiet event."""
        if self.handle is None:
            return None
        try:
            return win.WaitForSingleObject(self.handle, 0) == 0
        except OSError:
            self.close()
            return None

    def close(self):
        if self.handle is not None:
            win.CloseHandle(self.handle)
            self.handle = None


def notify(event):
    tool = event.get("tool_name", "")
    if not tool or tool == "mcp__lintel__brick" or tool.endswith("__lintel__brick"):
        return
    # If there is no listening panel, leave no trace for future calls.
    for key in (("", event.get("turn_id")), (event.get("session_id"), "")):
        name = event_name(key)
        if not name:
            continue
        try:
            handle = win.OpenEventW(2, False, name)  # EVENT_MODIFY_STATE
        except OSError:
            continue
        try:
            win.SetEvent(handle)
        finally:
            win.CloseHandle(handle)


if __name__ == "__main__":
    # A display hook has no effect on approval, tool input, or model output.
    try:
        notify(json.load(sys.stdin.buffer))
    except (OSError, ValueError, AttributeError, TypeError, RecursionError):
        pass
