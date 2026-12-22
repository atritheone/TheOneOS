"""Service contract checks. No changes to packages, system configuration or credentials."""

import sys

from guest import Guest


def run(exchange):
    with Guest(exchange) as shell:
        shell.fresh()

        def ok(text):
            reply = shell.send(text)
            assert reply["status"] == "ok", (text, reply)
            assert all(isinstance(x, dict) for x in reply["items"]), (text, reply)
            return reply["items"]

        assert ok("version")[0]["version"]
        assert ok("role")[0]["role"]
        assert ok("terminal name")[0]["name"]
        assert ok("drive details 1")[0]["free"] > 0
        drive = ok("list drives then keep number and free")[0]
        assert set(drive) == {"number", "free"} and drive["number"] == 1
        assert ok("software details brick")[0]["name"].casefold() == "brick"
        assert ok("list software then keep name then count")[0]["count"] > 0
        ok("startup operations")
        assert ok("system performance")[0]["processes"] > 0
        assert ok("watch system performance every 1 seconds for 1 second")
        print("version, role, terminal, drives, software and performance passed", flush=True)
        assert isinstance(ok("network")[0]["connected"], bool)
        assert "address" in ok("network details")[0]
        ok("list network interfaces")
        ok("list wifi networks")
        assert "servers" in ok("dns status")[0] and "active" in ok("firewall status")[0]
        driver = ok("list system drivers then take 1")[0]["name"]
        assert ok("system driver details " + driver)[0]["name"] == driver
        assert ok("python status")[0]["health"] == "healthy"
        ok("python history")
        modules = ok("list python modules then take 3")
        if modules:
            assert ok("show python module " + modules[0]["name"])
        print("network snapshots, drivers and Python passed", flush=True)
        ok("write in ready temp.txt")
        token = shell.send("delete temp.txt")["steps"][0]["rubbish"][0]["id"]
        assert ok("rubbish details " + token)[0]["name"] == "temp.txt"
        assert ok('list rubbish then where id is "' + token + '" then count') == [{"count": 1}]
        ok("restore id " + token + " to new.txt")
        assert ok("read new.txt")[0]["text"] == "ready"
        assert shell.send("rubbish details " + token)["code"] == "not_found"
        print("private rubbish metadata and restore by ID passed", flush=True)


if __name__ == "__main__":
    run(sys.argv[1])
