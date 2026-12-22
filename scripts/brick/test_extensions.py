"""Only in-process test doubles. No network requests or credentials."""

import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from catalogue import BUILD, original

sys.path.insert(0, str(BUILD))
from brickcore.catalogue import Spec
from brickcore.context import Fault, result
from brickcore.language import Language
from brickcore.protocol import Engine
from brickcore.providers import Service

SPEC = Spec(
    "inspect sample",
    "sample",
    ("{label:word}",),
    (),
    "record",
    "read",
    (),
    ('inspect sample "some text"',),
    description="Inspect one test value.",
    category="sample",
)
SEND = replace(SPEC, name="send sample", examples=("send sample test",), effect="external")


class ExtensionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.events = []

        def invoke(frame, signature, grant, cancel):
            self.assertEqual(signature, grant)
            self.events.append(frame)
            return result([{"label": frame["args"]["label"]}], "checked")

        self.service = Service(
            "sample",
            1,
            (SPEC, SEND),
            lambda _: True,
            lambda frame, key: key if frame["effect"] == "read" else None,
            invoke,
        )
        self.lang = Language(original(), (self.service,))
        self.shell = Engine(root=temp.name, language=self.lang)

    def test_typed_and_text_service(self):
        sample = 'inspect sample "clear then create bad" then keep label'
        self.assertEqual(self.shell.run(sample)["items"], [{"label": "clear then create bad"}])
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.events[0]["cwd"], "1/")
        self.assertFalse((self.root / "bad").exists())
        self.assertEqual(
            self.shell.run(op="call", call={"id": SPEC.id, "args": {"label": "test"}})["code"], "checked"
        )
        self.assertEqual(self.shell.run("send sample data")["status"], "needs_approval")
        self.assertEqual(len(self.events), 2)

    def test_unavailable_service_cannot_follow_a_write(self):
        service = replace(self.service, available=lambda _: False)
        shell = Engine(root=self.root, language=Language(original(), (service,)))
        for text in ("create bad then inspect sample text", "create bad then fetch updates for repo"):
            self.assertEqual(shell.run(text)["code"], "provider_unavailable")
        self.assertFalse((self.root / "bad").exists())
        self.assertFalse(shell.run("help inspect sample")["items"][0]["available"])

    def test_collision_and_changed_grant(self):
        with self.assertRaises(ValueError):
            Language(original(), (replace(self.service, directives=(replace(SPEC, name="read sample"),)),))

        def changed(frame, key):
            frame["args"]["label"] = "larger scope"
            return key

        shell = Engine(
            root=self.root, language=Language(original(), (replace(self.service, authorize=changed),))
        )
        self.assertEqual(shell.run("inspect sample test")["code"], "stale_approval")
        self.assertFalse(self.events)
        with self.assertRaises(Fault):
            self.lang.call({"id": SPEC.id, "args": {"command": "test"}})

    def test_optional_remote_provider(self):
        # The service double records calls only. The stock installation has no
        # credential service and cannot fetch or publish.
        def invoke(frame, signature, grant, cancel):
            self.assertEqual(signature, grant)
            self.events.append(frame["args"])
            return result([{"preview": frame["args"]["preview"]}], "inspected")

        def approval(frame, key):
            return key if frame["args"]["preview"] else None

        remote = Service("remote", 1, (), lambda _: True, approval, invoke)
        shell = Engine(root=self.root, language=Language(original(), (remote,)))
        self.assertTrue(shell.run(op="hello")["remote"])
        for cmd in (
            "start repository in repo",
            "write in x repo/file",
            "stage repo/file",
            "commit staged changes in repo with message initial",
        ):
            self.assertEqual(shell.run(cmd)["status"], "ok")
        self.assertEqual(shell.run("publish branch main in repo as a preview")["code"], "inspected")
        self.assertEqual(self.events[0]["path"], "1/repo")
        self.assertEqual(self.events[0]["branch"], "main")
        self.assertTrue(self.events[0]["preview"])
        self.assertTrue(self.events[0]["commit"])
        self.assertEqual(shell.run("publish branch main in repo")["status"], "needs_approval")
        self.assertEqual(shell.run("fetch updates for repo")["status"], "needs_approval")
        self.assertEqual(len(self.events), 1)

        def change_ref(frame, key):
            (self.root / "repo/.git/refs/heads/main").write_bytes(b"changed\n")
            return key

        service = replace(remote, authorize=change_ref)
        shell = Engine(root=self.root, language=Language(original(), (service,)))
        self.assertEqual(shell.run("publish branch main in repo")["code"], "stale_revision")
        self.assertEqual(len(self.events), 1)


if __name__ == "__main__":
    unittest.main()
