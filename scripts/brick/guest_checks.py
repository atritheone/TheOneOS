"""Integration cases beyond the comparison suite. No guest helper or network needed."""

import base64
import hashlib
import re
import sys

from guest import ROOT, Guest, uid
from test_providers import CHECK


def run(exchange):
    with Guest(exchange) as shell:
        root = shell.fresh()

        def ok(text, **kwargs):
            reply = shell.send(text, **kwargs)
            assert reply["status"] == "ok", (text, reply)
            return reply

        assert ok("show time in UTC")["items"][0]["unix"] > 1700000000
        assert ok("show service audio")["items"][0]["name"] == "audio"
        assert ok("show space on drive 1")["items"][0]["free"] > 0
        assert ok('calculate "28+33+5"')["items"][0]["value"] == 66
        assert ok("show current session")["items"][0]["authenticated"]
        assert ok("python status")["steps"][0]["data"]["health"] == "healthy"
        print("time, services, space, calculation, session and managed Python passed", flush=True)
        for text in (
            'create test.txt then create "broken',
            "create test.txt && create other",
            "create test.txt then read x from 6 to 1",
            "create test.txt then unknown",
        ):
            assert shell.send(text)["status"] == "failed", text
        assert not ok("check file test.txt")["items"][0]["exists"]
        assert shell.send('create "1/the one/build/test-marker"')["status"] == "denied"
        assert shell.send("create x", cwd="1/master")["code"] == "cwd_mismatch"
        assert shell.send("create x", route="auto")["code"] == "invalid_route"
        ok('create "tier" then write in "  ""quoted""  " "tier"')
        assert ok('read "tier"')["items"][0]["text"] == '  "quoted"  '
        ok('write in "original" app.log')
        p = ok("copy app.log to next.log as a preview")["steps"][0]["plan"]
        ok("write in changed app.log")
        assert shell.send("apply plan " + p)["code"] == "stale_revision"
        assert not ok("check file next.log")["items"][0]["exists"]
        print("parse validation, scope and stale preview passed", flush=True)
        ok("create tier project/lib with parents")
        ok('write in "port = 7001" project/api.py')
        ok('write in "port = 7001" project/lib/settings.py')
        cmd = 'replace "port = 7001" with "port = 7002" in project matching "*.py" once per file as a preview'
        plan = ok(cmd)["steps"][0]["plan"]
        assert len(ok("show changes in plan " + plan)["items"]) == 2
        change = ok("apply plan " + plan)["steps"][0]["change"]
        assert len(ok('search "7002" in project')["items"]) == 2
        ok("undo change " + change)
        assert len(ok('search "7001" in project')["items"]) == 2
        assert ok("find definition port in project")["steps"][0]["checked"] == 2
        ok('write in "port = 7001" project/lib/settings.py')
        assert shell.send(cmd)["code"] == "match_count"
        assert not ok('search "7002" in project')["items"]
        print("verified two-file plan, apply, undo and match-count refusal", flush=True)
        recipe = "sources" + uid()
        ok("save recipe " + recipe + " from input", input=CHECK.replace("check sources", recipe))
        ok("check recipe " + recipe)
        ok("run recipe " + recipe + " with folder project")
        guide = (ROOT / "docs/brick/implementation.md").read_text("utf8")
        example = re.search(r"\x60{3}text\n(recipe check sources\n.*?)\x60{3}", guide, re.DOTALL)[1]
        parallel = "parallel" + uid()
        ok("save recipe " + parallel + " from input", input=example.replace("check sources", parallel))
        ok("run recipe " + parallel + " with folder project")
        ok('write in "if True print(9)" project/bad.py')
        for saved in (recipe, parallel):
            failure = shell.send("run recipe " + saved + " with folder project")
            assert failure["code"] == "recorded_errors", failure
            assert failure["items"][0]["diagnostics"][0]["line"] == 1
        ok("pack project as sources.zip")
        ok("unpack sources.zip to restored")
        assert ok("compare project with restored")["code"] == "equal"
        print("versioned recipes, diagnostics and zip passed", flush=True)
        raw = bytes(range(256)) * 180
        upload = shell.frame(op="upload", size=len(raw), sha256=hashlib.sha256(raw).hexdigest())["upload"]
        for i in range(0, len(raw), 6000):
            receipt = shell.frame(
                op="chunk",
                upload=upload,
                index=i // 6000,
                base64=base64.b64encode(raw[i : i + 6000]).decode(),
            )
            assert receipt["status"] == "ok", receipt
        assert shell.frame(op="finish", upload=upload)["status"] == "ok"
        ok("save bytes to data.bin from input", upload=upload)
        assert base64.b64decode(ok("read data.bin as bytes")["items"][0]["base64"]) == raw
        print("46,080-byte upload and exact fragmented response passed", flush=True)
        token = uid()
        ok("write in line audit.txt", key=token)
        with Guest(exchange) as other:
            assert other.send("change tier " + root)["status"] == "ok"
            assert other.send("write in line audit.txt", key=token)["replayed"]
            assert other.send("write in wrong audit.txt", key=token)["code"] == "key_conflict"
            assert other.send("read audit.txt")["total_rows"] == 1
            assert other.send("show receipt for " + token)["items"][0]["steps"][0]["code"] == "committed"
            assert other.send("forget receipt for " + token)["status"] == "needs_approval"
            assert other.send("forget receipt for " + token + " permanently")["code"] == "forgotten"
            assert other.send("show receipt for " + token)["code"] == "unknown_key"
        print("durable duplicate suppression across two sessions passed", flush=True)


if __name__ == "__main__":
    run(sys.argv[1])
