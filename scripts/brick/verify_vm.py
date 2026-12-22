"""Validate the exact guest build and write a data-only release record.

Run with an authenticated *disposable* development test clone. The exchange and
output path are on the host. Fixture creation, effects and checks in the guest
go through Brick. The runner does not power a VM on, reset it or disconnect it.
"""

import argparse
import hashlib
import json
import time
from pathlib import Path

import guest_cancel
import guest_checks
import guest_client
import guest_default
import guest_execute
import guest_jobs
import guest_limits
import guest_native
import guest_projects
from catalogue import BUILD
from guest import LANGUAGE, Guest
from trials import LOG, TASKS, replay, requests_for

EXTRA = (
    guest_checks,
    guest_limits,
    guest_cancel,
    guest_jobs,
    guest_projects,
    guest_native,
    guest_execute,
    guest_default,
    guest_client,
)
MEASURES = (
    "status",
    "code",
    "schema",
    "complete",
    "elapsed_ms",
    "wall_ms",
    "pipe_ms",
    "rows",
    "page_bytes",
    "parse_ms",
    "bytes_read",
    "frames",
    "groups",
)


def sources():
    for path in sorted((BUILD / "brickcore").glob("*.py")):
        yield path.relative_to(BUILD).as_posix()
    yield from ("brick/brick.py", "operations/operationsserver.py", "array/array.py", "rubbish/rubbish.py")


def check_sources(exchange):
    with Guest(exchange) as shell:
        assert shell.ready["languages"] == [2]
        assert LANGUAGE.digest == shell.hello["catalogue"], shell.hello["catalogue"]
        assert len(LANGUAGE.specs) == shell.hello["directives"]
        version = shell.send("version")["items"][0]["version"]
        fingerprints = {}
        normalized = {}
        for relative in sources():
            actual = shell.send('hash "1/the one/build/' + relative + '"')
            raw = (BUILD / relative).read_bytes()
            expected = hashlib.sha256(raw).hexdigest()
            normalized[relative] = hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()
            assert actual["status"] == "ok" and actual["items"][0]["sha256"] == expected, (
                relative,
                actual["code"],
            )
            fingerprints[relative] = expected
        print("verified", len(fingerprints), "source hashes, version", version, flush=True)
        return {
            "guest_version": version,
            "catalogue": LANGUAGE.digest,
            "directives": len(LANGUAGE.specs),
            "spellings": len(LANGUAGE.by_name),
            "files": fingerprints,
            "files_lf": normalized,
        }


def check_trials(exchange, typed, matched):
    rows = []
    with Guest(exchange, typed) as shell:
        shell.fresh()

        def record(number, reply):
            case = TASKS[len(rows)]
            assert case["id"] == number
            requests = requests_for(case, matched)
            replies = [reply, *reply.get("additional", ())]
            assert len(requests) == len(replies)

            def metrics(command, result):
                assert len(LANGUAGE.parse(command)) == len(result["steps"])
                return {
                    **{k: result[k] for k in MEASURES if k in result},
                    "steps": [r["code"] for r in result["steps"]],
                }

            row = {"id": number, **metrics(requests[0], reply)}
            if matched:
                row["requests"] = list(requests)
                row["attachment_bytes"] = len(LOG.encode()) if number == "04" else 0
                row["additional"] = [metrics(cmd, result) for cmd, result in zip(requests[1:], replies[1:])]
            rows.append(row)

        replay(shell.send, report=record, matched=matched)
        assert len(rows) == 56
        for r in rows:
            r["verified"] = True
        print("typed" if typed else "English", len(rows), "verified", flush=True)
    return rows


def bulk(exchange):
    with Guest(exchange) as shell:
        start = time.monotonic()
        reply = shell.send('read "1/the one/build/brick/brick.py" from 1 to 5100 with numbers')
        lines, pages, frames, inside = [], 0, 0, 0
        while True:
            assert reply["status"] == "ok", reply["code"]
            assert reply["offset"] == len(lines)
            lines.extend(reply["items"])
            pages += 1
            inside += reply["elapsed_ms"]
            frames += reply["frames"]
            if reply["complete"]:
                break
            reply = shell.frame(op="page", cursor=reply["next"])
        wall = round(1000 * (time.monotonic() - start), 3)
        assert [r["line"] for r in lines] == list(range(1, 5101))
        actual = "\n".join(r["text"] for r in lines)
        expected = "\n".join((BUILD / "brick/brick.py").read_text("utf8").splitlines()[:5100])
        assert actual == expected
        return {
            "lines": len(lines),
            "pages": pages,
            "frames": frames,
            "engine_ms": round(inside, 3),
            "wall_ms": wall,
            "sha256_lf": hashlib.sha256(actual.encode()).hexdigest(),
        }


def run(exchange, dest, extended, matched=False):
    if not __debug__:
        raise RuntimeError("Run verification with Python assertions enabled.")
    report = check_sources(exchange)
    report["suite"] = "matched" if matched else "proposal"
    dest.mkdir(parents=True, exist_ok=True)
    by_id = {}
    for typed in (False, True):
        for row in check_trials(exchange, typed, matched):
            case = by_id.setdefault(row["id"], {"id": row["id"]})
            case["typed" if typed else "english"] = row
    for case in by_id.values():
        a, b = case["english"], case["typed"]
        for left, right in [(a, b), *zip(a.get("additional", []), b.get("additional", []))]:
            for key in ("steps", "code", "status", "rows", "complete", "schema"):
                assert left.get(key) == right.get(key), (case["id"], key)
    (dest / "trials.jsonl").write_text(
        "".join(json.dumps(row, separators=(",", ":")) + "\n" for row in by_id.values()),
        encoding="utf8",
        newline="\n",
    )
    report["trials_per_mode"] = len(by_id)
    report["bulk"] = bulk(exchange)
    print("bulk read", report["bulk"], flush=True)
    report["passed_suites"] = []
    if extended:
        for suite in EXTRA:
            suite.run(exchange)
            report["passed_suites"].append(suite.__name__)
    (dest / "verified.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf8", newline="\n")
    print("verified", dest, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("exchange", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--extended", action="store_true")
    parser.add_argument("--matched", action="store_true")
    args = parser.parse_args()
    run(args.exchange, args.destination, args.extended, args.matched)
