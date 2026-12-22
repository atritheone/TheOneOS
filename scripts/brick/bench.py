"""End-to-end timings in an authenticated fixture. Preserve all observations."""

import argparse
import contextlib
import json
import random
import time
from pathlib import Path

from guest import Guest
from notify import watch
from trials import FIXTURES, LOG

p = argparse.ArgumentParser()
p.add_argument("exchange")
p.add_argument("output", type=Path)
p.add_argument("--samples", type=int, default=50)
p.add_argument("--fresh", type=int, default=0)
p.add_argument("--seed", type=int, default=1)
p.add_argument("--notify", action="store_true")
opt = p.parse_args()
rng = random.Random(opt.seed)
tasks = {
    "location": "tier",
    "tail": "read last 2 from app.log",
    "find": "search FAIL in app.log",
    "hash": "hash app.log",
    "workflow": "read last 2 from app.log also search FAIL in app.log also hash app.log",
    "source": 'search exact "def checksyntax(" in "1/the one/build/brick/brick.py"',
}
samples = list(tasks) * opt.samples
rng.shuffle(samples)
signal = watch(opt.exchange) if opt.notify else contextlib.nullcontext()
with signal as wake, Guest(opt.exchange, wake=wake) as shell, opt.output.open("w", encoding="utf8") as log:
    shell.fresh()
    data = LOG.replace("503", "504").replace("ERROR", "FAIL")
    assert shell.send("save text to app.log from input", input=data)["status"] == "ok"
    for cmd in tasks.values():
        shell.send(cmd)
    for idx, task in enumerate(samples):
        response = shell.send(tasks[task])
        rows = response["items"]
        match = response["status"] == "ok" and response["complete"]
        if task == "workflow":
            match = (
                match
                and [(g["offset"], g["rows"], g["status"]) for g in response.get("groups", [])]
                == [(0, 2, "ok"), (2, 2, "ok"), (4, 1, "ok")]
                and len(rows) == 5
                and [r["text"] for r in rows[:4]]
                == ["WARN db 210", "FAIL api 502", "FAIL api 504", "FAIL api 502"]
                and rows[-1]["sha256"] == FIXTURES["editedLog"]
            )
        elif task == "hash":
            match = match and len(rows) == 1 and rows[0]["sha256"] == FIXTURES["editedLog"]
        elif task == "tail":
            match = match and [x["text"] for x in rows] == data.splitlines()[-2:]
        elif task == "find":
            match = match and [(x["line"], x["text"]) for x in rows] == [
                (2, "FAIL api 504"),
                (4, "FAIL api 502"),
            ]
        elif task == "source":
            match = match and any(x["text"].startswith("def checksyntax(") for x in rows)
        else:
            match = match and rows and rows[0]["path"] == response["cwd"]
        item = {
            "task": task,
            "ok": bool(match),
            "wall_ms": response["wall_ms"],
            "engine_ms": response["elapsed_ms"],
            "parse_ms": response.get("parse_ms"),
            "first_ms": response["steps"][0].get("first_item_ms"),
            "bytes": response.get("page_bytes"),
            "frames": response["frames"],
            "rows": len(rows),
            "broker_wait_ms": response["broker_wait_ms"],
        }
        item.update(
            {
                k: response.get(k)
                for k in (
                    "bind_ms",
                    "cpu_ms",
                    "peak_rss_bytes",
                    "bytes_read",
                    "pipe_ms",
                    "entries",
                    "encode_before_final_ms",
                    "bytes_before_final",
                )
            }
        )
        print(json.dumps(item, separators=(",", ":")), file=log, flush=True)
        if idx % 100 == 0:
            print(idx, "warm samples", flush=True)
    for _ in range(opt.fresh):
        start = time.monotonic()
        raw = shell.transport("brick", directive="tier", timeout_seconds=20)
        match = raw["exit_code"] == 0 and raw["result"]["items"] == [{"path": "1/"}]
        print(
            json.dumps(
                {
                    "task": "fresh",
                    "ok": match,
                    "wall_ms": round(1000 * (time.monotonic() - start), 3),
                    "guest_ms": round(raw["duration_seconds"] * 1000, 3),
                    "engine_ms": raw["result"]["elapsed_ms"],
                    "import_ms": raw["result"].get("import_ms"),
                    "setup_ms": raw["result"]["setup_ms"],
                    "cpu_ms": raw["result"].get("cpu_ms"),
                    "peak_rss_bytes": raw["result"].get("peak_rss_bytes"),
                }
            ),
            file=log,
            flush=True,
        )
print("finished", opt.output)
