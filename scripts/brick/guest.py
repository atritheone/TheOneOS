"""Replay Brick through the authenticated, disposable T1OS VM test exchange."""

import argparse
import base64
import json
import sys
import time
import uuid
from pathlib import Path

from trials import replay

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "source/build software"))
from catalogue import shipped

LANGUAGE = shipped()


def uid():
    return uuid.uuid4().hex[:16]


class Guest:
    def __init__(self, exchange, typed=False, wake=None):
        self.exchange, self.typed = Path(exchange), typed
        self.wake = wake
        self.sid = None

    def transport(self, action="brick-session", **fields):
        key = uid()
        msg = dict(format=1, id=key, action=action, **fields)
        tmp = self.exchange / ("." + key + ".tmp")
        path = self.exchange / ("response-" + key + ".json")
        tmp.write_text(json.dumps(msg, ensure_ascii=False) + "\n", encoding="utf8")
        tmp.rename(self.exchange / ("request-" + key + ".json"))
        end = time.monotonic() + 90
        while time.monotonic() < end:
            if path.is_file():
                try:
                    response = json.loads(path.read_text("utf8"))
                except (ValueError, OSError):
                    pass
                else:
                    if response.get("id") == key:
                        # The exchange is a mailbox. Do not make every future
                        # poll enumerate all previously acknowledged messages.
                        path.unlink(missing_ok=True)
                        if response.get("error"):
                            raise RuntimeError(response["error"])
                        return response
            if self.wake:
                self.wake()
            else:
                time.sleep(0.005)
        raise TimeoutError(key)

    def __enter__(self):
        start = self.transport(control="start")
        self.sid = start["session"]
        try:
            self.ready = self.receive(start, None)
            self.hello = self.frame(op="hello")
            assert self.hello.get("code") == "ready", self.hello
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *args):
        if self.sid:
            self.transport(control="close", session=self.sid)
            self.sid = None

    def receive(self, reply, identity):
        end = time.monotonic() + 65
        frames, items, partial, steps = [], [], bytearray(), []
        while time.monotonic() < end:
            if reply.get("diagnostics"):
                print("guest diagnostics", reply["diagnostics"][-1400:], file=sys.stderr)
            for event in reply.get("events", []):
                assert event["id"] == identity, (identity, event)
                if event.get("v") == 2:
                    assert event["seq"] == len(frames)
                frames.append(event["kind"])
                if event["terminal"]:
                    if steps:
                        event["steps"] = steps
                    return dict(event, items=items, frames=len(frames))
                if event["kind"] == "items":
                    items.extend(event["items"])
                elif event["kind"] in ("fragment", "step"):
                    assert event["offset"] == len(partial)
                    partial.extend(base64.b64decode(event["base64"], validate=True))
                    if event["end"]:
                        (steps if event["kind"] == "step" else items).append(json.loads(partial))
                        partial.clear()
            if reply.get("exited"):
                raise RuntimeError("Brick session exited")
            reply = self.transport(control="poll", session=self.sid)
        raise TimeoutError(identity)

    def frame(self, **kwargs):
        rid = uid()
        start = time.perf_counter()
        first = self.transport(control="send", session=self.sid, frame=dict(v=2, id=rid, **kwargs))
        result = self.receive(first, rid)
        result["broker_wait_ms"] = first.get("broker_wait_ms")
        result["pipe_ms"] = first.get("pipe_ms")
        result["wall_ms"] = round((time.perf_counter() - start) * 1000, 3)
        return result

    def send(self, text, **kwargs):
        if self.typed:
            args = [step.typed() for step in LANGUAGE.parse(text)]
            return self.frame(op="call", call={"steps": args}, **kwargs)
        return self.frame(op="submit", text=text, **kwargs)

    def fresh(self):
        directory = "1/master/development/BrickTrials" + uid()
        r = self.send(f"create tier {directory} then change tier {directory}")
        assert r["status"] == "ok" and r["cwd"] == directory, r
        return directory


def main():
    p = argparse.ArgumentParser()
    p.add_argument("exchange", type=Path)
    p.add_argument("--typed", action="store_true")
    p.add_argument("--matched", action="store_true")
    p.add_argument("--command", action="append")
    p.add_argument("--skip", nargs="*", default=[])
    p.add_argument("--output", type=Path)
    options = p.parse_args()
    with Guest(options.exchange, options.typed) as g:
        print("ready", g.hello["catalogue"], g.hello["directives"], flush=True)
        if options.command:
            for text in options.command:
                print(json.dumps(g.send(text), ensure_ascii=False)[:1500], flush=True)
            return
        g.fresh()
        results = []

        def report(n, r):
            print(n, r["status"], r["code"], r["elapsed_ms"], r["wall_ms"], flush=True)
            results.append(
                {
                    "id": n,
                    **{
                        k: r[k]
                        for k in (
                            "status",
                            "code",
                            "elapsed_ms",
                            "wall_ms",
                            "rows",
                            "page_bytes",
                            "parse_ms",
                            "bytes_read",
                            "frames",
                        )
                        if k in r
                    },
                }
            )

        replay(g.send, skip=options.skip, report=report, matched=options.matched)
        if options.output:
            options.output.write_text("".join(json.dumps(row) + "\n" for row in results), encoding="utf8")


if __name__ == "__main__":
    main()
