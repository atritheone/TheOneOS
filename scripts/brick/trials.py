"""Replay the original 56 tasks. The transport supplies one session and typed results.

Only set up fixtures in a new empty tier. No commands outside Brick touch the fixture.
"""

import base64
import json
from pathlib import Path

EVIDENCE = Path(__file__).resolve().parents[2] / "docs/brick/evidence"
FIXTURES = json.loads((EVIDENCE / "fixtures.json").read_text(encoding="utf8"))
TASKS = [json.loads(line) for line in (EVIDENCE / "trials.jsonl").read_text(encoding="utf8").splitlines()]
LOG = "INFO start\nERROR api 503\nWARN db 210\nERROR api 502\n"
FAIL = {
    "08": "already_exists",
    "12": "match_count",
    "30": "syntax_error",
    "32": "not_found",
    "49": "not_found",
    "51": "already_exists",
}

# Unlike a refusal, a comparison mismatch returns useful difference rows.
EXPECTED_FAILURES = {**FAIL, "11": "different", "48": "different"}

# The historical proposal column occasionally left a requested observation to
# the assertion, or treated a step that the other shells ran as fixture setup.
# Preserve the literal proposal replay as a separate regression suite.
MATCHED = {
    "12": ('replace "ERROR" with "FAIL" in app.log; read app.log',),
    "14": ('move "work/notes; v1.txt" to work/inbox/ready/brief.txt then open tier work/inbox/ready',),
    "23": ("copy *.log to archive then open tier archive",),
    "25": ("delete old.log then restore last deletion then read last 1 from old.log",),
    "32": ("change tier missing then create guard.txt; check file guard.txt",),
    "37": ("expose tier work also open tier work",),
    "48": ('write in "changed" mirror/app.log then compare archive with mirror',),
    "51": ("copy old.log to clash then copy *.log to clash; open tier clash",),
    "55": ("change tier work then create trial.txt then return to previous tier then tier",),
}


def requests_for(case, matched=True):
    if matched and case["id"] in MATCHED:
        return MATCHED[case["id"]]
    return (case["proposed"],)


def quote(text):
    return '"' + text.replace('"', '""') + '"'


