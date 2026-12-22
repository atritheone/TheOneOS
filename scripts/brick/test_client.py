"""Exercise the published reader against the actual BrickSession over two binary pipes."""

import ast
import base64
import contextlib
import io
import json
import os
import queue
import re
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from catalogue import BUILD, shipped
from client import BrickClient, BrickError, ProtocolError, assemble, checked, load

sys.path.insert(0, str(BUILD))
from brickcore.protocol import Engine, events


@contextlib.contextmanager
def pipes():
    with tempfile.TemporaryDirectory() as temp, contextlib.ExitStack() as stack:
        root = Path(temp).resolve()
        engine = Engine(root=root, language=shipped())
        path = BUILD / "brick/brick.py"
        node = next(
            n
            for n in ast.parse(path.read_bytes()).body
            if isinstance(n, ast.ClassDef) and n.name == "BrickSession"
        )
        scope = {
            "json": json,
            "re": re,
            "queue": queue,
            "BRICKENGINE": engine,
            "brickengine": lambda: engine,
            "cancelgoddess": lambda: None,
        }
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), "exec"), scope)  # noqa: S102 - local shipped class only
        receive, send = os.pipe()
        reader, writer = os.pipe()
        source = stack.enter_context(os.fdopen(receive, "rb"))
        output = stack.enter_context(os.fdopen(writer, "w", encoding="utf8", newline="\n"))
        to_client = stack.enter_context(os.fdopen(reader, "rb"))
        to_shell = stack.enter_context(os.fdopen(send, "wb"))
        session = scope["BrickSession"](source, output)
        session.stopping = threading.Event()

        def dispatch():
            try:
                session.emit("ready", None, "ok", languages=[2])
                while not isinstance(frame := session.incoming.get(timeout=15), EOFError):
                    if not session.dispatch(frame):
                        return
            finally:
                output.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            parser = pool.submit(session.read)
            runner = pool.submit(dispatch)
            try:
                with BrickClient(to_client, to_shell) as client:
                    yield root, client
            finally:
                to_shell.close()
                parser.result(timeout=5)
                runner.result(timeout=5)


class ClientTests(unittest.TestCase):
    def test_file_and_pages(self):
        with pipes() as (root, client):
            self.assertEqual(client.hello["catalogue"], shipped().digest)
            data = bytes(range(256)) * 200
            handle = client.upload(data)
            checked(client.submit("save bytes to copy.bin from input", upload=handle))
            self.assertEqual((root / "copy.bin").read_bytes(), data)
            read = checked(client.call({"id": "files.read", "args": {"path": "copy.bin", "format": "bytes"}}))
            self.assertEqual(base64.b64decode(read["items"][0]["base64"]), data)
            checked(client.submit("save text to story from input", input="東京\n" * 501))
            first = client.submit("read story", page_rows=50)
            pages = list(client.pages(first))
            self.assertEqual([p["rows"] for p in pages], [50, 200, 200, 51])
            self.assertEqual([x["line"] for p in pages for x in p["items"]], list(range(1, 502)))
            first = client.submit("read story")
            (root / "story").write_bytes(b"newer")
            with self.assertRaises(BrickError) as error:
                list(client.pages(first))
            self.assertEqual(error.exception.reply["code"], "stale_cursor")
            with self.assertRaises(ValueError):
                client.submit("tier", input="*" * 16384)
            checked(client.submit("write in line audit", key="once"))
            self.assertTrue(checked(client.submit("write in line audit", key="once"))["replayed"])
            self.assertEqual((root / "audit").read_bytes(), b"line\n")
        self.assertTrue(client.closed)

    def test_cancel(self):
        with pipes() as (_, client), ThreadPoolExecutor(max_workers=1) as pool:
            self.assertFalse(client.cancel())
            waiting = pool.submit(client.submit, "watch . for changes for 4 seconds")
            self.assertTrue(client.started.wait(2))
            with self.assertRaises(RuntimeError):
                client.submit("tier")
            self.assertTrue(client.cancel())
            self.assertEqual(waiting.result(timeout=2)["status"], "cancelled")
            self.assertEqual(client.last_cancel["code"], "interrupt_requested")
            self.assertFalse(client.cancel())
            self.assertEqual(checked(client.submit("tier"))["cwd"], "1/")

    def test_grouped_read(self):
        with pipes() as (root, client):
            (root / "example").write_bytes(b"line\n" * 300)
            text = "read example also search missing in example also hash example"
            groups = client.groups(client.submit(text, page_rows=2))
            self.assertEqual([len(g["items"]) for g in groups], [300, 0, 1])
            self.assertEqual([r["line"] for r in groups[0]["items"]], list(range(1, 301)))
            with self.assertRaises(ValueError):
                client.groups(client.submit("tier"))
            with self.assertRaises(BrickError):
                client.groups(client.submit("read absent also tier"))
            altered = client.submit(text, page_rows=2)
            altered["groups"][1]["offset"] = 3
            with self.assertRaises(ProtocolError):
                client.groups(altered)
            stale = client.submit(text, page_rows=2)
            (root / "example").write_bytes(b"other")
            with self.assertRaises(BrickError):
                client.groups(stale)

    def test_fragments(self):
        head = {"id": "a", "seq": 0, "v": 2, "kind": "started", "terminal": False}
        response = {
            "v": 2,
            "id": "a",
            "code": "ok",
            "status": "ok",
            "complete": True,
            "rows": 3,
            "items": [{"a": "first"}, {"a": "é" * 25000}, {"a": "last"}],
            "steps": [{"step": 1, "message": "m" * 45000}, {"step": 2}],
        }
        frames = [head, *events(response)]
        final = assemble("a", iter(frames).__next__)
        self.assertEqual(final["items"], response["items"])
        self.assertEqual(final["steps"], response["steps"])
        for mutated in [
            [head, {**frames[1], "seq": 3}],
            [head, {**frames[1], "id": "b"}],
            [head, frames[1], {**frames[2], "offset": 17}],
            [head, frames[1], {**frames[2], "row": 0}],
            [head, frames[1], {**frames[2], "base64": "**"}],
            [*frames[:-1], {**frames[-1], "rows": 12}],
        ]:
            with self.assertRaises(ProtocolError):
                assemble("a", iter(mutated).__next__)
        with self.assertRaises(ProtocolError):
            load(b'{"x":0,"x":1}')
        with self.assertRaises(ProtocolError):
            BrickClient(io.BytesIO(b'{"kind":"ready","status":"ok","languages":[1]}\n'), io.BytesIO())
