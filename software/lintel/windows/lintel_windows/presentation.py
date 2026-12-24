"""Small, deterministic views of known Brick results. Unknown shapes keep their JSON."""

import re

import windows_brick as brick

UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")
CONTROL = re.compile(r"(?m)^\s*@(?:group|page|prefix|details|change|reuse|seen)\b")
NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")


def safe(s):
    return isinstance(s, str) and s and s == s.strip() and not UNSAFE.search(s) and not s.startswith("@")


def cell(value):
    """Return one scalar, quoting strings that could be mistaken for other types."""
    if type(value) in (int, float, bool) or value is None:
        return brick.encode(value).decode()
    if not isinstance(value, str) or UNSAFE.search(value):
        return None
    if (not safe(value) or value.startswith(("'", '"', "{", "[")) or value.casefold() in ("true", "false", "null")
            or NUMBER.fullmatch(value) or "  " in value or " - " in value):
        return brick.quote(value)
    return value


def table(rows):
    if not rows:
        return None
    keys = list(rows[0])
    if not keys or not all(safe(k) for k in keys):
        return None
    output = ["\t".join(keys)]
    for row in rows:
        if list(row) != keys:
            return None
        cells = [cell(v) for v in row.values()]
        if None in cells:
            return None
        output.append("\t".join(cells))
    return "\n".join(output)


def fields(values):
    lines = []
    for key, value in values.items():
        if key.casefold() in {"undo", "undone", "committed", "failed", "partial", "denied", "limited", "invalid"}:
            return None
        text = cell(value)
        if not safe(key) or " - " in key or text is None:
            return None
        lines.append(f"{key} - {text}")
    return "\n".join(lines)


def capabilities(row):
    if set(row) != {"total", "engine", "allowed", "conditional", "denied", "writes", "tests",
                    "execution", "background", "max_jobs", "query"}:
        return None
    return (
        "{total} directives, {engine} available in engine\n"
        "MCP - {allowed} allowed, {conditional} conditional, {denied} denied\n"
        "Writes {writes}, tests {tests}\n"
        "Execution {execution}, background {background}, max jobs {max_jobs}\n"
        "{query}"
    ).format_map({k: ("on" if v else "off") if type(v) is bool else v for k, v in row.items()})


def arguments(values):
    parts = []
    for key, value in values.items():
        if isinstance(value, list) and all(isinstance(v, str) and not UNSAFE.search(v) for v in value):
            value = "[" + ", ".join(map(brick.quote, value)) + "]"
        elif isinstance(value, str) and not UNSAFE.search(value):
            value = brick.quote(value)
        else:
            value = brick.encode(value).decode()
        parts.append(f"{key} {value}")
    return ", ".join(parts)


