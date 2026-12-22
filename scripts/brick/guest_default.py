"""Exercise the default shell on an authenticated test exchange, including built-in suites."""

import json
import sys

from guest import Guest, uid

SUITES = (
    "parsing",
    "files",
    "directives",
    "development",
    "rubbish",
    "search",
    "operations",
    "dogfood",
    "integrated",
)


class Default(Guest):
    def __enter__(self):
        reply = self.transport(control="start")
        self.sid = reply["session"]
        self.ready = self.receive(reply, None)
        return self

    def issue(self, text):
        identity = uid()
        response = self.transport(
            control="send", session=self.sid, frame={"id": identity, "op": "submit", "text": text}
        )
        return self.receive(response, identity)


def run(exchange):
    with Default(exchange) as shell:
        directory = "1/master/development/BrickDefault" + uid()
        assert shell.issue(f"create tier {directory}; change tier {directory}")["status"] == "ok"
        for text in ("use brick 1", "use brick 2", "using brick 2 create unsafe", "check compatibility tier"):
            assert shell.issue(text)["status"] == "failed"
        assert not shell.issue("check file unsafe")["items"][0]["exists"]
        reply = shell.issue('write in "hello" "log" then read "log"')
        assert reply["status"] == "ok" and reply["items"][0]["text"] == "hello", reply
        assert shell.issue('write in "print(4729)" software.py')["status"] == "ok"
        job = shell.issue("run software.py behind then wait for it then read its log")
        assert job["items"] == [{"stream": "stdout", "text": "4729\n"}], job
        print("unversioned first request, retired switches, literal operands and Runner passed", flush=True)
    for suite in SUITES:
        raw = shell.transport("brick", directive="test " + suite, timeout_seconds=60)
        assert raw["exit_code"] == 0 and not raw["timed_out"] and not raw["stdout_truncated"], (suite, raw)
        results = [
            json.loads(row["text"]) for row in raw["result"]["items"] if row["text"].startswith('{"checks"')
        ]
        assert results and all(
            row["passed"] and not row["errors"] and all(row["checks"].values()) for row in results
        ), (suite, results)
        n = len(results[-1]["checks"])
        assert suite != "directives" or n >= 29
        print(suite, n, "passed", flush=True)


if __name__ == "__main__":
    run(sys.argv[1])
