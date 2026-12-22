"""Exercise the concurrent JSONL control path through the real Operations bridge."""

import sys
import time

from guest import Guest, uid


def run(exchange):
    with Guest(exchange) as shell:
        shell.fresh()
        assert shell.send("create notes")["status"] == "ok"
        for kind in ("cancel", "submit", "call"):
            identity, cancel = uid(), uid()
            request = {
                "v": 2,
                "id": identity,
                "op": "submit",
                "text": "watch notes for changes for 10 seconds",
            }
            signal = {"v": 2, "id": cancel, "op": kind}
            if kind == "cancel":
                signal["target"] = identity
            elif kind == "submit":
                signal["text"] = "cancel request " + identity
            else:
                signal["call"] = {"id": "jobs.cancel_request", "args": {"target": identity}}
            first = shell.transport(control="send", session=shell.sid, frame=request)
            frames = list(first.get("events", []))
            end = time.monotonic() + 4
            while not frames and time.monotonic() < end:
                frames.extend(shell.transport(control="poll", session=shell.sid).get("events", []))
            assert [e["kind"] for e in frames] == ["started"], frames
            result = shell.transport(control="send", session=shell.sid, frame=signal)
            frames.extend(result.get("events", []))
            while sum(e["terminal"] for e in frames) < 2 and time.monotonic() < end:
                frames.extend(shell.transport(control="poll", session=shell.sid).get("events", []))
            finals = [(e["id"], e["code"]) for e in frames if e["terminal"]]
            assert finals == [(identity, "cancelled"), (cancel, "interrupt_requested")], frames
            assert shell.frame(op="cancel", target=identity)["code"] == "not_running"
            assert shell.send("tier")["status"] == "ok"
            print(kind, "cancelled a live watch, emitted 2 receipts and kept the session open", flush=True)


if __name__ == "__main__":
    run(sys.argv[1])
