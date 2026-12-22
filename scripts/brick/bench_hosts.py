"""Repeat the host-side shell timings using native disposable fixtures.

Python prepares bytes, maintains pipes and checks answers. Each measured line
is a fixed PowerShell command or a Bash command using installed utilities.
Run on the Windows host with Ubuntu WSL. No changes to user profiles.
"""

import argparse
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from trials import FIXTURES, LOG

ROOT = Path(__file__).resolve().parents[2]
SOURCE = Path("source/build software/brick/brick.py")
DATA = LOG.replace("503", "504").replace("ERROR", "FAIL").encode()
COMMANDS = {
    "location": ("(Get-Location).Path", "pwd"),
    "tail": ("Get-Content app.log -Tail 2", "tail -n 2 app.log"),
    "find": (
        "Select-String -SimpleMatch FAIL app.log | Select-Object -ExpandProperty Line",
        "grep -nF FAIL app.log",
    ),
    "hash": ("(Get-FileHash app.log).Hash", "sha256sum app.log"),
    "source": (
        "Select-String -Path brick.py -SimpleMatch 'def checksyntax(' | ForEach-Object { \"$($_.LineNumber) $($_.Line)\" }",
        "grep -inF 'def checksyntax(' brick.py",
    ),
}
COMMANDS["workflow"] = tuple("; ".join(COMMANDS[t][i] for t in ("tail", "find", "hash")) for i in (0, 1))
WSL_FIXTURE = """
import shutil, subprocess, sys, tempfile
from pathlib import Path
with tempfile.TemporaryDirectory(prefix="brick-host-") as root:
    shutil.copyfile("source/build software/brick/brick.py", Path(root)/"brick.py")
    (Path(root)/"app.log").write_bytes(bytes.fromhex(sys.argv[1]))
    status = subprocess.run(["bash", "--noprofile", "--norc", "-s"], cwd=root)
sys.exit(status.returncode)
"""


class Host:
    def __init__(self, kind):
        self.kind = kind
        self.wsl = kind == "bash"
        self.temp = tempfile.TemporaryDirectory(prefix="brick-host-") if not self.wsl else None
        self.cwd = ROOT if self.wsl else Path(self.temp.name)
        self.env = {**os.environ, "TERM": "dumb", "NO_COLOR": "1"}
        if self.wsl:
            self.prefix = ["wsl.exe", "-d", "Ubuntu"]
            cmd = self.prefix + ["--exec", "python3", "-B", "-c", WSL_FIXTURE, DATA.hex()]
            self.marker = b"; echo BRICK_TEST_END\n"
        else:
            (self.cwd / "app.log").write_bytes(DATA)
            shutil.copyfile(ROOT / SOURCE, self.cwd / "brick.py")
            self.prefix = ["pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command"]
            cmd = self.prefix + ["-"]
            self.marker = b'; [Console]::WriteLine("BRICK_TEST_END")\n'
        self.proc = subprocess.Popen(
            cmd,
            cwd=self.cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW,
            env=self.env,
        )

    def __enter__(self):
        return self

    def __exit__(self, *args):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=15)
        finally:
            self.proc.stdout.close()
            if self.temp:
                self.temp.cleanup()

    def run(self, line, fresh=False):
        if fresh:
            cmd = (
                self.prefix + ["--cd", self.directory, "--exec", "bash", "--noprofile", "--norc", "-c", line]
                if self.wsl
                else self.prefix + [line]
            )
            start = time.perf_counter()
            result = subprocess.run(
                cmd,
                check=False,
                cwd=self.cwd,
                env=self.env,
                capture_output=True,
                timeout=15,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            wall = (time.perf_counter() - start) * 1000
            return wall, result.stdout.decode().strip(), result.returncode == 0 and not result.stderr
        message = line.encode() + self.marker
        start = time.perf_counter()
        self.proc.stdin.write(message)
        self.proc.stdin.flush()
        output = []
        while True:
            part = self.proc.stdout.readline()
            if not part:
                raise EOFError(self.kind)
            if b"BRICK_TEST_END" in part:
                break
            output.append(part)
        return (time.perf_counter() - start) * 1000, b"".join(output).decode().strip(), True

    def check(self, task, out):
        if task in ("location", "fresh"):
            return out == self.directory
        if task == "source":
            return any("def checksyntax(" in line for line in out.splitlines())
        expected = []
        if task in ("tail", "workflow"):
            expected.extend(["WARN db 210", "FAIL api 502"])
        if task in ("find", "workflow"):
            expected.extend(
                ["2:FAIL api 504", "4:FAIL api 502"] if self.wsl else ["FAIL api 504", "FAIL api 502"]
            )
        if task in ("hash", "workflow"):
            sha = FIXTURES["editedLog"]
            expected.append(sha + "  app.log" if self.wsl else sha.upper())
        return out.splitlines() == expected

    def start(self):
        self.directory = self.run(COMMANDS["location"][self.wsl])[1]
        assert "brick-host-" in self.directory and "\n" not in self.directory
        source_hash = self.run("sha256sum brick.py" if self.wsl else "(Get-FileHash brick.py).Hash")[1]
        assert hashlib.sha256((ROOT / SOURCE).read_bytes()).hexdigest() in source_hash.lower()
        version = self.run('echo "$BASH_VERSION"' if self.wsl else "$PSVersionTable.PSVersion.ToString()")[1]
        print(self.kind, version, flush=True)
        for task, pair in COMMANDS.items():
            _, answer, _ = self.run(pair[self.wsl])
            assert self.check(task, answer), (task, self.kind)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--samples", type=int, default=50)
    parser.add_argument("--fresh", type=int, default=50)
    parser.add_argument("--seed", type=int, default=51)
    args = parser.parse_args()
    if sys.platform != "win32" or not __debug__:
        raise RuntimeError("Requires Windows Python with assertions enabled.")
    assert hashlib.sha256(DATA).hexdigest() == FIXTURES["editedLog"]
    rng = random.Random(args.seed)
    warm = list(COMMANDS) * args.samples
    rng.shuffle(warm)
    failures = 0
    with Host("pwsh") as first, Host("bash") as second, args.output.open("w", encoding="utf8") as log:
        first.start()
        second.start()
        for task in warm + ["fresh"] * args.fresh:
            pair = COMMANDS["location" if task == "fresh" else task]
            for host in (first, second) if rng.randrange(2) else (second, first):
                duration, answer, ok = host.run(pair[host.wsl], task == "fresh")
                ok = ok and host.check(task, answer)
                print(
                    json.dumps(
                        {
                            "task": task,
                            "shell": host.kind,
                            "ok": ok,
                            "wall_ms": round(duration, 3),
                            "rows": len(answer.splitlines()),
                            "bytes": len(answer.encode()),
                        },
                        separators=(",", ":"),
                    ),
                    file=log,
                    flush=True,
                )
                failures += int(not ok)
    print("samples", (len(warm) + args.fresh) * 2, "failures", failures)
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
