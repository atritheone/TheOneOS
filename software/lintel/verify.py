"""Offline smoke tests against a fresh, isolated native installation."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from release import HERE, inspect


def check(program, lab):
    profile = lab / "profile"
    profile.mkdir()
    cwd = lab / "work"
    cwd.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("LINTEL_")}
    env["LOCALAPPDATA"] = str(profile)
    env["PATH"] = str(Path(sys.executable).parent)
    env["LINTEL_NO_BROKER"] = "1"

    def call(*args, data=b"", settings=env):
        return subprocess.run(
            [program, "--local", *args],
            cwd=cwd,
            env=settings,
            input=data,
            capture_output=True,
            timeout=60,
            check=True,
        ).stdout.decode("utf8")

    def execute(text):
        return json.loads(call("--here", "execute", text))

    status = json.loads(call("--status"))
    assert status["runtime"] == "windows-native"
    assert status["directives"] == 281 and status["headless"] == 259
    assert status["drives"][0]["source"] == "local"
    target = cwd / "orders.csv"
    target.write_bytes(b"price,units\n2,3\n10,4\n")
    assert execute("read orders.csv as csv then total price times units")["items"][0]["sum"] == 46
    change = execute("copy orders.csv to example.csv")["steps"][0]["change"]
    assert (cwd / "example.csv").read_bytes() == target.read_bytes()
    execute("undo change " + change)
    assert not (cwd / "example.csv").exists()
    with zipfile.ZipFile(cwd / "example.zip", "w") as out:
        out.writestr("folder/example", "passed")
    unpack = execute("unpack example.zip to result")
    assert (cwd / "result/folder/example").read_bytes() == b"passed"
    execute("undo change " + unpack["steps"][0]["change"])
    frames = call(
        "session", "--jsonl", data=b'{"op":"submit","id":"one","text":"tier"}\n{"op":"close","id":"end"}\n'
    )
    assert json.loads(frames.splitlines()[0])["kind"] == "ready"
    assert any(json.loads(row).get("cwd") == "1/" for row in frames.splitlines()[1:])
    sentinel = profile / "private.txt"
    sentinel.write_text("private", encoding="utf8")
    source = cwd / "probe.py"
    source.write_text(
        "import ctypes as c\nfrom pathlib import Path\n"
        "token=c.c_void_p()\nflag=c.c_uint()\nsize=c.c_uint()\n"
        "assert c.windll.advapi32.OpenProcessToken(c.c_void_p(-1),8,c.byref(token))\n"
        "assert c.windll.advapi32.GetTokenInformation(token,29,c.byref(flag),4,c.byref(size)) and flag.value==1\n"
        f"try: Path({str(sentinel)!r}).read_bytes()\n"
        "except PermissionError: pass\nelse: raise AssertionError('unexpected private access')\n"
        "Path('answer').write_text('42')\n",
        encoding="utf8",
    )
    prior = cwd / "prior.txt"
    prior.write_text("original")
    with source.open("a") as script:
        script.write("Path('prior.txt').unlink()\n")
    call("run probe.py")
    assert not prior.exists()
    assert (cwd / "answer").read_text() == "42"
    assert execute("list changes then take 1")["items"][0]["directive"] == "run"
    change = execute("list changes then take 1")["items"][0]["id"]
    execute("undo change " + change)
    assert prior.read_text() == "original" and not (cwd / "answer").exists()
    warm = dict(env)
    del warm["LINTEL_NO_BROKER"]
    try:
        for _ in range(2):
            assert json.loads(call("execute", "tier", settings=warm))["cwd"] == "1/"
    finally:
        subprocess.run([program, "--shutdown"], cwd=cwd, env=warm, check=True, timeout=10)
    print(
        "Passed isolated launch, tier mapping, typed pipeline, copy, archive, undo, JSONL, AppContainer and worker checks."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    args = parser.parse_args()
    installer = HERE / "LintelSetup.pyz"
    inspect(installer)
    with tempfile.TemporaryDirectory(prefix="Lintel-Lab-") as tmp:
        lab = Path(tmp)
        subprocess.run([sys.executable, "-I", installer, "--lab", lab], check=True)
        check(lab / "bin/lintel.exe", lab)
