"""Register the installed Lintel stdio tools for this Windows user's Codex."""

import argparse
import ctypes
import json
import os
import subprocess
import tempfile
import tomllib
from pathlib import Path


def probe(exe):
    with tempfile.TemporaryDirectory(prefix="Lintel-Codex-") as folder:
        work = Path(folder) / "project"
        work.mkdir()
        (work / "example.txt").write_text("hello")
        (work.parent / "private.txt").write_text("outside")
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("LINTEL_")}
        env["LOCALAPPDATA"] = folder
        proc = subprocess.Popen(
            [exe, "--local", "--mcp", "--auto"], cwd=work, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE
        )
        try:

            def send(method, params, uid):
                request = {"jsonrpc": "2.0", "method": method, "params": params}
                if uid is not None:
                    request["id"] = uid
                proc.stdin.write(json.dumps(request).encode() + b"\n")
                proc.stdin.flush()
                if uid is None:
                    return
                reply = json.loads(proc.stdout.readline())
                if reply.get("id") != uid or "result" not in reply:
                    raise RuntimeError("Invalid MCP response")
                return reply["result"]

            def call(command, uid, *, change=False, denied=False):
                result = send(
                    "tools/call",
                    {"name": "change" if change else "brick", "arguments": {"directive": command}},
                    uid,
                )
                if result.get("isError", False) != denied:
                    raise RuntimeError(f"Unexpected result for {command!r}: {result}")
                text = result["content"][0]["text"]
                return json.loads(text) if change else text

            send(
                "initialize",
                {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "lintel-check", "version": "1"},
                },
                1,
            )
            send("notifications/initialized", {}, None)
            if {t["name"] for t in send("tools/list", {}, 2)["tools"]} != {"brick", "change"}:
                raise RuntimeError("Missing Lintel tools")
            call("read example.txt", 3)
            call("create blocked.txt", 4, denied=True)
            call("tier; create blocked.txt", 5, denied=True)
            call("read ../private.txt", 6, denied=True)
            call("launch windows git", 7, change=True, denied=True)
            call("read windows system", 8)
            call("create tier demo", 9, change=True)
            call("ct demo", 10)
            if not call("tier", 11).endswith("/demo"):
                raise RuntimeError("Session lost current tier")
            answer = call("create test.txt", 12, change=True)
            if not (work / "demo/test.txt").is_file():
                raise RuntimeError("Missing change")
            call("undo change " + answer["change"], 13, change=True)
            call("create ../../blocked.txt", 14, change=True, denied=True)
            call("run example.txt", 15, denied=True)
            if (work / "demo/test.txt").exists() or list(Path(folder).rglob("blocked.txt")):
                raise RuntimeError("Unexpected file effects")
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            proc.stdout.close()
        if proc.returncode:
            raise RuntimeError("MCP server did not close cleanly")
    print("Passed MCP discovery, project scope, Windows inventory, tier navigation, change and undo.")


def configure(exe, remove):
    folder = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    conf = folder / "config.toml"
    old = conf.read_bytes() if conf.exists() else b""
    body = old.decode("utf-8-sig")
    before = tomllib.loads(body)
    current = before.get("mcp_servers", {}).get("lintel")
    header = "# BEGIN Lintel managed MCP\n"
    end = "# END Lintel managed MCP\n"
    settings = {
        "command": str(exe),
        "args": ["--local", "--mcp", "--auto"],
        "default_tools_approval_mode": "writes",
        "tools": {"change": {"approval_mode": "prompt"}},
    }

    def managed(args):
        return (
            header + "[mcp_servers.lintel]\ncommand = " + json.dumps(str(exe), ensure_ascii=False)
            + "\nargs = " + json.dumps(args)
            + '\ndefault_tools_approval_mode = "writes"\ntools.change.approval_mode = "prompt"\n' + end
        )

    block = managed(settings["args"])
    previous = None
    for args in (["--local", "--mcp"], ["--local", "--mcp", "--compact"], settings["args"]):
        if current == dict(settings, args=args) and body.count(managed(args)) == 1:
            previous = managed(args)
    if remove:
        if current is None:
            print("Lintel is already absent from Codex.")
            return
        if previous is None:
            raise RuntimeError(
                "Lintel registration was customized. Preserve the custom settings and remove it manually."
            )
        body = body.replace(previous, "", 1)
    elif previous and previous != block:
        body = body.replace(previous, block, 1)
    else:
        if current == settings:
            print("Lintel already configured.")
            return
        if current is not None or header in body:
            raise RuntimeError("A different Lintel entry already exists. No configuration was changed.")
        body += ("" if not body or body.endswith("\n") else "\n") + block
    updated = tomllib.loads(body)
    if updated.get("mcp_servers", {}).get("lintel") != (None if remove else settings):
        raise RuntimeError("Could not verify the new configuration")
    for table in (before, updated):
        table.setdefault("mcp_servers", {}).pop("lintel", None)
    if before != updated:
        raise RuntimeError("Refusing unrelated settings changes")
    folder.mkdir(parents=True, exist_ok=True)
    if conf.is_symlink():
        raise RuntimeError("Refusing to replace a linked configuration")
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as out:
        tmp = Path(out.name)
        out.write(body.encode("utf-8-sig" if old.startswith(b"\xef\xbb\xbf") else "utf-8"))
    try:
        if conf.exists():
            if conf.read_bytes() != old:
                raise RuntimeError("Codex settings changed, try again")
            if not ctypes.windll.kernel32.ReplaceFileW(str(conf), str(tmp), None, 0, None, None):
                raise ctypes.WinError()
        else:
            tmp.rename(conf)
    finally:
        tmp.unlink(missing_ok=True)
    print("Removed Lintel from Codex." if remove else "Registered Lintel for Codex. Restart the MCP connection.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--remove", action="store_true")
    mode.add_argument("--check", action="store_true")
    parser.add_argument(
        "--exe", type=Path, default=Path(os.environ["LOCALAPPDATA"]) / "Programs/Lintel/bin/lintel.exe"
    )
    args = parser.parse_args()
    exe = args.exe.resolve()
    if not args.remove:
        probe(exe)
    if not args.check:
        configure(exe, args.remove)
