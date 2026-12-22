import base64
import io
import sys
import tarfile
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "source/build software"))
from brickcore.language import Fault
from brickcore.protocol import Engine
from brickcore.system import fetch
from catalogue import shipped

CHECK = """recipe check sources
    accept folder as tier
    list files in value folder recursively matching "*.py" then remember as sources
    for each file in value sources
        check syntax value file
        on failure
            record the error
        end
    show recorded errors
end"""


class ProviderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.engine = Engine(root=self.root, language=shipped())
        self.send = self.engine.run

    def ok(self, command, **args):
        r = self.send(command, **args)
        self.assertEqual(r["status"], "ok", r)
        return r

    def test_recipe(self):
        self.ok('save recipe "check sources" from input', input=CHECK)
        self.ok('check recipe "check sources"')
        self.ok("create tier work")
        (self.root / "work/bad.py").write_text("if True print(9)")
        (self.root / "work/good.py").write_text("x=1")
        bad = self.send('run recipe "check sources" with folder work')
        self.assertEqual(bad["code"], "recorded_errors", bad)
        self.assertEqual(bad["items"][0]["diagnostics"][0]["column"], 9)
        self.ok(
            'save recipe "check sources" from input replacing',
            input=CHECK.replace("in value sources", "in value sources up to 4 at once"),
        )
        (self.root / "work/bad.py").write_text("x=2")
        key = self.ok('run recipe "check sources" with folder work behind')["steps"][0]["run"]
        for _ in range(100):
            reply = self.ok("show run " + key)
            if reply["code"] != "running":
                break
            time.sleep(0.01)
        self.assertEqual(reply["code"], "finished")

    def test_recipe_effects(self):
        self.ok(
            "save recipe prepare from input",
            input="""recipe prepare
if check file notes
    write in exists notes
otherwise
    create notes
end
repeat 2 times
    write in hi notes
end
always
    create finished if missing
end""",
        )
        self.ok("run recipe prepare as a preview")
        self.assertFalse((self.root / "notes").exists())
        self.ok("run recipe prepare")
        self.assertEqual((self.root / "notes").read_bytes(), b"hi\nhi\n")
        self.assertTrue((self.root / "finished").exists())
        for line in [
            "destroy x permanently",
            "run app.py",
            "run recipe prepare",
            "receive example.org",
            "architect",
        ]:
            r = self.send("save recipe unsafe from input", input=f"recipe unsafe\n{line}\nend")
            self.assertEqual(r["status"], "denied", r)
        self.ok("save recipe scope from input", input="recipe scope\ncreate ../outside\nend")
        self.ok("create tier nested then change tier nested")
        self.assertEqual(self.send("run recipe scope")["status"], "denied")
        self.assertFalse((self.root / "outside").exists())

    def test_recipe_typed_parameters(self):
        self.ok("write in start notes.txt")
        self.ok(
            "save recipe add from input",
            input="""recipe add
accept target as file
accept sentence as text
accept amount as number
write in value sentence value target
read last value amount from value target
end""",
        )
        command = 'run recipe add with target notes.txt sentence "yes then create wrong" amount '
        self.assertEqual(self.send(command + "0")["status"], "failed")
        self.assertEqual((self.root / "notes.txt").read_bytes(), b"start\n")
        reply = self.ok(command + "1")
        self.assertEqual(reply["items"][0]["text"], "yes then create wrong")
        self.assertFalse((self.root / "wrong").exists())
        self.assertEqual((self.root / "notes.txt").read_bytes(), b"start\nyes then create wrong\n")
        bad = "recipe bad\naccept message as text\ncreate value message\nend"
        self.assertEqual(self.send("save recipe bad from input", input=bad)["status"], "failed")

    def test_records(self):
        (self.root / "a.csv").write_bytes(b'item,credits\n"one, two",28\n"second\nline",33\nfee,5\n')
        self.assertEqual(self.ok("read a.csv as a table then sum credits")["items"], [{"sum": 66}])
        (self.root / "a.csv").write_bytes(b"item,credits\nplan,28\nop,no\n")
        self.assertEqual(self.send("read a.csv as a table then sum credits")["code"], "invalid_number")
        (self.root / "a.csv").write_bytes(b"x\n0.1\n0.2\n")
        self.assertEqual(str(self.ok("read a.csv as a table then sum x")["items"][0]["sum"]), "0.3")
        (self.root / "a.json").write_text('{"key":1,"key":2}')
        self.assertEqual(self.send("check json a.json")["code"], "duplicate_key")
        (self.root / "a.json").write_text('{"settings":{"count":3}}')
        self.assertEqual(
            self.ok("read a.json as json then get settings.count")["items"][0]["settings.count"], 3
        )
        (self.root / "a.json").write_text('{"a":')
        self.assertEqual(self.send("check json a.json")["steps"][0]["column"], 6)
        self.ok("write in x log.txt then read log.txt as text then remember as hold")
        self.ok("write in y log.txt")
        self.assertEqual(self.ok("show value hold twice")["items"], [{"text": "x\n"}] * 2)
        (self.root / "events.jsonl").write_text('{"level":"error","id":1}\n{"level":"info","id":2}\n')
        self.assertEqual(
            self.ok('read events.jsonl as records then where level is "error" then count')["items"][0][
                "count"
            ],
            1,
        )

    def test_search(self):
        (self.root / "log.txt").write_bytes("α\r\nHit\r\nHit again\r\nend".encode())
        results = self.ok('search "HIT" in log.txt with 1 line around')["items"]
        self.assertEqual([x["line"] for x in results], [2, 3])
        self.assertEqual(results[0]["before"], ["α"])
        self.assertEqual(results[1]["after"], ["end"])
        self.assertFalse(self.ok('search "HIT" in log.txt matching case')["items"])
        bad = self.send('create guard then search "[" in log.txt as a pattern')
        self.assertEqual(bad["code"], "invalid_pattern")
        self.assertFalse((self.root / "guard").exists())
        byte = self.ok("read log.txt from byte 1 to 1")["items"][0]
        self.assertEqual(base64.b64decode(byte["base64"]), "α".encode()[:1])
        self.ok("create tier broken then write in x broken/a")
        (self.root / "broken/b").write_bytes(b"\xff")
        r = self.send("search x in broken then keep text then save as report.txt")
        self.assertEqual(r["status"], "partial")
        self.assertFalse((self.root / "report.txt").exists())

    def test_archives(self):
        self.ok("create tier src/nested with parents then write in x src/nested/a")
        for ext in ("tar", "zip"):
            self.ok(f"pack src as test.{ext}")
            self.ok(f"unpack test.{ext} to copy{ext} as a preview")
            self.assertFalse((self.root / ("copy" + ext)).exists())
            self.ok(f"unpack test.{ext} to copy{ext}")
            self.assertEqual(self.ok(f"compare src with copy{ext}")["code"], "equal")
        for names in (["../outside"], ["/absolute"], ["safe", "safe/child"], ["File", "file"]):
            with zipfile.ZipFile(self.root / "wrong.zip", "w") as zf:
                for entry in names:
                    zf.writestr(entry, b"test")
            self.assertEqual(self.send("unpack wrong.zip to extracted")["code"], "invalid_archive")
            self.assertFalse((self.root / "extracted").exists())
        with tarfile.open(self.root / "wrong.tar", "w") as tf:
            link = tarfile.TarInfo("alias")
            link.type = tarfile.SYMTYPE
            link.linkname = "name"
            tf.addfile(link)
        self.assertEqual(self.send("verify wrong.tar")["code"], "invalid_archive")

    def test_project_and_patch(self):
        (self.root / "src.py").write_bytes(b"import sys\ndef hello():\n    return 7\nhello()\n")
        self.assertEqual(self.ok("find definition hello in .")["items"][0]["line"], 2)
        self.assertEqual(self.ok("find references to hello in .")["items"][0]["line"], 4)
        self.assertEqual(self.ok("show dependencies of src.py")["items"][0]["name"], "sys")
        (self.root / "fix.diff").write_bytes(
            b"--- a/src.py\n+++ b/src.py\n@@ -3 +3 @@\n-    return 7\n+    return 9\n"
        )
        self.ok("apply patch fix.diff to .")
        self.assertIn(b"return 9", (self.root / "src.py").read_bytes())
        self.assertEqual(self.send("apply patch fix.diff to .")["code"], "patch_conflict")

    def test_network_provider(self):
        class Wire:
            def __init__(self, reply):
                self.reply = reply

            def makefile(self, mode):
                return io.BytesIO(self.reply)

            def sendall(self, data):
                self.request = data

            def close(self):
                pass

            def settimeout(self, timeout):
                assert 0 < timeout <= 10

            def resolvename(self, host):
                return "fixture"

            def opentcp(self, address, port, timeout):
                return self

            def opentls(self, socket, host):
                return self

        wire = Wire(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nSet-Cookie: private\r\n\r\n{}")
        raw, meta = fetch(self.engine.ctx, "https://fixture/check", 10, helpers=wire)
        self.assertEqual(raw, b"{}")
        self.assertNotIn("private", str(meta))
        self.assertIn(b"GET /check HTTP/1.1", wire.request)
        for reply in (
            b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\n{}",
            b"HTTP/1.1 302 Found\r\nLocation: https://other/\r\n\r\n",
        ):
            with self.assertRaises(Fault):
                fetch(self.engine.ctx, "https://fixture/", 10, helpers=Wire(reply))

    def test_calculate(self):
        self.assertEqual(self.ok('calculate "28 + 33 + 5"')["items"][0]["value"], 66)
        self.assertEqual(self.send('calculate "func()"')["code"], "invalid_expression")


if __name__ == "__main__":
    unittest.main()
