"""Verify the documented JSONL client with real T1OS session frames over the test mailbox."""

import base64
import json
import sys
import time
from collections import deque
from contextlib import contextmanager

from choices import read_choice, transfer_choice
from client import BrickClient, checked
from guest import Guest, uid
from review import OutsideRequest, Transfer


class Mailbox:
    """Repack the broker's already-decoded JSON objects as complete wire lines."""

    def __init__(self, guest):
        self.guest = guest
        self.queue = deque()
        self.post("start")

    def post(self, op, **fields):
        if self.guest.sid:
            fields["session"] = self.guest.sid
        r = self.guest.transport(control=op, **fields)
        if not self.guest.sid:
            self.guest.sid = r["session"]
        # The broker can return a session handle before the ready event.
        self.queue.extend(r.get("events", ()))
        if r.get("exited") and not self.queue:
            raise EOFError("No further replies")

    def readline(self, limit):
        end = time.monotonic() + 65
        while not self.queue:
            if time.monotonic() >= end:
                raise TimeoutError("No event")
            self.post("poll")
        raw = json.dumps(self.queue.popleft(), ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
        if len(raw) > limit:
            raise ValueError("Oversized frame")
        return raw

    def write(self, data):
        self.post("send", frame=json.loads(data))
        return len(data)

    def flush(self):
        pass


@contextmanager
def connect(exchange):
    guest = Guest(exchange)
    try:
        stream = Mailbox(guest)
        with BrickClient(stream, stream) as shell:
            yield shell
    finally:
        guest.__exit__()


def run(exchange):
    with connect(exchange) as shell:
        location = "1/master/development/BrickClient" + uid()
        checked(shell.submit("create tier " + location + " then change tier " + location))
        raw = bytes(range(256)) * 180
        handle = shell.upload(raw)
        checked(shell.submit("save bytes to example.bin from input", upload=handle))
        reply = checked(shell.call({"id": "files.read", "args": {"path": "example.bin", "format": "bytes"}}))
        assert base64.b64decode(reply["items"][0]["base64"]) == raw
        assert "also" in shell.hello["links"]
        text = "read example.bin from byte 1 to 3 also hash example.bin"
        digest = shell.hello["catalogue"]
        allowed = [text, "hash example.bin"]
        try:
            read_choice(text + " then create marker", allowed, digest=digest)
        except OutsideRequest:
            pass
        else:
            raise AssertionError("A model added an unrequested effect to the read")
        selected = read_choice(text.replace("example.bin", '"example.bin"'), allowed, digest=digest)
        first = checked(shell.call(selected, cwd=location, page_rows=1))
        replies = list(shell.pages(first))
        assert len(replies) == 2
        combined = checked(
            shell.call(
                {
                    "steps": [
                        {"id": "files.read", "args": {"path": "example.bin", "byte": 1, "end": 3}},
                        {"id": "files.hash", "link": "also", "args": {"path": "example.bin"}},
                    ]
                }
            )
        )
        assert [p["items"][0] for p in replies] == combined["items"]
        assert all(p["groups"] == combined["groups"] for p in replies)
        groups = shell.groups(shell.submit(text, page_rows=1))
        assert [g["items"][0] for g in groups] == combined["items"]
        assert shell.submit("create marker also tier")["code"] == "independent_reads_only"
        assert not checked(shell.submit("check file marker"))["items"][0]["exists"]
        request = Transfer(location, "files.copy", "example.bin", "confirmed file.bin")
        try:
            request.preview(
                shell, {"id": "files.copy", "args": {"source": "example.bin", "destination": "backup.bin"}}
            )
        except OutsideRequest:
            pass
        else:
            raise AssertionError("Wrong proposal destination was accepted")
        proposal = transfer_choice('copy example.bin to "confirmed file.bin"', request, digest=digest)
        preview = request.preview(shell, proposal)
        assert not checked(shell.submit('check file "confirmed file.bin"'))["items"][0]["exists"]
        assert preview.content_sha256 == combined["items"][-1]["sha256"]
        key = uid()
        approved = preview.apply(preview.digest, key=key)
        repeat = preview.apply(preview.digest, key=key)
        assert repeat["replayed"] and repeat["steps"] == approved["steps"]
        assert checked(shell.submit('compare example.bin with "confirmed file.bin"'))["code"] == "equal"
        assert not checked(shell.submit("check file backup.bin"))["items"][0]["exists"]
        print(
            "Client verified selected reads, approved destination, repeated key and group boundaries",
            flush=True,
        )
        start = shell.submit('read "1/the one/build/brick/brick.py" from 1 to 5100 with numbers')
        pages = list(shell.pages(start))
        assert len(pages) == 26 and [i["line"] for p in pages for i in p["items"]] == list(range(1, 5101))
        print("Client verified typed read, binary upload and 26 exact page boundaries", flush=True)


if __name__ == "__main__":
    run(sys.argv[1])
