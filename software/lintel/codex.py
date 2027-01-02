"""Register Brick, its optional skill and the shell preference for Codex."""

import argparse
import base64
import ctypes
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

SERVER_ARGS = ["--local", "--mcp", "--auto", "--allow-writes"]
HOST_ARGS = ["--local", "--mcp", "--auto", "--host-managed"]
SKILL = Path(__file__).resolve().parent / "skills/lintel/SKILL.md"


def probe(exe, hosted=False, aliases=False, inline_panel=False, *, plugin=False):
    with tempfile.TemporaryDirectory(prefix="Lintel-Codex-") as folder:
        work = Path(folder) / "project"
        work.mkdir()
        (work / "example.txt").write_text("hello")
        (work.parent / "private.txt").write_text("outside")
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("LINTEL_")}
        env["LOCALAPPDATA"] = folder
        proc = subprocess.Popen(
            [exe, *(HOST_ARGS if hosted else SERVER_ARGS), *(["--aliases"] if aliases else []),
             *(["--inline-panel"] if inline_panel else []), *(["--plugin-settings"] if plugin else [])],
            cwd=work, env=env,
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
            expected = ["brick", "settings", "save_settings"] if plugin else ["brick"]
            if [t["name"] for t in tools] != expected or tools[0]["annotations"]["readOnlyHint"]:
                raise RuntimeError("Unexpected Lintel tools. Update Lintel first.")
            if plugin:
                if tools[2]["_meta"]["ui"]["visibility"] != ["app"]:
                    raise RuntimeError("Settings writes must be panel-only.")
                view = send("tools/call", {"name": "settings", "arguments": {}}, 20)
                send("resources/read", {"uri": view["_meta"]["ui"]["resourceUri"]}, 21)
            if tools[0].get("_meta", {}).get("ui", {}).get("resourceUri"):
                raise RuntimeError("Expected normal tool discovery. Update Lintel first.")
            if inline_panel:
                result = send("tools/call", {"name": "brick", "arguments": {"directive": "tier"}}, 17)
                meta = result.get("_meta", {})
                uri = meta.get("ui", {}).get("resourceUri")
                history = meta.get("lintel/history")
                if not uri or not history:
                    raise RuntimeError("Missing Brick history panel. Update Lintel first.")
                send("resources/read", {"uri": uri}, 18)
                page = send("resources/read", {"uri": history + "/0"}, 19)
                if json.loads(page["contents"][0]["text"])["total"] != 1:
                    raise RuntimeError("Unexpected Brick history.")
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
                call("run python", 7, denied=True)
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
                 max_jobs=None, aliases=None, plugin_args=None, inline_panel=None, *, plugin=False):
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

    prior = current.get("args", []) if current else (plugin_args or [])
    if not isinstance(prior, list) or any(not isinstance(arg, str) for arg in prior):
        raise RuntimeError("Invalid Lintel arguments. Review config.toml manually.")
    # New connections delegate approval to the host. Preserve a previous
    # restricted registration unless the user explicitly selects host management.
    fresh = current is None and plugin_args is None
    hosted = host_managed or ((fresh or "--host-managed" in prior)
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
    prior_panel = "--inline-panel" in prior
    if inline_panel is None:
        inline_panel = plugin if fresh else prior_panel
    panel_flag = "--inline-panel" if inline_panel else ""
    block = managed(args + [opt for opt in (limit, jobs, alias_flag, panel_flag) if opt], None if hosted else "brick")
    settings = tomllib.loads(block)["mcp_servers"]["lintel"]
    legacy = [managed(["--local", "--mcp", *options], "change") for options in ([], ["--compact"], ["--auto"])]
    previous = None
    prior_limits = [opt for opt in (prior_limit, prior_jobs, "--aliases" if prior_aliases else "") if opt]
    if prior_panel:
        prior_limits.append("--inline-panel")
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


PREVIOUS_SHELL_RULE = (
    "Always use the Lintel plugin for shell operations. "
    "Use Git directly for version control. Only fall back to PowerShell when Lintel cannot "
    "perform the requested operation, and report the limitation."
)
LEGACY_SHELL_RULE = (
    "Use Codex's built-in tools for editing, searching, reading files and other tasks they support. "
    "When a shell is needed, use the Lintel plugin. Prefer direct Brick directives or launch the "
    "actual program. Avoid script wrappers for routine commands. Use Git directly for version control. "
    "Only fall back to PowerShell when Lintel cannot perform the requested shell operation, "
    "and report the limitation."
)
SHELL_RULE = (
    "Use Codex's built-in tools for editing, searching, reading files and other tasks they support. "
    "Always run Git commands through Codex's native shell tool (exec_command), including read-only "
    "commands such as git status, git grep, git log and git diff. Never run Git through Lintel or Brick. "
    "This exception overrides the Lintel preference and PowerShell fallback rule. "
    "For other shell work, use the Lintel plugin. Prefer direct Brick directives or launch the actual "
    "program. Avoid script wrappers for routine commands. Only fall back to PowerShell when Lintel "
    "cannot perform the requested shell operation, and report the limitation."
)
STANDALONE_SHELL_RULE = SHELL_RULE.replace("Lintel plugin", "Lintel skill and Brick MCP tool")
SHELL_BEGIN = "<!-- BEGIN Lintel shell preference -->"
SHELL_END = "<!-- END Lintel shell preference -->"


def shell_changes(codex, prefer, *, plugin=True):
    """Manage only an intact installer section, preserving surrounding user instructions."""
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
    def block(rule):
        return newline.join((SHELL_BEGIN, "# Shell operations", "", rule, SHELL_END, "")).encode()

    rule = SHELL_RULE if plugin else STANDALONE_SHELL_RULE
    section = block(rule)
    if SHELL_BEGIN in text or SHELL_END in text:
        # Only upgrade exact installer wording. Leave user revisions intact.
        known = (variant for template in (SHELL_RULE, LEGACY_SHELL_RULE, PREVIOUS_SHELL_RULE)
                 for variant in (template, template.replace("Lintel plugin", "Lintel skill and Brick MCP tool")))
        current = next((candidate for candidate in map(block, known) if candidate in data), None)
        offset = data.find(current) if current is not None else -1
        if (text.count(SHELL_BEGIN) != 1 or text.count(SHELL_END) != 1 or offset < 0
                or (offset and not data[:offset].endswith(newline.encode()))):
            if prefer:
                raise RuntimeError(f"Edited or incomplete Lintel section preserved. Review {path}.")
            print(f"Preserved an edited Lintel section in {path}.")
            return []
        suffix = data[offset + len(current):]
        if prefer:
            if current == section:
                return []
            return [(path, old, data[:offset] + section + suffix)]
        # A leading line break belongs to us only when we appended to an existing file.
        start = offset - len(newline) if offset else 0
        if suffix and start and not data[:start].endswith(b"\n"):
            start = offset  # Keep later instructions on a separate line.
        remaining = data[:start] + suffix
        return [(path, old, remaining if remaining or offset else None)]
    if not prefer or rule in text:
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


MARKET = "The_One_OS"
LEGACY_MARKETS = ("the_one_os", "the-one-os")
PLUGIN = f"lintel@{MARKET}"
BUNDLE = Path(__file__).resolve().parent / "plugin"
SOURCE = "plugins/lintel/"
MARKET_FILE = ".agents/plugins/marketplace.json"
MCP_FILE = SOURCE + ".mcp.json"
RECEIPT = ".lintel.sha256"


def panel_hook():
    # Codex uses Rust regexes without lookahead. Exclude the Lintel MCP
    # namespace at match time so consecutive calls never launch a hook.
    others = "|".join("lintel"[:i] + "[^" + char + "]" for i, char in enumerate("lintel"))
    matcher = (r"^(?:Bash|exec_command|apply_patch|Agent|spawn_agent|send_input|wait_agent|close_agent|"
               r"update_plan|view_image|request_user_input(?:_async)?|send_message_to_user_async|"
               r"web_search|mcp__(?:" + others + r"|lintel[^_]).*)$")
    # Use the interpreter that owns this installation, never a PATH lookup
    # in the project. Codex sets PLUGIN_ROOT to its reviewed plugin copy.
    python = sys.executable
    if not all(c.isalnum() or c in r":\._-" for c in python):
        python = "& '" + python.replace("'", "''") + "'"
    command = (python + ' -I -B -S -c "import os,runpy;'
               "runpy.run_path(os.path.join(os.environ['PLUGIN_ROOT'],'hooks','panels.py'),run_name='__main__')"
               '"')
    handler = {"type": "command", "command": command, "timeout": 3}
    config = {"description": "Start a fresh Lintel panel after another tool runs.",
              "hooks": {"PreToolUse": [{"matcher": matcher, "hooks": [handler]}]}}
    return (json.dumps(config, indent=2) + "\n").encode()


def themed_logo(light, dark):
    """Some Codex chat rows only load the primary icon. Let the image follow its host."""
    # SVG images cannot load sibling files. Embed the original PNGs unchanged.
    return (
        b'<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256" viewBox="0 0 256 256">'
        b'<style>.dark{display:none}@media (prefers-color-scheme:dark){'
        b'.light{display:none}.dark{display:inline}}</style>'
        b'<image class="light" width="256" height="256" href="data:image/png;base64,'
        + base64.b64encode(light) + b'"/>'
        b'<image class="dark" width="256" height="256" href="data:image/png;base64,'
        + base64.b64encode(dark) + b'"/></svg>'
    )


def plugin_files(server):
    """Build the local package from the same skill and settings as standalone mode."""
    files = {MARKET_FILE: (BUNDLE / "marketplace.json").read_bytes(),
             MCP_FILE: (json.dumps({"mcpServers": {"lintel": server}}, indent=2) + "\n").encode(),
             SOURCE + "skills/lintel/SKILL.md": SKILL.read_bytes().replace(b"\r\n", b"\n")}
    manifest = json.loads((BUNDLE / ".codex-plugin/plugin.json").read_bytes())
    icons = manifest["interface"]
    light = (BUNDLE / icons["logo"]).read_bytes()
    dark = (BUNDLE / icons["logoDark"]).read_bytes()
    icons["logo"] = "./assets/t1os.svg"
    files[SOURCE + ".codex-plugin/plugin.json"] = (json.dumps(manifest, indent=2) + "\n").encode()
    files[SOURCE + "assets/t1os.svg"] = themed_logo(light, dark)
    files[SOURCE + icons["logoDark"].removeprefix("./")] = dark
    if "--inline-panel" in server["args"]:
        script = BUNDLE.parent / "panels.py"
        if not script.is_file():  # Registration directly from the source checkout.
            script = BUNDLE.parent / "windows/lintel_windows/panels.py"
        files[SOURCE + "hooks/panels.py"] = script.read_bytes().replace(b"\r\n", b"\n")
        files[SOURCE + "hooks/hooks.json"] = panel_hook()
    return files


def plugin_stamp(files):
    return stamp(b"".join(name.encode() + b"\0" + stamp(data) for name, data in sorted(files.items())))


def plugin_snapshot(root):
    """Don't let Codex copy unknown files or follow links from a managed source."""
    if root.is_symlink() or root.is_junction():
        raise RuntimeError(f"Linked plugin directory preserved at {root}.")
    files = {}
    if root.exists():
        for path in root.rglob("*"):
            if path.is_symlink() or path.is_junction():
                raise RuntimeError(f"Linked plugin path preserved at {path}.")
            if path.is_file():
                files[path.relative_to(root).as_posix()] = contents(path)
    if files:
        receipt = files.pop(RECEIPT, None)
        if receipt != plugin_stamp(files) or MCP_FILE not in files:
            raise RuntimeError(f"Unmanaged or edited plugin preserved at {root}.")
        files[RECEIPT] = receipt
    return files


def codex_cli():
    """Use a native executable, including desktop and npm installs without PATH shims."""
    override = os.environ.get("LINTEL_CODEX")
    if override:
        path = Path(override)
        if not path.is_absolute() or path.name.lower() != "codex.exe" or not path.is_file():
            raise RuntimeError("Set LINTEL_CODEX to the full path to codex.exe.")
        return path
    bundled = Path(os.environ["LOCALAPPDATA"]) / "OpenAI/Codex/bin"
    if bundled.is_dir():
        installed = list(bundled.glob("*/codex.exe"))
        if installed:
            return max(installed, key=lambda p: p.stat().st_mtime_ns)
    for folder in os.get_exec_path():
        if not Path(folder).is_absolute():
            continue
        path = Path(folder) / "codex.exe"
        if path.is_file():
            return path
        npm = Path(folder) / "node_modules/@openai/codex/node_modules/@openai/codex-win32-x64/vendor"
        binary = npm / "x86_64-pc-windows-msvc/bin/codex.exe"
        if binary.is_file():
            return binary
    raise RuntimeError("Install Codex with local plugin support or choose Lintel only in setup.")


def cli_call(cli, codex, *args):
    result = subprocess.run([cli, *args], cwd=cli.parent, env=dict(os.environ, CODEX_HOME=str(codex)),
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        detail = (result.stderr or result.stdout).decode("utf-8", "replace").strip()
        raise RuntimeError(f"Codex {' '.join(args[:2])} failed - {detail[-600:]}")
    if "--json" in args:
        return json.loads(result.stdout)


def registered_market(data):
    config = tomllib.loads((data or b"").decode("utf-8-sig"))
    plugins = config.get("plugins", {})
    names = [name for name in (MARKET, *LEGACY_MARKETS)
             if name in config.get("marketplaces", {}) or f"lintel@{name}" in plugins]
    if len(names) > 1:
        raise RuntimeError("Multiple Lintel marketplace identifiers are registered. Preserved all registrations.")
    return names[0] if names else MARKET


def plugin_settings(data, name=None):
    name = name or registered_market(data)
    config = tomllib.loads((data or b"").decode("utf-8-sig"))
    return config.get("marketplaces", {}).get(name), config.get("plugins", {}).get(f"lintel@{name}")


def unrelated(data):
    config = tomllib.loads((data or b"").decode("utf-8-sig"))
    market = registered_market(data)
    for key, name in (("plugins", f"lintel@{market}"), ("marketplaces", market)):
        if key in config:
            config[key].pop(name, None)
            if not config[key]:
                del config[key]
    return config


def plugin_cli(cli, codex, root, install, files, name=MARKET):
    plugin_id = f"lintel@{name}"
    if install:
        cli_call(cli, codex, "plugin", "marketplace", "add", str(root))
        result = cli_call(cli, codex, "plugin", "add", plugin_id, "--json")
        cached = Path(result["installedPath"])
        if result["pluginId"] != plugin_id or not cached.resolve().is_relative_to((codex / "plugins").resolve()):
            raise RuntimeError("Unexpected Codex plugin identity or installation path.")
        for name, data in files.items():
            if name.startswith(SOURCE) and contents(cached / name[len(SOURCE):]) != data:
                raise RuntimeError("Codex did not refresh " + name)
    else:
        market, entry = plugin_settings(contents(codex / "config.toml"), name)
        if entry is not None:
            cli_call(cli, codex, "plugin", "remove", plugin_id, "--json")
        if market is not None:
            cli_call(cli, codex, "plugin", "marketplace", "remove", name)


def verify_plugin(cli, codex, server):
    listing = cli_call(cli, codex, "plugin", "list", "--marketplace", MARKET, "--json")
    if not any(p["pluginId"] == PLUGIN and p["enabled"] for p in listing["installed"]):
        raise RuntimeError("The local Lintel plugin is missing or disabled.")
    info = cli_call(cli, codex, "mcp", "get", "lintel", "--json")
    transport = info["transport"]
    if (not info["enabled"] or transport["type"] != "stdio" or transport["args"] != server["args"]
            or Path(transport["command"]) != Path(server["command"])):
        raise RuntimeError("Codex did not load the requested Brick connection.")


def plugin_plan(codex, exe, target, settings, prefer, *, checking=False, test_exe=None):
    """Prepare a migration without changing the user's settings until confirmation."""
    root = codex / "lintel-marketplace"
    conf = codex / "config.toml"
    old = contents(conf)
    previous = plugin_snapshot(root)
    prior_market = registered_market(old)
    market, entry = plugin_settings(old, prior_market)
    migrating = prior_market in LEGACY_MARKETS and target == "plugin"
    if market is not None:
        if (not previous or market.get("source_type") != "local"
                or Path(market.get("source", "").removeprefix("\\\\?\\")) != root.resolve()):
            raise RuntimeError("A different The One OS marketplace is already configured.")
    if entry is not None and (not previous or not market):
        raise RuntimeError("Preserved a separate Lintel plugin registration.")
    if entry is not None and entry.get("enabled") is False and target == "plugin":
        raise RuntimeError("Lintel is disabled in Codex. Enable it in Plugins before updating it.")
    retiring = migrating or target != "plugin"
    if retiring and market:
        plugins = tomllib.loads(old.decode("utf-8-sig")).get("plugins", {})
        if any(key.endswith(f"@{prior_market}") and key != f"lintel@{prior_market}" for key in plugins):
            raise RuntimeError("Other plugins use this marketplace. Preserved its registration.")
    if market and retiring and set(market) - {"source", "source_type"}:
        raise RuntimeError("Custom marketplace settings preserved. Review them before removing the plugin.")
    if previous and retiring and entry and set(entry) - {"enabled"}:
        raise RuntimeError("Custom plugin settings preserved. Review them before removing the plugin.")
    prior = json.loads(previous[MCP_FILE])["mcpServers"]["lintel"]["args"] if previous else None
    install = target == "plugin"
    removing = target == "remove"
    clean = registration(exe, old, True)
    if "lintel" in tomllib.loads((clean or b"").decode("utf-8-sig")).get("mcp_servers", {}):
        raise RuntimeError("Custom Lintel registration preserved. Review it before switching to a plugin.")
    new = clean
    files = {}
    if not removing:
        direct = registration(exe, old, False, plugin_args=prior, plugin=install, **settings)
        server = tomllib.loads(direct.decode("utf-8-sig"))["mcp_servers"]["lintel"]
        active = server["args"]
        if install:
            active.append("--plugin-settings")
        probe(test_exe or exe, "--host-managed" in active, "--aliases" in active, "--inline-panel" in active,
              plugin=install)
        if install:
            files = plugin_files(server)
            files[RECEIPT] = plugin_stamp(files)
        else:
            new = direct

    changes = [(conf, old, new)] if old != new else []
    if install:
        # Check ownership before retiring the old standalone copy. A plugin already
        # carries its own skill, so a second copy would appear twice in Codex.
        skill_changes(codex, False, False)
        changes.extend(skill_changes(codex, True, False))
    elif target == "both":
        changes.extend(skill_changes(codex, False, False))
    changes.extend(shell_changes(codex, False if removing else prefer, plugin=install))
    changes.extend((root / name, previous.get(name), files.get(name))
                   for name in sorted(previous.keys() | files.keys()) if previous.get(name) != files.get(name))
    cli = codex_cli()
    if checking:
        if migrating or changes or not entry:
            raise RuntimeError("Lintel plugin is missing or outdated. Run lintel --codex --plugin.")
        verify_plugin(cli, codex, server)
        return
    if install:
        # Exercise the actual desktop CLI and plugin cache before a live migration.
        with tempfile.TemporaryDirectory(prefix="Lintel-plugin-") as temp:
            trial = Path(temp)
            source = trial / "lintel-marketplace"
            apply_changes([(source / name, None, data) for name, data in files.items()])
            plugin_cli(cli, trial, source, True, files)
            verify_plugin(cli, trial, server)

    def apply():
        if contents(conf) != old or plugin_snapshot(root) != previous:
            raise RuntimeError("Codex settings changed during setup. Please run setup again.")
        apply_changes(changes)
        try:
            if migrating:
                plugin_cli(cli, codex, root, False, {}, prior_market)
            plugin_cli(cli, codex, root, install, files, MARKET if install else prior_market)
            if unrelated(contents(conf)) != unrelated(new):
                raise RuntimeError("Other Codex settings changed during registration.")
            if install:
                verify_plugin(cli, codex, server)
        except BaseException:
            # Reverse only files we still own. Leave concurrent user edits intact.
            apply_changes([(path, after, before) for path, before, after in reversed(changes)
                           if path != conf and contents(path) == after])
            try:
                if entry or not previous:
                    if migrating:
                        plugin_cli(cli, codex, root, False, {}, MARKET)
                    plugin_cli(cli, codex, root, bool(entry), previous, prior_market)
            finally:
                current = contents(conf)
                if current != old and unrelated(current) == unrelated(new):
                    replace(conf, current, old)
            raise
        for directory in sorted({p.parent for p, _, data in changes if data is None}, reverse=True):
            if directory.is_relative_to(root) or directory == codex / "skills/lintel":
                try:
                    directory.rmdir()
                except OSError:
                    pass
    return apply


class PanelSettings:
    """Read and update only this installed plugin's managed preferences."""

    def __init__(self):
        self.home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").resolve()
        self.exe = Path(__file__).resolve().parents[2] / "bin/lintel.exe"
        self.key = os.urandom(32)

    def read(self):
        config = contents(self.home / "config.toml")
        market, entry = plugin_settings(config, MARKET)
        root = self.home / "lintel-marketplace"
        if (not market or not entry or entry.get("enabled") is False or market.get("source_type") != "local"
                or Path(market.get("source", "").removeprefix("\\\\?\\")) != root.resolve()):
            raise RuntimeError("Missing managed plugin")
        files = plugin_snapshot(root)
        server = json.loads(files[MCP_FILE])["mcpServers"]["lintel"]
        flags = server["args"]
        if Path(server["command"]) != self.exe or "--plugin-settings" not in flags:
            raise RuntimeError("Different plugin installation")
        hosted = "--host-managed" in flags
        agents = contents(self.home / "AGENTS.md") or b""
        try:
            prefer = bool(shell_changes(self.home, False))
            locked = not prefer and not shell_changes(self.home, True)
        except (RuntimeError, ValueError):
            prefer, locked = False, True
        defaults = dict(aliases=False, inline_panel=True, prefer_lintel=False,
                        background_seconds=86400 if hosted else 600, max_jobs=32 if hosted else 4)
        values = dict(defaults, aliases="--aliases" in flags, inline_panel="--inline-panel" in flags,
                      prefer_lintel=prefer)
        for flag, field in (("--background-seconds=", "background_seconds"), ("--max-jobs=", "max_jobs")):
            for arg in flags:
                if arg.startswith(flag):
                    values[field] = int(arg[len(flag):])
        # Bind saves to this connection and the files this panel actually saw.
        digest = hashlib.blake2s(key=self.key)
        digest.update(files[RECEIPT] + stamp(config) + stamp(agents))
        return dict(values=values, defaults=defaults, revision=digest.hexdigest(), locked=locked,
                    override=(self.home / "AGENTS.override.md").is_file())

    def save(self, revision, values):
        state = self.read()
        if state["revision"] != revision:
            return "Settings changed or Lintel reconnected. Reload before saving."
        if (not isinstance(values, dict) or values.keys() != state["values"].keys()
                or any(type(values[k]) is not type(v) for k, v in state["values"].items())
                or not 600 <= values["background_seconds"] <= 86400 or not 1 <= values["max_jobs"] <= 64):
            raise ValueError("Invalid preferences")
        changes = {k: v for k, v in values.items() if state["values"][k] != v}
        prefer = changes.pop("prefer_lintel", None)
        if prefer is not None and state["locked"]:
            return "Review the custom Lintel section in AGENTS.md first."
        if changes:
            apply = plugin_plan(self.home, self.exe, "plugin", changes, prefer)
            if self.read()["revision"] != revision:
                return "Settings changed. Reload before saving."
            apply()
        elif prefer is not None:
            edits = shell_changes(self.home, prefer)
            if self.read()["revision"] != revision:
                return "Settings changed. Reload before saving."
            apply_changes(edits)
        if self.read()["values"] != values:
            return "Could not verify saved settings. Reload to check them."
        return None


def configure(exe, args):
    codex = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    conf = codex / "config.toml"
    installed = plugin_settings(contents(conf))[1] is not None
    if args.plugin or installed or (args.remove and (codex / "lintel-marketplace" / RECEIPT).exists()):
        if args.remove_skill or args.mcp_only:
            raise ValueError("The plugin bundles its skill. Run lintel --codex --remove before a tool-only installation.")
        settings = dict(allow_tests=args.allow_tests, execution=args.execution,
                        background_seconds=args.background_seconds, host_managed=args.host_managed,
                        max_jobs=args.max_jobs, aliases=args.aliases, inline_panel=args.inline_panel)
        action = plugin_plan(codex, exe, "remove" if args.remove else "plugin", settings,
                             args.prefer_lintel, checking=args.check)
        if args.check:
            print("Lintel plugin is current.")
        else:
            action()
            print("Removed the local Lintel plugin." if args.remove else "Installed the local Lintel plugin.")
            print("Restart Codex to refresh tools and skills.")
        return
    changes = []
    if not args.remove_skill:
        old = contents(conf)
        new = registration(exe, old, args.remove, args.allow_tests, args.execution,
                           args.background_seconds, args.host_managed, args.max_jobs, args.aliases,
                           inline_panel=args.inline_panel)
        if not args.remove:
            active = tomllib.loads(new.decode("utf-8-sig"))["mcp_servers"]["lintel"]["args"]
            probe(exe, "--host-managed" in active, "--aliases" in active, "--inline-panel" in active)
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
    changes.extend(shell_changes(codex, False if removing else args.prefer_lintel, plugin=False))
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
    parser.add_argument("--plugin", action="store_true",
                        help="install or refresh the local Codex plugin with Brick and the Lintel skill")
    parser.add_argument("--aliases", action=argparse.BooleanOptionalAction, default=None,
                        help="prefer the shortest Brick aliases in Codex, or restore full directives")
    parser.add_argument("--inline-panel", action=argparse.BooleanOptionalAction, default=None,
                        help="show inline Brick history (default for new plugin installations)")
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
    if args.plugin and (args.remove or args.remove_skill or args.mcp_only):
        parser.error("Use --plugin alone or with plugin configuration options.")
    if args.prefer_lintel is not None and (args.mcp_only or args.remove or args.remove_skill):
        parser.error("Manage the shell preference with the Brick tool and Lintel skill together.")
    if args.host_managed and args.execution:
        parser.error("Use --host-managed without an execution override.")
    if args.background_seconds is not None and not 600 <= args.background_seconds <= 86400:
        parser.error("Choose a background limit from 600 to 86400 seconds.")
    if args.max_jobs is not None and not 1 <= args.max_jobs <= 64:
        parser.error("Choose a job limit from 1 to 64.")
    if (args.remove or args.remove_skill) and (args.execution or args.background_seconds or args.max_jobs
                                              or args.aliases is not None or args.inline_panel is not None):
        parser.error("Cannot configure Brick while removing the registration or skill.")
    exe = args.exe.resolve()
    try:
        configure(exe, args)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"lintel: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
