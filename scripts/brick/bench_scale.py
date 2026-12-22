"""Extra T1OS-only checks on a larger corpus and the full five-row workflow."""

import argparse
import base64
import hashlib
import json
import random
from pathlib import Path

from guest import Guest
from notify import watch
from trials import FIXTURES, LOG

WORKFLOW = (
    "read last 2 from app.log then remember as tail; "
    "search FAIL in app.log then remember as hits; "
    "hash app.log then remember as digest; "
    "show value tail then combine with value hits then combine with value digest"
)
LINE = "café; 東京"
LARGE = ((LINE + "\n") * 50_000).encode()
LONG = "Q" * 40000 + "東京"


def ok(r):
    assert r["status"] == "ok" and r["complete"], (r["code"], r.get("message", ""))
    return r


def store(shell, path, raw):
    upload = ok(shell.frame(op="upload", size=len(raw), sha256=hashlib.sha256(raw).hexdigest()))["upload"]
    for number, i in enumerate(range(0, len(raw), 8000)):
        ok(
            shell.frame(
                op="chunk", index=number, upload=upload, base64=base64.b64encode(raw[i : i + 8000]).decode()
            )
        )
    ok(shell.frame(op="finish", upload=upload))
    ok(shell.send("save bytes to " + path + " from input", upload=upload))
    assert ok(shell.send("hash " + path))["items"][0]["sha256"] == hashlib.sha256(raw).hexdigest()


def prepare(shell):
    shell.fresh()
    data = LOG.replace("503", "504").replace("ERROR", "FAIL")
    ok(shell.send("save text to app.log from input", input=data))
    store(shell, "large.txt", LARGE)
    store(shell, "long.txt", (LONG + "\n").encode())
    ok(shell.send("create tier tree"))
    for i in range(16):
        folder = f"tree/t{i:02}"
        ok(shell.send("create tier " + folder))
        targets = [f"{folder}/n{j:02}.log" for j in range(64)]
        targets.append(folder + "/.hidden")
        ok(shell.send('write "start" to ' + " and ".join(targets) + " as lines"))
    info = ok(shell.send("show details tree"))["items"][0]
    assert info["files"] == 1040 and info["size"] == 6240, info
    return ok(shell.send("show current session"))["items"][0]["user"]


def workload(user):
    return {
        "visible_workflow": WORKFLOW,
        "early": "read large.txt giving lines then take 3",
        "deep": "read large.txt from 49991 to 50000 with numbers",
        "utf8_tail": "read last 2 from large.txt",
        "slice": "read large.txt from byte 4 to 10",
        "no_match": "search absent in large.txt",
        "fragment": "read long.txt",
        "tree": "list files in tree recursively then count",
        "hidden": "expose tier tree/t00 then count",
        "denied": f'check file "1/the one/settings/brick/.brick2-{user}/writer.lock"',
    }


def valid(task, response):
    rows = response["items"]
    if task == "denied":
        return response["status"] == "denied" and not rows
    if response["status"] != "ok" or not response["complete"]:
        return False
    if task == "visible_workflow":
        return (
            len(rows) == 5
            and [x["text"] for x in rows[:4]]
            == ["WARN db 210", "FAIL api 502", "FAIL api 504", "FAIL api 502"]
            and rows[4]["sha256"] == FIXTURES["editedLog"]
        )
    if task in ("early", "deep", "utf8_tail"):
        a, b = {"early": (1, 3), "deep": (49991, 50000), "utf8_tail": (49999, 50000)}[task]
        return all(x["text"] == LINE for x in rows) and [x["line"] for x in rows] == list(range(a, b + 1))
    if task == "slice":
        return len(rows) == 1 and base64.b64decode(rows[0]["base64"]) == LARGE[3:10]
    if task == "fragment":
        return len(rows) == 1 and rows[0]["text"] == LONG and response["frames"] >= 4
    if task == "no_match":
        return not rows
    return rows == [{"count": 1024 if task == "tree" else 65}]


def run(exchange, out, samples, seed):
    with watch(exchange) as wake, Guest(exchange, wake=wake) as shell, out.open("w", encoding="utf8") as log:
        tasks = workload(prepare(shell))
        for task, command in tasks.items():
            r = shell.send(command)
            print("warmup", task, r["code"], r["wall_ms"], r["bytes_read"], flush=True)
            assert valid(task, r), (task, str(r["items"])[:256])
        shuffled = list(tasks) * samples
        random.Random(seed).shuffle(shuffled)
        errors = 0
        for i, task in enumerate(shuffled):
            r = shell.send(tasks[task])
            verified = valid(task, r)
            record = {
                k: r[k]
                for k in (
                    "wall_ms",
                    "elapsed_ms",
                    "bytes_read",
                    "entries",
                    "frames",
                    "peak_rss_bytes",
                    "rows",
                    "page_bytes",
                    "cpu_ms",
                )
            }
            print(
                json.dumps({"task": task, "ok": verified, **record}, separators=(",", ":")),
                file=log,
                flush=True,
            )
            errors += int(not verified)
            if (i + 1) % 100 == 0:
                print(i + 1, "samples", flush=True)
        assert not errors, errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exchange", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--samples", type=int, default=50)
    parser.add_argument("--seed", type=int, default=51)
    options = parser.parse_args()
    if not __debug__:
        parser.error("Enable assertions.")
    run(options.exchange, options.output, options.samples, options.seed)
