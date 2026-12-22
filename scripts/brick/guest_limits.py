"""Acceptance extensions. Use only Brick to prepare and verify each fixture."""

import base64
import sys

from guest import Guest


def run(exchange):
    with Guest(exchange) as shell:
        root = shell.fresh()

        def ok(text, **kwargs):
            reply = shell.send(text, **kwargs)
            assert reply["status"] == "ok", (text, reply)
            return reply

        ok("create tier work then change tier work then create marker")
        assert ok("check file marker")["items"][0]["exists"]
        ok("return to previous tier")
        assert not ok("check file marker")["items"][0]["exists"]
        assert not ok("check file missing")["items"][0]["exists"]
        user = ok("show current session")["items"][0]["user"]
        denied = shell.send(f'check file "1/the one/settings/brick/.brick2-{user}/writer.lock"')
        assert denied["status"] == "denied" and not denied["items"], denied
        for name in ("a", "b", "third log"):
            ok(f'write in "INFO start" "work/{name}.log"')
        matches = ok('list files in work matching "*.log" then read first 1 from each')["items"]
        assert len(matches) == 3 and matches[-1]["name"] == "third log.log"
        assert all(i["text"] == "INFO start" for i in matches)
        r = ok("show details work/a.log")["items"][0]
        ok("create work/a.log if missing")
        assert ok("show details work/a.log")["items"][0] == r
        ok("read work/a.log as text then remember as first")
        ok("write in changed work/a.log")
        assert ok("show value first twice")["items"] == [{"text": "INFO start\n"}] * 2
        p = ok("copy work/b.log to later.log as a preview")["steps"][0]["plan"]
        ok("write in occupied later.log")
        assert shell.send("apply plan " + p)["code"] == "stale_revision"
        assert ok("read later.log")["items"][0]["text"] == "occupied"
        print("typed selection, scoped checks, unchanged metadata and stale target passed", flush=True)

        ok("save text to data.csv from input", input='item,credits\n"quoted, cell",28\nx,33\ny,5\n')
        assert ok("read data.csv as a table then sum credits")["items"] == [{"sum": 66}]
        ok("append text to data.csv from input", input="z,invalid\n")
        assert shell.send("read data.csv as a table then sum credits")["code"] == "invalid_number"
        ok("save text to bad.json from input", input='{"a":')
        bad = shell.send("check json bad.json")["steps"][0]
        assert (bad["line"], bad["column"]) == (1, 6)
        ok('write in "東京" unicode.txt')
        assert (
            base64.b64decode(ok("read unicode.txt from byte 2 to 4")["items"][0]["base64"])
            == "東京".encode()[1:4]
        )
        ok("save text to pages from input", input="line\n" * 251)
        cursor = ok("read pages")["next"]
        with Guest(exchange) as other:
            assert other.frame(op="page", cursor=cursor)["code"] == "unknown_cursor"
            assert other.send("change tier " + root)["status"] == "ok"
            assert other.send("write in changed pages")["status"] == "ok"
        assert shell.frame(op="page", cursor=cursor)["code"] == "stale_cursor"
        pattern = shell.send('search "[" in pages as a pattern')
        assert pattern["code"] == "invalid_pattern" and pattern["column"] == 1
        ok("save text to boundary from input", input="ERROR api 501\napi ERROR 503\nplain\n")
        assert not ok('search "error api" in boundary matching case')["items"]
        assert [x["line"] for x in ok("search ERROR in boundary matching case")["items"]] == [1, 2]
        assert [x["line"] for x in ok("search all api ERROR in boundary")["items"]] == [1, 2]
        assert not ok('search "5[0-9][0-9]$" in boundary')["items"]
        first = ok('search "501" in boundary with 1 line around')["items"][0]
        last = ok('search "plain" in boundary with 1 line around')["items"][0]
        assert first["before"] == [] and first["after"] == ["api ERROR 503"]
        assert last["after"] == [] and last["before"] == ["api ERROR 503"]
        ok('write in "|keep|" exact')
        assert base64.b64decode(ok("read exact as bytes")["items"][0]["base64"]) == b"|keep|\n"
        assert ok("help read")["items"][0]["input"] == "none"
        assert ok("check directive 'read log 27'")["items"][0]["id"] == "jobs.read_log"
        for command in ("move exact to", "copy exact to copy as a previe", "delete exact as a"):
            rejected = shell.send("create before then " + command)
            assert rejected["code"] == "invalid_arguments" and not rejected["steps"], rejected
        assert not ok("check file before")["items"][0]["exists"]
        ok('move exact to "to" then rename "to" to exact')
        assert base64.b64decode(ok("read exact as bytes")["items"][0]["base64"]) == b"|keep|\n"
        ok("create tier parts")
        ok("save text to parts/01 from input", input="a\r\n")
        ok("save text to parts/02 from input", input="東京")
        for fmt in ("text", "bytes"):
            ok(f"list files in parts then read each as {fmt} then save as {fmt}.json")
            data = ok(f"read {fmt}.json as bytes")["items"][0]["base64"]
            assert base64.b64decode(data) == "a\r\n東京".encode()
        ok("save text to separators from input", input="\ufeffa\r\nb\u2028c\r\nz\rend")
        ok("remove lines 2 to 2 from separators")
        assert ok("read separators as text")["items"] == [{"text": "\ufeffa\r\nz\rend"}]
        ok("save text to bool.json from input", input='{"key":[true,0]}')
        ok("save text to int.json from input", input='{"key":[1,0]}')
        mismatch = shell.send("compare bool.json with int.json as json")
        assert (mismatch["status"], mismatch["code"]) == ("failed", "different")
        number = "1234567890123456789012345678912345"
        ok("save text to numbers.json from input", input='[{"count":' + number + "}]")
        condition = ok("read numbers.json as json then where count is " + number + " then count")
        assert condition["items"] == [{"count": 1}]
        duplicate = shell.send("read numbers.json as json then count by count then save as wrong")
        assert duplicate["code"] == "duplicate_field" and not ok("check file wrong")["items"][0]["exists"]
        print("connector refusals, exact bytes, line boundaries and JSON types passed", flush=True)
        ok("save text to offset from input", input="abc\n" * 2500)
        for command, expected in (("read offset from 2491 to 2500", 40), ("read last 2 from offset", 8)):
            previous = ok(command)
            cached = ok(command)
            assert previous["items"] == cached["items"] and cached["bytes_read"] == expected
        with Guest(exchange) as second:
            assert second.send("change tier " + root)["status"] == "ok"
            update = second.send("save text to offset from input replacing", input="abcdefg\n" * 1250)
            assert update["status"] == "ok"
        changed = ok("read last 2 from offset")
        assert [r["line"] for r in changed["items"]] == [1249, 1250]
        assert not ok("read offset from 2491 to 2500")["items"]
        print("data errors, UTF-8 byte slicing, stale cursor and session ownership passed", flush=True)


if __name__ == "__main__":
    run(sys.argv[1])