def validation(rows, explain):
    blocks = []
    for row in rows:
        if row.keys() - {"id", "name", "args", "link", "span", "effect", "returns", "accepts", "group",
                         "step", "mcp", "executable", "reason"}:
            return None
        lines = [f"{row['mcp'].capitalize()} - {row['name']}"]
        if len(rows) > 1 or row["step"] != 1 or row["group"] != 1:
            lines[0] = f"Group {row['group']} step {row['step']} ({row['link']}) - " + lines[0]
        if "reason" in row:
            lines.append(row["reason"])
        if "executable" in row:
            lines.append("Executable - " + row["executable"])
        if row["args"]:
            lines.append(arguments(row["args"]))
        accepted = " from " + ", ".join(row["accepts"]) if row["accepts"] else ""
        lines.append(f"{row['effect']}{accepted} -> {row['returns']}")
        if explain:
            lines.append(f"{row['id']} - span {row['span'][0]}-{row['span'][1]}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def labelled(label, parts, separator=", "):
    """Break long lists between complete clauses, preserving literal examples."""
    line = label + " - " + parts[0]
    lines = []
    for part in parts[1:]:
        if len(line) + len(separator) + len(part) > 96:
            lines.append(line)
            line = "  " + part
        else:
            line += separator + part
    return "\n".join([*lines, line])


def help_entry(spec, requirements):
    if spec.keys() - {"id", "version", "name", "aliases", "category", "description", "usages", "operands",
                      "clauses", "exclusive", "defaults", "requires", "returns", "accepts", "effect", "provider",
                      "headless", "examples", "preview", "result_fields", "input", "retry", "errors", "limits",
                      "available", "quotation", "mcp", "reason", "runner"}:
        return None
    lines = [spec["description"], *spec["usages"]]
    if spec.get("clauses"):
        lines.append(labelled("Options", [c["form"] for c in spec["clauses"]], " | "))
    if spec.get("aliases"):
        lines.append("Aliases - " + ", ".join(spec["aliases"]))
    if "available" in spec:
        lines.append("Engine - " + ("available" if spec["available"] else "unavailable"))
    if "mcp" in spec:
        lines.append("MCP - " + spec["mcp"] + (" - " + spec["reason"] if spec.get("reason") else ""))
    for key in ("effect", "requires", "input", "accepts", "returns", "result_fields", "defaults",
                "exclusive", "retry", "errors"):
        value = spec.get(key)
        if not value or (key in ("retry", "errors") and not requirements):
            continue
        label = key.replace("_", " ").capitalize()
        if key == "exclusive":
            lines.append(labelled(label, [" or ".join(options) for options in value], " | "))
        elif isinstance(value, dict):
            lines.append(labelled(label, [arguments({k: v}) for k, v in value.items()]))
        elif isinstance(value, list):
            lines.append(labelled(label, value))
        else:
            lines.append(f"{label} - {value}")
    if spec.get("runner"):
        lines.append(labelled("Runner", [arguments({k: v}) for k, v in spec["runner"].items()]))
    if requirements and "provider" in spec:
        lines.append(f"Provider - {spec['provider']}, headless {spec['headless']}, preview {spec['preview']}")
        if spec.get("limits"):
            lines.append(labelled("Limits", [arguments({k: v}) for k, v in spec["limits"].items()]))
    lines.extend(spec["examples"])
    if "quotation" in spec:
        lines.append(spec["quotation"])
    if "operands" in spec:
        lines.append("Use reply=full for the complete schema.")
    return "\n".join(lines)


def rejection(value):
    """Preflight failures have no engine receipt or operation ID."""
    if value.keys() - {"code", "message", "executed", "directive", "step", "group", "span", "reason", "column"}:
        return None
    label = "Denied" if value["code"] == "not_allowed" else "Invalid"
    parts = [label, value["code"]]
    if value.get("reason"):
        parts.append(value["reason"])
    lines = [" - ".join(parts)]
    where = [f"{k} {value[k]}" for k in ("group", "step", "column") if k in value]
    if value.get("span"):
        where.append("span " + "-".join(map(str, value["span"])))
    if value.get("directive"):
        where.append(value["directive"])
    if where:
        lines.append(" - ".join(where))
    if value.get("message"):
        if not safe(value["message"]):
            return None
        lines.append(value["message"])
    lines.append("Nothing executed")
    return "\n".join(lines).encode()


def execution(view, result):
    if isinstance(view, str):
        # Check only the original stdout. The adapter may have added a real @page header.
        raw = result["items"][0].get("stdout", "")
        if CONTROL.search(raw) or UNSAFE.search(raw.translate({9: None, 10: None, 13: None})):
            return brick.encode(result["items"][0] | {"next": result.get("next")})
        return view.encode()
    if view.keys() - {"id", "state", "exit", "next", "error", "elapsed_ms", "sizes", "stdout", "stderr",
                      "stdout_binary_bytes", "stderr_binary_bytes", "stdout_encoding", "stderr_encoding",
                      "hint", "truncated"}:
        return None
    lines = [f"{view['id']} - {view['state']}"]
    if "exit" in view:
        lines[0] += f" - exit {view['exit']}"
    if view.get("error") and view["error"] != view["state"]:
        lines[0] += " - " + view["error"]
    if "elapsed_ms" in view:
        lines.append(f"Elapsed - {view['elapsed_ms']} ms")
    if view.get("truncated"):
        lines.append("Output truncated")
    if "sizes" in view:
        lines.append("Bytes - " + arguments(view["sizes"]))
    for key in ("stdout", "stderr"):
        if key in view:
            raw = view[key]
            if CONTROL.search(raw) or UNSAFE.search(raw.translate({9: None, 10: None, 13: None})):
                return None
            if "\n" in raw.rstrip("\r\n") and "stdout" in view and "stderr" in view:
                return None
            encoding = view.get(key + "_encoding")
            lines.append(key + (f" ({encoding})" if encoding else "") + " - " + raw)
        if key + "_binary_bytes" in view:
            lines.append(f"{key} - binary, {view[key + '_binary_bytes']} bytes")
    if view.get("hint"):
        lines.append(view["hint"])
    if view.get("next"):
        lines.insert(0, "@page " + view["next"])
    return "\n".join(lines).encode()
