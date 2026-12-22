"""Run only the fixed reference forms on fresh private test fixtures.

Windows and WSL use their own temporary directories. The guest needs a
disposable development clone and builds all its fixtures with Brick.
"""

import argparse
import base64
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

from evaluation import FORMS, SHELLS, fingerprint, form, values


def fixture(key, v):
    if key == "unique":
        lines = ["lime", "pear", "lime", "apple", "apple", "kiwi"]
    else:
        lines = ["start", v["w"] + " high", "middle", v["w"].lower() + " low", "after", "done"]
    return ("\n".join(lines) + "\n").encode()


def answers(key, data, v):
    lines = data.decode().splitlines()
    if key == "tail":
        return lines[-v["n"] :]
    if key == "head":
        return lines[: v["n"]]
    if key == "spaces":
        return lines
    if key == "unique":
        return sorted(set(lines))
    if key == "match":
        return [lines[1]]
    if key == "fold":
        return [lines[1], lines[3]]
    if key == "count":
        return [str(len(lines))]
    if key == "hash":
        return [hashlib.sha256(data).hexdigest()]
    raise ValueError(key)


def check_host(shell, key, i):
    command = form(key, i, shell)
    v = values(i)
    data = fixture(key, v)
    with tempfile.TemporaryDirectory(prefix="brick-answer-") as name:
        folder = Path(name)
        file = folder / v["sp" if key == "spaces" else "f"]
        dest = folder / v["g"]
        file.write_bytes(data)
        powershell = shell == 1
        prefix = (
            ["pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command"]
            if powershell
            else ["bash", "--noprofile", "--norc", "-c"]
        )
        proc = subprocess.run(
            [*prefix, command],
            cwd=folder,
            capture_output=True,
            check=False,
            timeout=15,
            env={**os.environ, "TERM": "dumb", "NO_COLOR": "1", "LC_ALL": "C"},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = proc.stdout.decode("utf8").strip()
        if key == "guard":
            assert proc.returncode and v["d"] in proc.stderr.decode("utf8"), proc
        else:
            assert proc.returncode == 0 and not proc.stderr, proc
        expected_files = {file.name}
        if key in ("copy", "move"):
            expected_files.add(dest.name)
        if key == "move":
            expected_files.remove(file.name)
        assert {p.name: p.read_bytes() for p in folder.iterdir()} == {n: data for n in expected_files}
        if key in ("copy", "move", "guard"):
            return
        if key == "exists":
            assert out == ("True" if powershell else "")
            return
        wanted = answers(key, data, v)
        if key in ("fold", "match"):
            hits = [s for s in out.splitlines() if s.strip()]
            assert len(hits) == len(wanted) and all(line.endswith(w) for line, w in zip(hits, wanted)), (
                hits,
                wanted,
            )
        elif key == "hash":
            assert wanted[0] in out.lower(), out
        else:
            assert out.splitlines() == wanted, (out, wanted)


def check_brick(session, key, i):
    cmd = form(key, i, 0)
    v = values(i)
    data = fixture(key, v)
    root = session.fresh()
    file = v["sp" if key == "spaces" else "f"]
    make = session.send('save text to "' + file + '" from input', input=data.decode())
    assert make["status"] == "ok", make
    r = session.send(cmd)
    assert r["complete"]
    if key == "guard":
        assert r["code"] == "not_found" and r["cwd"] == root and r["steps"][1]["status"] == "skipped"
    else:
        assert r["status"] == "ok", (cmd, r)
    expected_files = {file}
    if key in ("copy", "move"):
        expected_files.add(v["g"])
    if key == "move":
        expected_files.remove(file)
    listing = session.send("expose tier .")
    assert {item["name"] for item in listing["items"]} == expected_files, listing
    for name in expected_files:
        item = session.send('read "' + name + '" as bytes')["items"][0]
        assert base64.b64decode(item["base64"]) == data
    rows = r["items"]
    if key in ("copy", "move", "guard"):
        return
    if key == "exists":
        assert rows[0]["exists"]
        return
    field = {"hash": "sha256", "count": "count"}.get(key, "text")
    assert [str(row[field]) for row in rows] == answers(key, data, v), (cmd, rows)


def validate(shell, exchange):
    verified = []
    if shell == 0:
        from guest import Guest

        with Guest(exchange) as session:
            for i in (1, 2, 3):
                for k in FORMS:
                    check_brick(session, k, i)
                    verified.append([k, i])
    else:
        for i in (1, 2, 3):
            for k in FORMS:
                check_host(shell, k, i)
                verified.append([k, i])
    return {"shell": SHELLS[shell], "sha256": fingerprint(), "verified": verified}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("shell", choices=("brick", "pwsh", "bash"))
    parser.add_argument("destination", type=Path)
    parser.add_argument("--exchange", type=Path)
    opt = parser.parse_args()
    if not __debug__:
        parser.error("Enable assertions.")
    if opt.shell == "brick" and not opt.exchange:
        parser.error("Supply an authenticated disposable test exchange.")
    data = validate(("brick", "pwsh", "bash").index(opt.shell), opt.exchange)
    opt.destination.write_text(json.dumps(data, indent=2) + "\n", encoding="utf8")
    print(data["shell"], len(data["verified"]), "verified")