def replay(send, *, skip=(), report=None, matched=False):
    """send(text, **args) returns the terminal frame with collected 'items'."""

    def ok(text, **args):
        result = send(text, **args)
        assert result["status"] == "ok" and result["complete"], (text, result)
        return result

    def lines(path):
        return [row["text"] for row in ok("read " + quote(path))["items"]]

    starting_tier = ok("tier")["cwd"]

    def check(c):
        n = c["id"]
        if n == "15":
            data = FIXTURES["before15"]
            ok("; ".join("create tier " + name for name in data["tiers"]))
            for name, content in data["files"]:
                ok("save text to " + quote(name) + " from input", input="\n".join(content) + "\n")
        if n == "48" and not matched:
            ok('write in "changed" mirror/app.log')
        if n == "51" and not matched:
            ok("copy old.log to clash")
        if n == "33":
            before = ok("show details app.log")["items"][0]
        text, *extra = requests_for(c, matched)
        r = send(text, **({"input": LOG} if n == "04" else {}))
        if extra:
            r = dict(r, additional=[ok(t) for t in extra])
        if report:
            report(n, r)
        failure = EXPECTED_FAILURES.get(n)
        assert r["status"] == ("failed" if failure else "ok"), (n, r)
        if failure:
            assert r["code"] == failure, (n, r)
        assert r["complete"], (n, r)
        items = r["items"]
        step = r["steps"][-1]
        if n == "01":
            assert items[0]["path"] == r["cwd"]
        elif n == "02":
            assert ok("check tier work/inbox/ready")["items"][0]["exists"]
        elif n == "03":
            assert ok('check file "work/notes; v1.txt"')["items"][0]["exists"]
        elif n == "04":
            assert lines("app.log") == LOG.splitlines()
        elif n in ("05", "06"):
            start = 2 if n == "05" else 3
            assert [(x["line"], x["text"]) for x in items] == list(
                enumerate(LOG.splitlines()[start - 1 : start + 1], start)
            )
        elif n in ("07", "08", "12", "13"):
            if n == "12":
                assert lines("app.log") == LOG.replace("503", "504").splitlines()
                if matched:
                    assert [x["text"] for x in items] == LOG.replace("503", "504").splitlines()
            else:
                record = items[0] if n == "07" else ok("hash app.log")["items"][0]
                assert record["sha256"] == FIXTURES["editedLog" if n == "13" else "initialLog"]
                if n == "13":
                    assert [x["text"] for x in items] == LOG.replace("503", "504").replace(
                        "ERROR", "FAIL"
                    ).splitlines()
        elif n in ("09", "24"):
            assert step["code"] == "equal"
        elif n == "10":
            assert lines("app.log")[1] == "ERROR api 504"
        elif n in ("11", "48"):
            assert step["code"] == "different"
            if n == "11":
                assert "503" in str(items) and "504" in str(items)
            else:
                assert [x["path"] for x in items] == ["app.log"]
        elif n == "14":
            assert ok("check file work/inbox/ready/brief.txt")["items"][0]["exists"]
            assert not ok('check file "work/notes; v1.txt"')["items"][0]["exists"]
            if matched:
                assert [x["name"] for x in items] == ["brief.txt"]
        elif n == "15":
            assert sorted(row["name"] for row in items) == ["big.txt", "brief.txt", "small.txt"]
        elif n in ("16", "18"):
            assert [row["line"] for row in items] == [2, 4]
        elif n in ("17", "19"):
            assert not items
        elif n == "20":
            assert [(v["first word"], v["count"]) for v in items] == [("FAIL", 2), ("INFO", 1), ("WARN", 1)]
        elif n == "21":
            assert items == [{"name": "big.txt", "size": 11}, {"name": "small.txt", "size": 5}]
        elif n == "22":
            assert lines("fails.txt") == ["FAIL api 504", "FAIL api 502"]
            assert ok("show details fails.txt")["items"][0]["size"] == 26
        elif n == "23":
            assert {x["name"] for x in ok("list files in archive")["items"]} == {"app.log", "old.log"}
            if matched:
                assert sorted(x["name"] for x in items) == ["app.log", "old.log"]
        elif n == "25":
            assert lines("old.log") == LOG.splitlines()
            if matched:
                assert [x["text"] for x in items] == ["ERROR api 502"]
        elif n == "26":
            assert [row["text"] for row in items] == ["apple", "kiwi", "pear"]
        elif n == "27":
            assert items == [{"sum": 66}]
        elif n == "28":
            assert items[0]["valid"]
        elif n == "29":
            assert step["checked"] == 1
        elif n == "30":
            assert step["checked"] == 2 and items[0]["path"].endswith("src/lib/bad.py")
            assert (items[0]["line"], items[0]["column"]) == (1, 9)
        elif n == "31":
            assert r["steps"][1]["exit"] == 0
            assert "4729" in str(items)
        elif n == "32":
            assert r["cwd"] == starting_tier and r["steps"][1]["status"] == "skipped"
            assert not ok("check file guard.txt")["items"][0]["exists"]
            if matched:
                assert items[0]["exists"] is False
        elif n == "33":
            assert r["steps"][0]["code"] == "unchanged" and items[0]["text"] == "FAIL api 502"
            assert before == ok("show details app.log")["items"][0]
        elif n == "34":
            assert step["plan"] and "archive/next.log" in str(items) and "app.log" in str(items)
            assert not ok("check file archive/next.log")["items"][0]["exists"]
        elif n == "35":
            assert sorted(x["path"].split("/")[-1] for x in items if x["kind"] == "file") == [
                "app.log",
                "old.log",
            ]
            ok("unpack logs.tar to restored")
            assert ok("compare restored with archive")["steps"][-1]["code"] == "equal"
        elif n == "36":
            assert len(items) == 1 and items[0]["path"] == "note.txt" and items[0]["staged"]
        elif n == "37":
            if matched:
                assert [(g["offset"], g["rows"], g["status"]) for g in r["groups"]] == [
                    (0, 3, "ok"),
                    (3, 2, "ok"),
                ]
                exposed, ordinary = items[:3], items[3:]
            else:
                exposed, ordinary = items, ok("open tier work")["items"]
            assert sorted(x["name"] for x in exposed) == [".hidden", "inbox", "small.txt"]
            assert sorted(x["name"] for x in ordinary) == ["inbox", "small.txt"]
        elif n == "38":
            assert items[0]["value"] == "test"
        elif n == "39":
            assert items[0]["name"] == "read" and items[0]["examples"] and items[0]["returns"]
        elif n == "40":
            assert len(items) == 1 and items[0]["line"] == 3
            assert items[0]["before"] == ["FAIL api 504"] and items[0]["after"] == ["FAIL api 502"]
        elif n == "41":
            assert base64.b64decode(items[0]["base64"]) == b"INFO start\nF"
        elif n == "42":
            assert {x["name"] for x in items} == {"inbox", "ready", "big.txt", "small.txt"}
        elif n in ("43", "44"):
            assert [x["text"].rstrip("\n") for x in items] == ["café; 東京"] * (2 if n == "44" else 1)
        elif n == "45":
            assert items and all("id" in x for x in items)
        elif n == "46":
            assert items[0]["files"] == 4 and items[0]["size"] == 18
        elif n == "47":
            assert sorted((x["name"], x["text"]) for x in items) == [
                ("app.log", "INFO start"),
                ("old.log", "INFO start"),
            ]
        elif n == "49":
            assert step["path"].endswith("/absent.txt") and not items
        elif n == "50":
            assert items[0]["exists"] is False
        elif n == "51":
            assert [x["name"] for x in ok("list files in clash")["items"]] == ["old.log"]
            assert ok("hash clash/old.log")["items"][0]["sha256"] == FIXTURES["initialLog"]
            if matched:
                assert [x["name"] for x in items] == ["old.log"]
        elif n == "52":
            assert items[0]["text"] == "|keep|"
        elif n == "53":
            assert items[0]["text"] == "literal file"
        elif n == "54":
            assert [lines(x + ".txt") for x in "abc"] == [["ready"]] * 3
        elif n == "55":
            assert r["cwd"] == starting_tier and ok("check file work/trial.txt")["items"][0]["exists"]
            if matched:
                assert items[0]["path"] == starting_tier
        elif n == "56":
            assert items == [{"name": "app.log"}]

    for task in TASKS:
        if task["id"] not in skip:
            check(task)
