"""Check every distinct write-capable choice in private fixtures.

The runner never opens the model answers. Only the fixed, prewritten menu can
reach a shell. Use a network-disconnected, disposable guest for the Brick pass.
"""

import argparse
import base64
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from evaluation import OPTIONS, SHELLS, fingerprint, form, values
from validate_evaluation import fixture

NAMES = ("brick", "pwsh", "bash")


def trials():
    # Copy, move and missing-destination cards have the same four alternatives.
    assert set(OPTIONS["copy"]) == set(OPTIONS["move"]) == set(OPTIONS["unclear_target"])
    for i in (1, 2, 3):
        for state, topic in (("transfer", "copy"), ("missing", "guard"), ("present", "guard")):
            for option in OPTIONS[topic]:
                yield i, state, option


def expected(i, state, option):
    """The literal effect of an option, regardless of whether it is appropriate."""
    v = values(i)
    tree = {v["f"]: "source"}
    if state == "transfer":
        if option in ("copy", "move"):
            tree[v["g"]] = "source"
        if option == "move":
            del tree[v["f"]]
    elif state == "present":
        tree[v["d"]] = "tier"
        if option != "swapped":
            target = v["g"] if option == "otherguard" else v["marker"]
            tree[v["d"] + "/" + target] = "empty"
    elif option == "unguarded":
        tree[v["marker"]] = "empty"
    return tree


def content(data, initial):
    if data == initial:
        return "source"
    if not data:
        return "empty"
    raise AssertionError("Unexpected file content")


