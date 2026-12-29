"""Register Brick, its optional skill and the shell preference for Codex."""

import argparse
import ctypes
import hashlib
import json
import os
import subprocess
import tempfile
import tomllib
from pathlib import Path

SERVER_ARGS = ["--local", "--mcp", "--auto", "--allow-writes"]
HOST_ARGS = ["--local", "--mcp", "--auto", "--host-managed"]
SKILL = Path(__file__).resolve().parent / "skills/lintel/SKILL.md"


def probe(exe, hosted=False, aliases=False):
    with tempfile.TemporaryDirectory(prefix="Lintel-Codex-") as folder:
        work = Path(folder) / "project"
        work.mkdir()
        (work / "example.txt").write_text("hello")
        (work.parent / "private.txt").write_text("outside")
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("LINTEL_")}
        env["LOCALAPPDATA"] = folder
        proc = subprocess.Popen(
            [exe, *(HOST_ARGS if hosted else SERVER_ARGS), *(["--aliases"] if aliases else [])], cwd=work, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE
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

            def call(command, uid, *, denied=False, reply=None):
                result = send(
                    "tools/call",
                    {"name": "brick", "arguments": {"directive": command, **({"reply": reply} if reply else {})}},
                    uid,
                )
                if result.get("isError", False) != denied:
                    raise RuntimeError(f"Unexpected result for {command!r}: {result}")
                return result["content"][0]["text"]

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
            tools = send("tools/list", {}, 2)["tools"]
            if len(tools) != 1 or tools[0]["name"] != "brick" or tools[0]["annotations"]["readOnlyHint"]:
                raise RuntimeError("Expected one write-capable Brick tool. Update Lintel first.")
            if aliases:
                names = json.loads(call("check directive 'open tier'", 16, reply="full"))["items"]
                if names[0]["name"] != "ot":
                    raise RuntimeError("The installed server did not select the shortest Brick alias.")
            call("read example.txt", 3)
            if hosted:
                info = json.loads(call("show MCP capabilities", 4, reply="full"))["items"][0]
                if not info["tests"] or not info["writes"] or info["execution"] != "native":
                    raise RuntimeError("Expected host-managed permissions.")
                if "outside" not in call("read ../private.txt", 6):
                    raise RuntimeError("Unable to read the disposable sibling fixture.")
            else:
                call("create blocked.txt also create second.txt", 4, denied=True)
                call("tier; create blocked.txt", 5, denied=True)
                call("read ../private.txt", 6, denied=True)
                call("launch windows python", 7, denied=True)
            call("read windows system", 8)
            call("create tier demo", 9)
            call("ct demo", 10)
            if not call("tier", 11).endswith("/demo"):
                raise RuntimeError("Session lost current tier")
            answer = json.loads(call("create test.txt", 12, reply="compact"))
            if not (work / "demo/test.txt").is_file():
                raise RuntimeError("Missing change")
            call("undo change " + answer["change"], 13)
            if not hosted:
                call("create ../../blocked.txt", 14, denied=True)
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
    print("Passed MCP discovery, file access, Windows inventory, tier navigation, change and undo.")


def contents(path):
    if path.is_symlink() or path.is_junction():
        raise RuntimeError(f"Refusing to modify a linked path: {path}")
    return path.read_bytes() if path.exists() else None


def replace(path, old, new):
    path.parent.mkdir(parents=True, exist_ok=True)
    if contents(path) != old:
        raise RuntimeError(f"{path} changed, try again")
    if new is None:
        path.unlink()
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        out.write(new)
    try:
        if old is None:
            tmp.rename(path)
        elif not ctypes.windll.kernel32.ReplaceFileW(str(path), str(tmp), None, 0, None, None):
            raise ctypes.WinError()
    finally:
        tmp.unlink(missing_ok=True)


def registration(exe, old, remove, allow_tests=None, execution=None, background_seconds=None, host_managed=False,
                 max_jobs=None, aliases=None):
    body = (old or b"").decode("utf-8-sig")
    before = tomllib.loads(body)
    current = before.get("mcp_servers", {}).get("lintel")
    if current is not None and not isinstance(current, dict):
        raise RuntimeError("Invalid Lintel registration. Review config.toml manually.")
    header = "# BEGIN Lintel managed MCP\n"
    end = "# END Lintel managed MCP\n"

    def managed(args, tool):
        return (
            header + "[mcp_servers.lintel]\ncommand = " + json.dumps(str(exe), ensure_ascii=False)
            + "\nargs = " + json.dumps(args)
            + (f'\ndefault_tools_approval_mode = "writes"\ntools.{tool}.approval_mode = "prompt"\n'
               if tool else "\n")
            # Some Codex versions append their explicit default to our block.
            + ("enabled = true\n" if current and current.get("enabled") is True else "")
            + end
        )

    def options(tests, mode):
        return [*SERVER_ARGS, *(["--allow-tests"] if tests else []),
                *([f"--exec={mode}"] if mode != "off" else [])]

    prior = current.get("args", []) if current else []
    if not isinstance(prior, list) or any(not isinstance(arg, str) for arg in prior):
        raise RuntimeError("Invalid Lintel arguments. Review config.toml manually.")
    # New connections delegate approval to the host. Preserve a previous
    # restricted registration unless the user explicitly selects host management.
    hosted = host_managed or ((current is None or "--host-managed" in prior)
                              and execution is None and allow_tests is None)
    if allow_tests is None:
        allow_tests = "--allow-tests" in prior
    if execution is None:
        execution = next((mode for mode in ("native", "granted") if f"--exec={mode}" in prior), "off")
    flag = "--background-seconds="
    prior_limit = next((x for x in prior if isinstance(x, str) and x.startswith(flag)), "")
    if prior_limit:
        seconds = prior_limit.removeprefix(flag)
        if (not seconds.isascii() or not seconds.isdecimal() or len(seconds) > 5
                or not 600 <= int(seconds) <= 86400):
            raise ValueError("Invalid managed Lintel background limit")
    jobs_flag = "--max-jobs="
    prior_jobs = next((x for x in prior if isinstance(x, str) and x.startswith(jobs_flag)), "")
    if prior_jobs:
        count = prior_jobs.removeprefix(jobs_flag)
        if not count.isascii() or not count.isdecimal() or len(count) > 2 or not 1 <= int(count) <= 64:
            raise ValueError("Invalid managed Lintel job limit")
    default = 86400 if hosted else 600
    limit = prior_limit if background_seconds is None else (
        f"--background-seconds={background_seconds}" if background_seconds != default else "")
    args = HOST_ARGS if hosted else options(allow_tests, execution)
    jobs = prior_jobs if max_jobs is None else (
        f"--max-jobs={max_jobs}" if max_jobs != (32 if hosted else 4) else "")
    prior_aliases = "--aliases" in prior
    alias_flag = "--aliases" if (prior_aliases if aliases is None else aliases) else ""
    block = managed(args + [opt for opt in (limit, jobs, alias_flag) if opt], None if hosted else "brick")
    settings = tomllib.loads(block)["mcp_servers"]["lintel"]
    legacy = [managed(["--local", "--mcp", *options], "change") for options in ([], ["--compact"], ["--auto"])]
    previous = None
    prior_limits = [opt for opt in (prior_limit, prior_jobs, "--aliases" if prior_aliases else "") if opt]
    known = [managed(options(tests, mode) + prior_limits, "brick")
             for tests in (False, True) for mode in ("off", "granted", "native")]
    known.append(managed(HOST_ARGS + prior_limits, None))
    for candidate in [*known, *legacy]:
        if current == tomllib.loads(candidate)["mcp_servers"]["lintel"]:
            for form in (candidate, candidate.replace("\n", "\r\n")):
                if body.count(form) == 1:
                    previous = form
    if current is not None and not previous:
        if remove:
            print("Preserved the custom Lintel registration.")
            return old
        if current == settings:
            return old
        raise RuntimeError("Custom Lintel registration preserved. Review config.toml manually.")
    if previous:
        if not remove and current == settings:
            return old
        body = body.replace(previous, "" if remove else block, 1)
    elif remove:
        return old
    elif header.strip() in body or end.strip() in body:
        raise RuntimeError("Incomplete Lintel registration. Review config.toml manually.")
    else:
        body += ("" if not body or body.endswith("\n") else "\n") + block
    updated = tomllib.loads(body)
    if updated.get("mcp_servers", {}).get("lintel") != (None if remove else settings):
        raise RuntimeError("Could not verify the new configuration")
    for table in (before, updated):
        table.setdefault("mcp_servers", {}).pop("lintel", None)
    if before != updated:
        raise RuntimeError("Refusing unrelated settings changes")
    return body.encode("utf-8-sig" if (old or b"").startswith(b"\xef\xbb\xbf") else "utf-8")


def stamp(data):
    return hashlib.sha256(data).hexdigest().encode() + b"\n"


def skill_changes(codex, removing, check):
    folder = codex / "skills/lintel"
    skill = folder / "SKILL.md"
    marker = folder / ".lintel.sha256"
    for directory in (folder.parent, folder):
        if directory.is_symlink() or directory.is_junction():
            raise RuntimeError(f"Linked skill directory preserved: {directory}")
    installed = contents(skill)
    receipt = contents(marker)
    owned = installed is not None and receipt == stamp(installed)
    if removing:
        if owned:
            return [(skill, installed, None), (marker, receipt, None)]
        if installed is not None:
            print("Preserved the customised or unmanaged Lintel skill.")
        return []

    other = Path.home() / ".agents/skills/lintel/SKILL.md"
    if other.exists() and other.resolve() != skill.resolve():
        raise RuntimeError(f"Another Lintel skill exists at {other}. Use --mcp-only to keep it.")
    if not owned and (installed is not None or receipt is not None or (folder.exists() and any(folder.iterdir()))):
        raise RuntimeError(f"Unmanaged or edited skill preserved at {folder}. Use --mcp-only to keep it.")
    source = SKILL.read_bytes().replace(b"\r\n", b"\n")
    if check and installed is None:
        print("Optional Lintel skill absent.")
    elif source != installed:
        return [(skill, installed, source), (marker, receipt, stamp(source))]
    elif check:
        print("Lintel skill matches the package.")
    return []


SHELL_RULE = (
    "Always use the Lintel skill and Brick MCP tool for shell operations. "
    "Use Git directly for version control. Only fall back to PowerShell when Lintel cannot "
    "perform the requested operation, and report the limitation."
)
SHELL_BEGIN = "<!-- BEGIN Lintel shell preference -->"
SHELL_END = "<!-- END Lintel shell preference -->"


def shell_changes(codex, prefer):
    """Append one owned section. Never rewrite or adopt user instructions."""
    if prefer is None:
        return []
    path = codex / "AGENTS.md"
    old = contents(path)
    data = old or b""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        if prefer:
            raise RuntimeError(f"Existing instructions preserved. Save {path} as UTF-8 to add the preference.")
        return []
    if "\0" in text:
        if prefer:
            raise RuntimeError(f"Unexpected encoding in {path}. Existing instructions preserved.")
        return []
    newline = "\r\n" if "\r\n" in text else "\n"
    section = newline.join((SHELL_BEGIN, "# Shell operations", "", SHELL_RULE, SHELL_END, "")).encode()
    if SHELL_BEGIN in text or SHELL_END in text:
        # A leading line break belongs to us only when we appended to an existing file.
        offset = data.find(section)
        if (text.count(SHELL_BEGIN) != 1 or text.count(SHELL_END) != 1 or offset < 0
                or (offset and not data[:offset].endswith(newline.encode()))):
            if prefer:
                raise RuntimeError(f"Edited or incomplete Lintel section preserved. Review {path}.")
            print(f"Preserved an edited Lintel section in {path}.")
            return []
        if prefer:
            return []
        start = offset - len(newline) if offset else 0
        suffix = data[offset + len(section):]
        if suffix and start and not data[:start].endswith(b"\n"):
            start = offset  # Keep later instructions on a separate line.
        remaining = data[:start] + suffix
        return [(path, old, remaining if remaining or offset else None)]
    if not prefer or SHELL_RULE in text:
        return []
    return [(path, old, data + (newline.encode() if old is not None else b"") + section)]


def apply_changes(changes):
    """Apply managed changes together, with optimistic concurrency checks."""
    applied = []
    try:
        for path, old, new in changes:
            replace(path, old, new)
            applied.append((path, old, new))
        if any(contents(path) != new for path, _, new in applied):
            raise RuntimeError("Codex settings changed during verification.")
    except BaseException:
        for path, old, new in reversed(applied):
            if contents(path) == new:
                replace(path, new, old)
        raise


def configure(exe, args):
    codex = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    conf = codex / "config.toml"
    changes = []
    if not args.remove_skill:
        old = contents(conf)
        new = registration(exe, old, args.remove, args.allow_tests, args.execution,
                           args.background_seconds, args.host_managed, args.max_jobs, args.aliases)
        if not args.remove:
            active = tomllib.loads(new.decode("utf-8-sig"))["mcp_servers"]["lintel"]["args"]
            probe(exe, "--host-managed" in active, "--aliases" in active)
            print("Codex directives -", "shortest aliases" if "--aliases" in active else "full directives")
            mode = ("native" if "--host-managed" in active else
                    next((flag.split("=")[1] for flag in active if flag.startswith("--exec=")), "off"))
            if "--host-managed" in active:
                print("Codex controls tool approval. Windows account access includes files outside the project.")
            print("MCP executable access -", mode)
            if mode != "off":
                print("Selected programs run with Windows user rights, including access outside the project.")
        if old != new:
            changes.append((conf, old, new))
    removing = args.remove or args.remove_skill
    skills = [] if args.mcp_only else skill_changes(codex, removing, args.check)
    changes.extend(skills)
    changes.extend(shell_changes(codex, False if removing else args.prefer_lintel))
    if args.check:
        if changes:
            raise RuntimeError("Codex integration missing or outdated. Run lintel --codex.")
        print("Brick registration is current.")
        return
    apply_changes(changes)
    if removing and skills:
        try:
            (codex / "skills/lintel").rmdir()
        except OSError:
            pass  # Keep unrelated files.
    if not changes:
        print("No changes needed.")
    elif removing:
        print("Removed managed Lintel files." + (" Restart the MCP connection." if args.remove else ""))
    else:
        print("Registered Brick" + ("" if args.mcp_only else " and the Lintel skill") + ". Restart the MCP connection.")


def main(argv=None, default_exe=None):
    parser = argparse.ArgumentParser(prog="lintel --codex" if default_exe else None, description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--remove", action="store_true", help="remove managed registration and skill")
    mode.add_argument("--remove-skill", action="store_true", help="remove only the managed skill")
    mode.add_argument("--check", action="store_true", help="verify integration without changing settings")
    mode.add_argument("--mcp-only", action="store_true", help="register Brick without touching skills")
    mode.add_argument("--host-managed", action="store_true",
                      help="let Codex control tool approval and use Windows account access")
    mode.add_argument("--allow-tests", action="store_true", default=None,
                      help="opt in to approved project unittest runs via Brick")
    mode.add_argument("--deny-tests", action="store_false", dest="allow_tests", default=None,
                      help="disable project test execution via Brick")
    parser.add_argument("--aliases", action=argparse.BooleanOptionalAction, default=None,
                        help="prefer the shortest Brick aliases in Codex, or restore full directives")
    parser.add_argument("--prefer-lintel", action=argparse.BooleanOptionalAction, default=None,
                        help="add or remove the Lintel shell preference in the global AGENTS.md")
    parser.add_argument("--background-seconds", type=int, help="MCP background launch maximum (600 to 86400)")
    parser.add_argument("--max-jobs", type=int, help="Maximum concurrent MCP jobs (1 to 64)")
    parser.add_argument("--exec", dest="execution", choices=("off", "granted", "native"),
                        help="enable user-level executable access, or disable it with off")
    parser.add_argument(
        "--exe", type=Path, default=default_exe or Path(os.environ["LOCALAPPDATA"]) / "Programs/Lintel" / "bin/lintel.exe"
    )
    args = parser.parse_args(argv)
    if args.prefer_lintel is not None and (args.mcp_only or args.remove or args.remove_skill):
        parser.error("Manage the shell preference with the Brick tool and Lintel skill together.")
    if args.host_managed and args.execution:
        parser.error("Use --host-managed without an execution override.")
    if args.background_seconds is not None and not 600 <= args.background_seconds <= 86400:
        parser.error("Choose a background limit from 600 to 86400 seconds.")
    if args.max_jobs is not None and not 1 <= args.max_jobs <= 64:
        parser.error("Choose a job limit from 1 to 64.")
    if (args.execution or args.background_seconds or args.max_jobs or args.aliases is not None) and (args.remove or args.remove_skill):
        parser.error("Cannot configure execution while removing the registration or skill.")
    exe = args.exe.resolve()
    try:
        configure(exe, args)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"lintel: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
