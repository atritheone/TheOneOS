"""Python tooling, managed test/build jobs, disposable Git data and real file effects."""

import sys

from guest import Guest


def run(exchange):
    with Guest(exchange) as shell:
        root = shell.fresh()

        def ok(text, **kwargs):
            reply = shell.send(text, **kwargs)
            assert reply["status"] == "ok", (text, reply)
            return reply

        def source(path, body):
            ok("save text to project/" + path + " from input", input=body)

        ok("create tier project")
        source("main.py", "def output():   \n    return 42\n\nprint(output())\n")
        source("test_search.py", "assert 3*22 == 66\n")
        source("test_bad.py", "raise SystemExit(6)\n")
        source("build.py", "print('test build finished')\n")
        assert ok("show project project")["items"][0]["sources"] == 4
        assert ok("find references to output in project")["items"][0]["line"] == 4
        plan = ok("format project project as a preview")["steps"][0]["plan"]
        ok("apply plan " + plan)
        assert ok("read first 1 from project/main.py")["items"][0]["text"] == "def output():"
        assert len(ok("list tests in project")["items"]) == 2
        passed = ok('run tests in project matching "search" up to 1 minute')
        assert len(passed["items"]) == 1 and passed["items"][0]["exit"] == 0
        failed = shell.send("run tests in project")
        assert failed["code"] == "tests_failed" and failed["status"] == "failed", failed
        assert ok("show failed tests")["items"][0]["exit"] == 6
        build = ok("build project project")
        assert build["items"][0]["exit"] == 0 and "test build finished" in str(build["items"])
        ok("show build outputs")
        print("Python inspection, format preview, Runner tests, failure and build passed", flush=True)
        ok("start repository in repo")
        ok("write in first repo/note.txt then stage repo/note.txt")
        ok("commit staged changes in repo with message initial")
        ok("create branch other in repo")
        ok("write in second repo/note.txt then stage repo/note.txt")
        ok("commit staged changes in repo with message second")
        assert len(ok("show branches in repo")["items"]) == 2
        assert len(ok("show history of repo/note.txt")["items"]) == 2
        ok("switch to branch other in repo")
        assert len(ok("read repo/note.txt")["items"]) == 1
        ok("write in dirty repo/note.txt")
        assert shell.send("switch to branch main in repo")["code"] == "dirty_worktree"
        assert shell.send("fetch updates for repo")["code"] == "provider_unavailable"
        assert "dirty" in str(ok("show difference in repo for note.txt")["items"])
        ok("change tier project")
        assert shell.send("stage " + root + "/repo/note.txt")["code"] == "outside_workspace"
        print("Git object, history, diff, branch isolation and remote refusal passed", flush=True)


if __name__ == "__main__":
    run(sys.argv[1])
