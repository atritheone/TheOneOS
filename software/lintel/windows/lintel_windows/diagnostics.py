"""Render verified outcomes only. Ambiguous changes and unknown fields use structured receipts."""

import windows_brick as brick

from .compact import ENVELOPE, STEP, relative
from .presentation import CONTROL, UNSAFE, cell, safe, table


def edit(view, cwd):
    if (view.get("reversible") is not True or not view.get("change")
            or view.keys() - {"id", "change", "changed", "reversible", "undone", "paths", "differences", "syntax"}):
        return None
    paths = view.get("paths", ())
    if not paths or len(paths) != view["changed"] or any(not safe(p) or " - " in p for p, _, _ in paths):
        return None
    lines = ["Committed - " + view["id"]]
    if view.get("undone"):
        lines.append("Undone - " + view["undone"])
    if len(paths) > 1:
        lines.append(f"{len(paths)} paths changed")
    verbs = {"create": "Created", "remove": "Removed", "replace": "Replaced", "restore": "Restored"}
    for path, action, _ in paths:
        lines.append(f"{verbs.get(action, action)} - {path}")
    if "syntax" in view:
        lines.append("Syntax - " + str(view["syntax"]))
    lines.append("Undo - " + view["change"])
    for row in view.get("differences", ()):
        if "diff" not in row or row.keys() - {"revision", "path", "state", "diff"}:
            return None
        path = relative(row["path"], cwd)
        if not safe(path):
            return None
        diff = row["diff"]
        if diff.startswith("--- ") and "\n+++ " in diff:
            diff = diff.split("\n", 2)[2]
        if CONTROL.search(diff) or UNSAFE.search(diff.translate({9: None, 10: None, 13: None})):
            return None
        if len(paths) != 1 or paths[0][0] != path or row["state"] != "changed":
            lines.append(f"{row['state']} - {path}")
        lines.append(diff)
    return "\n".join(lines).encode()


def issue(info):
    """One standalone failure or one affected group. Never infer completeness from page delivery."""
    code = info.get("error", info.get("code"))
    state = info["status"].capitalize() if not info.get("limited") or info["status"] != "ok" else "Limited"
    heading = [state, code]
    if "id" in info:
        heading.append(info["id"])
    lines = [" - ".join(heading)]
    if "step" in info:
        label = f"Step {info['step']}"
        if "directive" in info:
            label += " - " + info["directive"]
        lines.append(label)
    if "path" in info:
        if not safe(info["path"]):
            return None
        lines.append(info["path"])
    if "message" in info and info["message"] != code.replace("_", " "):
        if not safe(info["message"]):
            return None
        lines.append(info["message"])
    for key in ("column", "field", "symbol"):
        if key in info:
            value = cell(info[key])
            if value is None:
                return None
            lines.append(f"{key.capitalize()} - {value}")
    if "available" in info:
        available = info["available"]
        if not all(safe(k) and "," not in k for k in available):
            return None
        lines.append("Available - " + ", ".join(available))
    if info.get("limited"):
        lines.append("Search limited")
    if "scanned" in info:
        lines.append(f"{info['matches']} matches, {info['lines']} lines, {info['scanned']} scanned")
    if "usable_matches" in info:
        lines.append(f"{info['usable_matches']} usable matches")
    if info.get("inputs_complete") is False or info.get("totals_complete") is False:
        lines.append("Incomplete inputs and totals")
    if "skipped_count" in info:
        files = "file" if info["skipped_count"] == 1 else "files"
        lines.append(f"Skipped - {info['skipped_count']} {files}")
        for row in info["skipped"]:
            if set(row) != {"path", "reason"} or not safe(row["path"]):
                return None
            lines.append(f"  {row['reason']} - {row['path']}")
    if info.get("omitted"):
        lines.append(f"{info['omitted']} more skipped files")
    if info.get("usable_counts"):
        counts = table(info["usable_counts"])
        if not counts:
            return None
        lines.extend(["Verified counts", counts])
    if info.get("omitted_counts"):
        lines.append(f"{info['omitted_counts']} more counts")
    for step in info.get("skipped_steps", []):
        lines.append(f"Step {step['step']} - {step['directive']} skipped - {step['code']} on step {step['depends_on']}")
    if "hint" in info:
        if not safe(info["hint"]):
            return None
        lines.append(info["hint"])
    if info.get("scope") or info.get("snapshot") or "excluded_count" in info:
        return None
    return "\n".join(lines)


def failure(result, view):
    if "pending_changes" in result or result.get("receipt_error"):
        return None
    if view is result:
        if result["steps"] or result["items"] or result.get("next") or result.keys() - ENVELOPE - {"message"}:
            return None
    elif view.keys() - {"status", "error", "code", "id", "step", "path", "message", "column", "field",
                        "available", "hint", "exhausted", "skipped_steps"}:
        return None
    if "path" in view:
        view = dict(view, path=relative(view["path"], result["cwd"]) or ".")
    answer = issue(view)
    return answer.encode() if answer else None


def syntax(result):
    steps = result["steps"]
    if (result.get("schema") != "diagnostic.v1" or result["code"] != "syntax_error" or len(steps) != 1
            or steps[0]["directive"] != "check syntax" or result.keys() - ENVELOPE
            or steps[0].keys() - STEP - {"checked", "failures", "resolution"}):
        return None
    lines = [f"Failed - syntax_error - {result['id']}",
             f"{steps[0]['checked']} checked, {steps[0]['failures']} failed"]
    for row in result["items"]:
        if set(row) != {"path", "line", "column", "code", "message"} or row["code"] != "syntax_error":
            return None
        if not safe(row["path"]) or not safe(row["message"]):
            return None
        lines.append(f"{relative(row['path'], result['cwd'])} {row['line']}:{row['column']} - {row['message']}")
    if result.get("next"):
        lines.insert(0, f"@page {result['next']} {result['total_rows']}")
    return "\n".join(lines).encode()
