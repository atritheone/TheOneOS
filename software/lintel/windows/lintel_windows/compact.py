"""Project a finished Brick result for MCP. Never edit a receipt or cursor."""

import windows_brick as brick

LOCATION = {"tier", "change tier", "return to previous tier"}
LISTINGS = {"list files", "list tiers", "open tier", "open tiers", "expose tier", "expose tiers",
            "search names", "search files", "search tiers"}
PROJECTS = {"show outline of", "show dependencies of", "find definition", "find references to"}
# Only discard known bookkeeping. Provider-specific outcomes stay visible.
ENVELOPE = {
    "id", "v", "status", "code", "steps", "items", "schema", "cwd", "complete", "next",
    "offset", "rows", "total_rows", "page_bytes", "reason", "bytes_read", "entries",
    "elapsed_ms", "parse_ms", "bind_ms", "cpu_ms", "peak_rss_bytes", "io",
}
STEP = {
    "id", "step", "directive", "status", "code", "span", "link", "schema", "rows",
    "input_rows", "elapsed_ms", "first_item_ms", "streamed",
}


def page_rows(steps, ctx):
    first = steps[0].name
    if first == "read next page of":
        cursor = ctx.cursors.get(steps[0].args["target"])
        if not cursor:
            return 50
        return {"line.v1": 200, "path.v1": 200, "match.v1": 100}.get(cursor["data"].get("schema"), 50)
    if first == "search":
        return 100
    if first in LISTINGS or (first == "read" and not {"format", "table", "rows"} & steps[0].args.keys()):
        return 200
    return 50


def records(rows):
    """Keep untrusted keys inside items or columns, separate from control fields."""
    plain = {"items": rows}
    if len(rows) < 2 or not isinstance(rows[0], dict):
        return plain
    keys = list(rows[0])
    if not keys or not all(isinstance(row, dict) and list(row) == keys for row in rows):
        return plain
    table = {"columns": keys, "rows": [list(row.values()) for row in rows]}
    return table if len(brick.encode(table)) < len(brick.encode(plain)) else plain


def relative(path, cwd):
    return path.removeprefix(cwd.rstrip("/") + "/") if cwd else path


def by_path(rows, cwd, keys, label):
    # Consecutive groups preserve row order even if a path occurs again.
    groups = []
    for row in rows:
        path = relative(row["path"], cwd)
        if not groups or groups[-1]["path"] != path:
            groups.append({"path": path, "rows": []})
        groups[-1]["rows"].append([row[k] for k in keys])
    return {"columns": keys, label: groups}


def data(result, last):
    rows, cwd = result["items"], result["cwd"]
    name = last["directive"]
    if not rows:
        return {"items": []}
    if name in LOCATION:
        return {"cwd": cwd}
    if name in ("check file", "check path", "check tier"):
        return {"exists": rows[0]["exists"]}
    if (name in {"count", "count where", "average", "maximum", "minimum", "sum", "total"} and len(rows) == 1
            and set(rows[0]) <= {"count", "average", "maximum", "minimum", "sum", "numerator", "denominator"}):
        return dict(rows[0])
    if name == "calculate" and rows[0].get("denominator") == 1:
        return {"value": rows[0]["value"]}
    if name in PROJECTS or name == "hash":
        if (len(rows) > 1 and len({r["path"] for r in rows}) < len(rows)
                and all(r.keys() == rows[0].keys() for r in rows)):
            return by_path(rows, cwd, [k for k in rows[0] if k != "path"], "files")
        return records([dict(r, path=relative(r["path"], cwd)) for r in rows])
    if name in LISTINGS:
        if name in ("list files", "list tiers"):
            return {name.split()[1]: [relative(r["path"], cwd) for r in rows]}
        return {"entries": [[relative(r["path"], cwd), r["kind"]] for r in rows]}
    if name == "keep" and all(set(r) == {"name"} for r in rows):
        return {"names": [r["name"] for r in rows]}
    # Slice operations change the declared schema to record.v1 but leave
    # row identity intact. Never infer a provider just from user JSON keys.
    steps = result["steps"]
    sliced = len(steps) > 1 and all(s["directive"] in {"take", "take last", "skip"} for s in steps[1:])
    if ((name == "read" and result["schema"] == "line.v1")
            or sliced and steps[0]["directive"] == "read" and "numbered" in steps[0]):
        first, file = rows[0]["line"], rows[0]["name"]
        if all(set(r) == {"line", "name", "text"} and r["line"] == first + i and r["name"] == file
               for i, r in enumerate(rows)):
            return {"name": file, "first": first, "lines": [r["text"] for r in rows]}
    if (name == "search" and result["schema"] == "match.v1") or (
            sliced and steps[0]["directive"] == "search" and "matched" in rows[0]):
        keys = ["line", "column", "end_column", "text"]
        keys.extend(k for k in ("before", "after") if any(row[k] for row in rows))
        return by_path(rows, cwd, keys, "matches")
    return records(rows)


