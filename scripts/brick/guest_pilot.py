"""Check an existing scripted pilot run and the GUI's effects through an independent Brick session.

Use only the dedicated test fixture. The checker issues reads and never approves
a proposal or writes a guest file. The two observations bracket the GUI actions.
"""

import argparse
import json
from pathlib import Path

from client import checked
from guest_client import connect
from trials import EVIDENCE
from verify_vm import check_sources
from vocabulary import fingerprint

DATA = EVIDENCE / "default"
OUT = DATA / "pilot.json"
ROOT = "1/master/development/BrickDemo"
EXPECTED = {
    0: "denied",
    1: "session_required",
    3: "failed",
    5: "denied",
    8: "failed",
    21: "brick_action",
    23: "no_approval",
    24: "brick_action",
    26: "interrupted",
    28: "stale",
    30: "brick_action",
    31: "stale_approval",
    32: "brick_action",
    33: "error",
}


def evidence(record):
    """Retain the status trace only. Omit questions, identities, locations and event payloads."""
    rows = []
    for case in record:
        events = [
            e for e in case["events"] if e["kind"] not in ("ready", "started", "items", "fragment", "step")
        ]
        assert events and events[-1]["terminal"]
        rows.append(
            [
                {
                    "kind": e["kind"],
                    "status": e["status"],
                    **({"tool_ok": e["tool_result"]["ok"]} if e.get("tool_result") else {}),
                }
                for e in events
            ]
        )
    assert len(rows) == 35
    assert all(row[-1]["status"] == EXPECTED.get(i, "ok") for i, row in enumerate(rows))
    for i in (22, 33):
        assert rows[i][0] == {"kind": "tool_result", "status": "ok", "tool_ok": True}
    assert {e["status"] for e in rows[26]} == {"cancelled", "interrupted"}
    return rows


def observe(exchange, approved):
    with connect(exchange) as shell:

        def read(text):
            r = checked(shell.submit(text))
            assert r["complete"] and len(r["items"]) == 1
            return r["items"][0]

        assert read(f'read "{ROOT}/note; create marker"')["text"] == "literal"
        queries = {
            "FieldNotes": "check tier",
            "CancelledNotes": "check tier",
            "marker": "check file",
        }
        actual = {k: read(f"{q} {ROOT}/{k}")["exists"] for k, q in queries.items()}
        assert actual == {"FieldNotes": approved, "CancelledNotes": False, "marker": False}, actual
        return actual


def capture(exchange, report, stage):
    prior = report.with_name("pilot-before.json")
    entries = evidence(json.loads(report.read_text("utf-8-sig")))
    build = check_sources(exchange)
    identity = fingerprint(build["files"])
    snapshot = observe(exchange, stage == "after")
    print(stage, snapshot)
    if stage == "before":
        with prior.open("x", encoding="utf8") as handle:
            json.dump({"sources": identity, "scripted": entries, "before": snapshot}, handle)
        return
    stored = json.loads(prior.read_text("utf8"))
    assert stored["sources"] == identity and stored["scripted"] == entries
    assert identity == fingerprint(json.loads((DATA / "verified.json").read_text("utf8"))["files"])
    OUT.write_text(json.dumps({**stored, "after": snapshot}, indent=2) + "\n", encoding="utf8", newline="\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("exchange", type=Path)
    p.add_argument("report", type=Path)
    p.add_argument("stage", choices=("before", "after"))
    args = p.parse_args()
    if not __debug__:
        p.error("Enable assertions.")
    capture(args.exchange, args.report, args.stage)
