"""Check interruption and recovery in two boots of the same disposable test VM.

The runner powers the test clone off or resets it only after PUBLISHING. This
client never operates on the hypervisor or on the user's regular VM.
"""

import argparse
import hashlib
import json
import time
from pathlib import Path

from guest import Guest, uid

COUNT = 110
ACTION = 'replace old with new in project matching "*.txt" once per file'


def prepare(exchange, fixture):
    if fixture.exists():
        raise FileExistsError(fixture)
    # Deliberately keep the two guest sessions open until power is lost.
    writer = Guest(exchange).__enter__()
    root = writer.fresh()
    assert writer.send("create tier project")["status"] == "ok"
    paths = [f"project/f{n:03}.txt" for n in range(COUNT)]
    made = writer.send("write old to " + " and ".join(paths) + " as lines")
    assert made["status"] == "ok", made
    probe = Guest(exchange).__enter__()
    assert not probe.hello["pending_changes"]
    assert probe.send("change tier " + root)["status"] == "ok"
    key = uid()
    fixture.write_text(json.dumps({"root": root, "key": key}), encoding="utf8")
    first = writer.transport(
        control="send",
        session=writer.sid,
        frame={"v": 2, "id": uid(), "op": "submit", "text": ACTION, "key": key},
    )
    if any(e["terminal"] for e in first.get("events", [])):
        raise RuntimeError("Writer already exited. Do not reset the VM.")
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        if probe.send("read " + paths[0])["items"][0]["text"] == "new":
            if probe.send("read " + paths[-1])["items"][0]["text"] == "old":
                print("PUBLISHING", flush=True)
                return
            break
    raise TimeoutError("Missed the write window. Do not reset the VM.")


def verify(exchange, fixture):
    saved = json.loads(fixture.read_text("utf8"))
    with Guest(exchange) as shell:
        assert len(shell.hello["pending_changes"]) == 1, shell.hello
        assert shell.send("change tier " + saved["root"])["status"] == "ok"
        changed, untouched = [
            shell.send("search " + s + " in project then count")["items"][0]["count"] for s in ("new", "old")
        ]
        assert changed > 0 and untouched > 0 and changed + untouched == COUNT, (changed, untouched)
        result = shell.send("recover changes")
        assert result["code"] == "recovered", (
            result["code"],
            result["steps"][0]["code"],
            [row.get("conflicts", [])[:3] for row in result["items"]],
        )
        assert not shell.frame(op="hello")["pending_changes"]
        hashes = shell.send("hash project recursively including hidden")["items"]
        assert len(hashes) == COUNT, len(hashes)
        assert all(item["sha256"] == hashlib.sha256(b"old\n").hexdigest() for item in hashes)
        again = shell.send(ACTION, key=saved["key"])
        assert again["code"] == "outcome_unknown", again
        assert shell.send("hash project recursively including hidden")["items"] == hashes
        stats = {
            "files": COUNT,
            "published": changed,
            "untouched": untouched,
            "recovered": len(hashes),
            "replay": again["code"],
            "pending_after": 0,
        }
    from verify_vm import check_sources

    sources = check_sources(exchange)
    print(json.dumps(stats))
    stats.update(catalogue=sources["catalogue"], sources=sources["files"])
    (fixture.parent / "recovery-results.json").write_text(
        json.dumps(stats, indent=2) + "\n", encoding="utf8", newline="\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("exchange", type=Path)
    parser.add_argument("stage", choices=("prepare", "verify"))
    args = parser.parse_args()
    (prepare if args.stage == "prepare" else verify)(
        args.exchange, args.exchange.parent / "recovery-fixture.json"
    )