def details(step):
    fields = {k: v for k, v in step.items() if k not in STEP}
    if step["directive"] in ("read", "read definition", "read class", "read method"):
        for key in ("path", "revision", "encoding", "numbered"):
            fields.pop(key, None)
    if step["directive"] == "search":
        for key in ("lines", "matches", "scanned"):
            fields.pop(key, None)
        if fields.get("skipped") == []:
            del fields["skipped"]
    if step["directive"] in ("check file", "check path", "check tier"):
        fields.pop("value", None)
    if (step["directive"] in PROJECTS or step["directive"] == "find callers of") and fields.get("failures") == 0:
        for key in ("checked", "failures", "resolution"):
            fields.pop(key, None)
    if fields.get("exhausted") is True:
        del fields["exhausted"]
    return fields


def project(result, undo=None):
    steps = result["steps"]
    if (not steps or result.keys() - ENVELOPE or result.get("reason") not in (None, "page_limit")
            or not result["complete"] and not result["next"]):
        return result
    last = steps[-1]
    if result["status"] != "ok":
        # Only collapse a terminal failure following uneventful read steps.
        if (result["items"] or result["next"] or result["status"] not in ("failed", "denied")
                or last["status"] != result["status"] or last["code"] != result["code"]
                or last.keys() - STEP - {"message", "path", "field", "available"}
                or any(s["status"] != "ok" or s["directive"] in LOCATION
                       or details(s).keys() - {"exhausted"} for s in steps[:-1])):
            return result
        error = {"status": result["status"], "error": result["code"], "id": result["id"]}
        if len(steps) > 1:
            error["step"] = last["step"]
        for key in ("message", "path", "field", "available"):
            if key in last and (key != "message" or last[key] != result["code"].replace("_", " ")):
                error[key] = last[key]
        return error
    if any(s["status"] != "ok" or s["code"] == "receipt" or s.get("skipped") or s.get("limited")
           for s in steps):
        return result
    if last["code"] == "not_modified":
        return {"unchanged": True}
    if last["code"] == "unchanged":
        out = {"id": result["id"], "code": "unchanged", **details(last), "items": result["items"]}
    elif last.get("change"):
        if len(steps) != 1 or last["code"] != "committed":
            return result
        out = {"id": result["id"], **details(last)}
        if undo:
            out["undone"] = undo
        if result["items"]:
            out["paths"] = [[relative(r["path"], result["cwd"]), r["action"], r["revision"]]
                            for r in result["items"]]
    else:
        out = data(result, last)
        extra = [dict(step=s["step"], **fields) for s in steps if (fields := details(s))]
        if extra:
            out["details"] = extra
        if any(s["code"] == "changed_tier" for s in steps):
            out["cwd"] = result["cwd"]
    if result["next"]:
        out.update(next=result["next"], total=result["total_rows"])
    return out
