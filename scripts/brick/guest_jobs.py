"""Only run inside a newly authenticated, disposable guest through Brick."""

import sys

from guest import Guest


def run(exchange):
    with Guest(exchange) as first:
        first.fresh()

        def ok(command, **fields):
            r = first.send(command, **fields)
            assert r["status"] == "ok", (command, r)
            return r

        def program(path, body):
            ok(f"save text to {path} from input", input=body + "\n")

        program("software.py", "print(4729)")
        job = ok("run software.py behind")["items"][0]["id"]
        print("launched", job, flush=True)
        assert ok(f"wait for {job} up to 10 seconds")["items"][0]["exit"] == 0
        assert ok(f"read log {job}")["items"] == [{"stream": "stdout", "text": "4729\n"}]
        program(
            "report.py",
            "import os, sys\nprint(sys.argv[1:])\nprint(os.getenv('BRICK_STUDY'))\nprint(sys.stdin.read())\nprint('diagnostic',file=sys.stderr)",
        )
        ok('set environment BRICK_STUDY to "test"')
        ok('write in "input data" data.txt')
        r = ok(
            'run report.py "behind" "two words" with input from data.txt saving output to out.txt saving errors to err.txt'
        )
        assert "input data" in r["items"][0]["text"]
        assert "test" in r["items"][0]["text"]
        assert "two words" in r["items"][0]["text"] and "behind" in r["items"][0]["text"]
        assert ok("read err.txt")["items"][0]["text"] == "diagnostic"
        assert first.send("set environment PATH to x")["status"] == "denied"
        assert first.send('run "1/the one/build/brick/brick.py" behind')["status"] == "denied"
        with Guest(exchange) as second:
            assert second.send("show environment BRICK_STUDY")["status"] == "failed"
            for command in ("read log ", "operation details ", "wait for ", "stop operation "):
                result = second.send(command + job)
                assert result["status"] != "ok" and "4729" not in str(result), result
        program("fail.py", "raise SystemExit(7)")
        failed = first.send("run fail.py")
        assert failed["status"] == "failed" and failed["steps"][0]["exit"] == 7, failed
        program("sleep.py", "import time\ntime.sleep(15)")
        long_job = ok("run sleep.py behind")["items"][0]["id"]
        assert first.send("wait for " + long_job + " up to 1 second")["status"] == "timed_out"
        assert ok("operation details " + long_job)["items"][0]["state"] == "running"
        assert ok("stop operation " + long_job)["items"][0]["state"] == "cancelled"
        assert first.send("run sleep.py up to 1 second")["status"] == "timed_out"
        program("writer.py", "import sys\nprint('x'*300000)\nprint('y'*300000, file=sys.stderr)")
        r = first.send("run writer.py")
        assert r["status"] == "partial" and all(v > 0 for v in r["steps"][0]["dropped"].values()), r["steps"]
        assert not [x for x in ok("list operations started here")["items"] if x["state"] == "running"]
        print(
            "private logs, arguments, input, environment, exit status, timers, cancellation and bounded capture passed"
        )


if __name__ == "__main__":
    run(sys.argv[1])
