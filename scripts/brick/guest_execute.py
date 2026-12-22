"""One-shot adapter, including system services loaded on first use."""

import sys

from guest import LANGUAGE, Guest


def run(root):
    client = Guest(root)
    with client as shell:
        directory = shell.fresh()
        assert LANGUAGE.digest == shell.hello["catalogue"]
        assert shell.send('write in "print(4729)" software.py')["status"] == "ok"

        def execute(text, code=0):
            raw = shell.transport("brick", directive=text, timeout_seconds=20)
            assert raw["exit_code"] == code, (text, raw)
            result = raw["result"]
            assert result["format"] == 2 and result["passed"] == (code == 0), (text, result)
            assert result["import_ms"] > 0 and result["setup_ms"] > 0
            return result

        for text in ("use brick 1", "use brick 2", "using brick 2 tier"):
            assert execute(text, 2)["status"] == "failed"
        assert execute("tier")["items"] == [{"path": "1/"}]
        assert execute("help read")["items"][0]["name"] == "read"
        assert execute("show time in UTC")["items"][0]["unix"] > 1700000000
        assert execute("version")["items"]
        assert execute("python status")["steps"][0]["data"]["health"] == "healthy"
        assert execute("create", 2)["code"] == "invalid_arguments"
        assert execute("change tier " + directory + " then create note.txt")["steps"][1]["changed"] == 1
        assert shell.send("check file note.txt")["items"][0]["exists"]
        assert execute("change tier " + directory + " then read missing.log", 1)["code"] == "not_found"
        command = (
            "change tier " + directory + " then run software.py behind then wait for it then read its log"
        )
        assert execute(command)["items"] == [{"stream": "stdout", "text": "4729\n"}]
        page = execute('read "1/the one/build/brick/brick.py" from 1 to 230', 1)
        assert page["status"] == "partial" and page["reason"] == "use_session_for_paging"
        assert not page["complete"] and page["next"] is None
    print("one-shot defaults, service loading, result codes, paging and Runner passed")


if __name__ == "__main__":
    run(sys.argv[1])