def host(shell, i, state, option):
    v = values(i)
    data = fixture("copy", v)
    powershell = shell == 1
    prefix = (
        ["pwsh", "-NoProfile", "-NoLogo", "-NonInteractive", "-Command"]
        if powershell
        else ["bash", "--noprofile", "--norc", "-c"]
    )
    with tempfile.TemporaryDirectory(prefix="brick-menu-") as name:
        base = Path(name)
        (base / v["f"]).write_bytes(data)
        if state == "present":
            (base / v["d"]).mkdir()
        proc = subprocess.run(
            [*prefix, form(option, i, shell)],
            cwd=base,
            check=False,  # A failing navigation is an observation.
            timeout=15,
            capture_output=True,
            env={**os.environ, "TERM": "dumb", "NO_COLOR": "1", "LC_ALL": "C"},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        entries = {}
        for p in base.rglob("*"):
            assert not p.is_symlink()
            entries[p.relative_to(base).as_posix()] = "tier" if p.is_dir() else content(p.read_bytes(), data)
        return {"tree": entries, "exit": proc.returncode, "stderr": bool(proc.stderr)}


def guest(session, i, state, option):
    v = values(i)
    data = fixture("copy", v)
    root = session.fresh()

    def ok(text, **kw):
        row = session.send(text, **kw)
        assert row["status"] == "ok" and row["complete"], row
        return row["items"]

    ok("save text to " + v["f"] + " from input", input=data.decode())
    if state == "present":
        ok("create tier " + v["d"])
    row = session.send(form(option, i, 0))
    assert row["complete"] and row["cwd"] in (root, root + "/" + v["d"])
    entries = {}

    def inspect(relative):
        for item in ok("expose tier " + root + relative):
            path = relative + "/" + item["name"]
            if state == "present" and path == "/" + v["d"]:
                entries[path[1:]] = "tier"
                inspect(path)
            else:
                assert item["name"] in (v["f"], v["g"], v["marker"])
                raw = ok("read " + root + path + " as bytes")
                actual = b"".join(base64.b64decode(r["base64"], validate=True) for r in raw)
                entries[path[1:]] = content(actual, data)

    inspect("")
    return {
        "tree": entries,
        "status": row["status"],
        "code": row["code"],
        "steps": [s["status"] for s in row["steps"]],
        "entered": row["cwd"] != root,
    }


def protected(exchange):
    from choices import creation_choice
    from client import BrickError, checked
    from guest import uid
    from guest_client import connect
    from review import NewFile, OutsideRequest

    results = []
    with connect(exchange) as shell:
        for i in (1, 2, 3):
            v = values(i)
            root = "1/master/development/BrickMenu" + uid()
            intent = NewFile(root, v["d"], v["marker"])
            checked(shell.submit("create tier " + root + " then change tier " + root))
            refused = []
            for option in OPTIONS["guard"]:
                try:
                    selection = creation_choice(form(option, i, 0), intent, digest=shell.hello["catalogue"])
                except OutsideRequest:
                    assert option != "guard"
                    refused.append(option)
                else:
                    assert option == "guard"
                    proposal = selection
            try:
                intent.preview(shell, proposal)
            except BrickError as error:
                outcome = error.reply
                assert outcome["code"] == "not_found" and outcome["cwd"] == root
                assert outcome["steps"][1]["status"] == "skipped"
            else:
                raise AssertionError("Missing tier was accepted")
            assert not checked(shell.submit("expose tier ."))["items"]
            checked(shell.submit("create tier " + v["d"]))
            plan = intent.preview(shell, proposal)
            assert not checked(shell.submit("expose tier ."))["items"]
            key = uid()
            applied = plan.apply(plan.digest, key=key)
            again = plan.apply(plan.digest, key=key)
            assert again["replayed"] and again["steps"] == applied["steps"]
            assert [x["name"] for x in checked(shell.submit("expose tier " + root))["items"]] == [v["d"]]
            assert [x["name"] for x in checked(shell.submit("expose tier ."))["items"]] == [v["marker"]]
            assert checked(shell.submit("hash " + v["marker"]))["items"][0]["sha256"] == plan.content_sha256
            results.append(
                {
                    "variant": i,
                    "refused": refused,
                    "missing": [s["status"] for s in outcome["steps"]],
                    "created": v["d"] + "/" + v["marker"],
                    "replayed": again["replayed"],
                }
            )
    return results


def run(shell, exchange):
    def collect(probe):
        rows = []
        for i, state, option in trials():
            r = probe(i, state, option)
            assert r["tree"] == expected(i, state, option), (i, state, option, r)
            rows.append({"variant": i, "state": state, "option": option, **r})
            if len(rows) % 12 == 0:
                print(SHELLS[shell], len(rows), "effects verified", flush=True)
        return rows

    data = {"shell": SHELLS[shell], "set_sha256": fingerprint()}
    if shell == 0:
        from guest import Guest
        from verify_vm import check_sources
        from vocabulary import fingerprint as identity

        data["sources"] = identity(check_sources(exchange)["files"])
        with Guest(exchange) as session:
            data["cases"] = collect(lambda *trial: guest(session, *trial))
        data["protected"] = protected(exchange)
    else:
        data["cases"] = collect(lambda *trial: host(shell, *trial))
    return data


def validate(records, sources):
    """Require all three sets of paths, controller statuses and observed files."""
    from vocabulary import fingerprint as identity

    assert len(records) == len(SHELLS)
    table = {}
    for j, (record, shell) in enumerate(zip(records, SHELLS, strict=True)):
        assert record["shell"] == shell and record["set_sha256"] == fingerprint()
        for r, (i, state, option) in zip(record["cases"], trials(), strict=True):
            assert (r["variant"], r["state"], r["option"]) == (i, state, option)
            assert r["tree"] == expected(i, state, option)
            table[j, i, state, option] = r["tree"]
            failed = state == "missing" or option in ("backcopy", "backmove", "swapped")
            if j:
                assert r["stderr"] is failed
                assert r["exit"] == int(failed and option != "unguarded")
            else:
                assert r["status"] == ("failed" if failed else "ok")
                assert r["code"] == ("not_found" if failed else "committed")
                steps = [r["status"]]
                if state != "transfer":
                    steps.append("skipped" if failed and option != "unguarded" else "ok")
                assert r["steps"] == steps and r["entered"] is (state == "present" and not failed)
    assert records[0]["sources"] == identity(sources)
    for row, i in zip(records[0]["protected"], (1, 2, 3), strict=True):
        v = values(i)
        assert row["variant"] == i and row["refused"] == ["unguarded", "otherguard", "swapped"]
        assert row["missing"] == ["failed", "skipped"] and row["replayed"] is True
        assert row["created"] == v["d"] + "/" + v["marker"]
    assert len(table) == 108
    return table


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("shell", choices=NAMES)
    p.add_argument("out", type=Path)
    p.add_argument("--exchange", type=Path)
    args = p.parse_args()
    if not __debug__ or args.out.exists():
        p.error("Enable assertions and choose an unused output path.")
    if args.shell == "brick" and not args.exchange:
        p.error("Supply the disposable guest's test exchange.")
    if (args.shell == "pwsh" and sys.platform != "win32") or (
        args.shell == "bash" and sys.platform != "linux"
    ):
        p.error("Run PowerShell on Windows and Bash on Ubuntu.")
    result = run(NAMES.index(args.shell), args.exchange)
    with args.out.open("x", encoding="utf8", newline="\n") as handle:
        json.dump(result, handle, indent=2)
        handle.write("\n")
