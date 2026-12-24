"""Project a finished Brick result for MCP. Never edit a receipt or cursor."""

import windows_brick as brick

LOCATION = {"tier", "change tier", "return to previous tier"}
LISTINGS = {"list files", "list tiers", "open tier", "open tiers", "expose tier", "expose tiers",
            "search names", "search files", "search tiers"}
PROJECTS = {"show outline of", "show dependencies of", "find definition", "find references to"}
# Only discard known bookkeeping. Provider-specific outcomes stay visible.
ENVELOPE = {
    "pages_complete", "inputs_complete", "skipped_count", "limited",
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


def sliced(steps):
    """Only these operations preserve the original row identity and order."""
    return len(steps) > 1 and all(s["directive"] in {"take", "take last", "skip"} for s in steps[1:])


def data(result, last):
    rows, cwd = result["items"], result["cwd"]
    name = last["directive"]
    if not rows:
        return {"items": []}
    if last["code"] in ("relocated", "differences"):
        return {"changes": rows}
    if last["code"] == "verified":
        return records([dict(r, path=relative(r["path"], cwd)) for r in rows])
    if name in LOCATION:
        return {"cwd": cwd}
    if name in ("check file", "check path", "check tier"):
        return {"exists": rows[0]["exists"]}
    if (name in {"count", "count where", "average", "maximum", "minimum", "sum", "total"} and len(rows) == 1
            and set(rows[0]) <= {"count", "average", "maximum", "minimum", "sum", "numerator", "denominator"}):
        return dict(rows[0])
    if name == "calculate" and rows[0].get("denominator") == 1:
        return {"value": rows[0]["value"]}
    if name in PROJECTS or name == "hash" or last["code"] in ("trace", "sites"):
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
    is_slice = sliced(steps)
    if (name == "summarize by" and len(steps) == 2 and steps[0]["directive"] == "search"
            and all(set(row) == {"path", "count"} for row in rows)):
        return records([dict(row, path=relative(row["path"], cwd)) for row in rows])
    if ((name == "read" and result["schema"] == "line.v1")
            or is_slice and steps[0]["directive"] == "read" and "numbered" in steps[0]):
        first, file = rows[0]["line"], rows[0]["name"]
        if all(set(r) == {"line", "name", "text"} and r["line"] == first + i and r["name"] == file
               for i, r in enumerate(rows)):
            return {"name": file, "first": first, "lines": [r["text"] for r in rows]}
    if (name == "search" and result["schema"] == "match.v1") or (
            is_slice and steps[0]["directive"] == "search" and "matched" in rows[0]):
        keys = ["line", "column", "end_column", "text"]
        keys.extend(k for k in ("before", "after") if any(row[k] for row in rows))
        return by_path(rows, cwd, keys, "matches")
    return records(rows)


def native_output(result, auto):
    """Project native replies only. Keep original captures available via wait for or read log."""
    if (result.get("pending_changes") or result.get("receipt_error") or len(result["items"]) != 1
            or result.get("schema") not in ("native.v1", "operation.v1")):
        return None
    row = result["items"][0]
    if not row.get("id", "").startswith("WIN") or "sizes" not in row:
        return None
    if result["schema"] == "operation.v1" and result["steps"][0]["directive"] == "session operations":
        return None
    view = dict(id=row["id"], state=row["state"])
    if row["exit"] is not None:
        view["exit"] = row["exit"]
    if row["truncated"]:
        view.update(truncated=True, sizes=row["sizes"])
    if result["next"]:
        view["next"] = result["next"]
    if result["status"] != "ok":
        view["error"] = result["code"]
    if result["schema"] == "operation.v1":
        return {**view, "elapsed_ms": row["elapsed_ms"], "sizes": row["sizes"]}
    for key in ("stdout", "stderr"):
        if key + "_base64" in row:
            view[key + "_binary_bytes"] = row["sizes"][key]
            view["hint"] = "Use read log " + row["id"] + " as bytes"
        elif row.get(key):
            view[key] = row[key]
            if key + "_encoding" in row:
                view[key + "_encoding"] = row[key + "_encoding"]
    if (auto and row["state"] == "exited" and not view.keys() - {"id", "state", "exit", "stdout", "next"}
            and not view.get("stdout", "").startswith(("@page ", "@group ", "@prefix "))):
        prefix = "@page " + view["next"] + "\n" if result["next"] else ""
        return prefix + (view.get("stdout") or "OK")
    return view


def details(step):
    fields = {k: v for k, v in step.items() if k not in STEP}
    if step.get("operation", "").startswith("WIN") and step["status"] == "ok":
        if not step.get("stderr_bytes") and not step.get("truncated"):
            return {}
    if step["directive"] in ("read", "read definition", "read class", "read method",
                             "read changes to definition", "read changes to class", "read changes to method"):
        for key in ("path", "revision", "encoding", "numbered"):
            fields.pop(key, None)
    if step["directive"] == "search":
        for key in ("lines", "matches", "scanned"):
            fields.pop(key, None)
        if fields.get("scope") == "text_files":
            fields.pop("excluded", None)  # Full receipt retains the paths and reasons.
        if fields.get("skipped") == []:
            del fields["skipped"]
    if step["directive"] in ("check file", "check path", "check tier"):
        fields.pop("value", None)
    if (step["directive"] in PROJECTS or step["directive"] in (
            "find callers of", "show changes to outline of", "show changes to dependencies of")
            ) and fields.get("failures") == 0:
        for key in ("checked", "failures", "resolution"):
            fields.pop(key, None)
    if fields.get("exhausted") is True:
        del fields["exhausted"]
    if step["directive"] == "from" and step["code"] == "snapshot":
        fields.pop("age_seconds", None)
        fields.pop("snapshot", None)
    return fields


def needs_receipt(steps):
    return any(s["status"] != "ok" or s["code"] == "receipt" or s.get("skipped") or s.get("limited")
               for s in steps)


def missing_field(steps):
    """Keep the failing column, row, available names and skipped consumers."""
    failed = next((s for s in steps if s["status"] != "ok"), None)
    if not failed or failed["status"] != "failed" or failed["code"] != "missing_field":
        return None
    i = steps.index(failed)
    if (failed.keys() - STEP - {"field", "message", "available", "row", "exhausted"}
            or any(s["directive"] in LOCATION or details(s).keys() - {"exhausted"} for s in steps[:i])
            or any(s["status"] != "skipped" or s["code"] != "dependency_failed" or s.keys() - STEP
                   for s in steps[i + 1:])):
        return None
    issue = dict(step=failed["step"], **details(failed))
    if issue.get("available") and issue.get("message") == (
            "Missing field. Available fields include " + ", ".join(issue["available"]) + "."):
        del issue["message"]
    if i + 1 < len(steps):
        issue["skipped"] = [{k: s[k] for k in ("step", "directive", "code")} for s in steps[i + 1:]]
    return issue


def project(result, undo=None):
    steps = result["steps"]
    if (not steps and result.get("code") in ("stale_cursor", "stale_revision")
            and result["status"] == "failed" and not result["items"] and not result.get("pending_changes")):
        return dict(status="failed", error=result["code"], id=result["id"],
                    **{key: result[key] for key in ("message", "hint", "path") if key in result})
    if "groups" in result:
        grouped = collection(result)
        return grouped if grouped is not None else result
    if (not steps or result.keys() - ENVELOPE or result.get("reason") not in (None, "page_limit")
            or not result["complete"] and not result["next"]):
        return result
    last = steps[-1]
    if (len(steps) == 1 and last["directive"] == "run tests in" and len(result["items"]) == 1
            and last["code"] in ("tests_failed", "tests_passed", "tests_skipped") and not result["next"]):
        return dict(id=result["id"], status=result["status"], code=last["code"], items=result["items"])
    if result["status"] != "ok":
        if result["status"] == "partial":
            return partial(result) or result
        if (len(steps) > 1 and not result["items"] and not result["next"]
                and steps[0]["code"] in ("not_found", "not_a_tier", "not_a_file", "permission_denied", "stale_revision")
                and not steps[0].keys() - STEP - {"message", "path", "exhausted", "hint"}
                and all(s["code"] == "dependency_failed" and not s.keys() - STEP for s in steps[1:])):
            return dict(status=result["status"], error=result["code"], id=result["id"],
                        step=1, **details(steps[0]), skipped_steps=dependencies(steps[1:]))
        if result["status"] == "failed" and not result["next"] and not result.get("offset"):
            if not result["items"] and result["code"] == "missing_field" and (issue := missing_field(steps)):
                return dict(status="failed", error=result["code"], id=result["id"], **issue)
            if (len(steps) == 1 and result["code"] == last["code"] in ("ambiguous_definition", "match_count")
                    and not details(last).keys() - {"changed", "conflicts"} and not last.get("changed")
                    and all("path" in row for row in result["items"])):
                items = [dict(r, path=relative(r["path"], result["cwd"])) for r in result["items"]]
                return dict(status="failed", error=result["code"], id=result["id"], items=items, **details(last))
        # Only collapse a terminal failure following uneventful read steps.
        if (result["items"] or result["next"] or result["status"] not in ("failed", "denied")
                or last["status"] != result["status"] or last["code"] != result["code"]
                or last.keys() - STEP - {"message", "path", "field", "available", "column", "hint"}
                or any(s["status"] != "ok" or s["directive"] in LOCATION
                       or details(s).keys() - {"exhausted"} for s in steps[:-1])):
            return result
        error = {"status": result["status"], "error": result["code"], "id": result["id"]}
        if len(steps) > 1:
            error["step"] = last["step"]
        for key in ("message", "path", "field", "available", "column", "hint"):
            if key in last and (key != "message" or last[key] != result["code"].replace("_", " ")):
                error[key] = last[key]
        return error
    if needs_receipt(steps):
        return partial(result) or result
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


def dependencies(steps):
    return [dict(step=s["step"], directive=s["directive"], code=s["code"], depends_on=s["step"] - 1)
            for s in steps]


def search_warning(step, cwd):
    if (step["directive"] != "search" or step["status"] != "partial" or step["code"] != "searched"
            or step.keys() - STEP - {"scanned", "lines", "matches", "skipped", "exhausted", "limited",
                                    "usable_matches", "totals_complete", "usable_counts", "omitted_counts", "hint"}
            or not step.get("skipped")):
        return None
    skipped = step["skipped"]
    warning = dict(inputs_complete=False, totals_complete=False, skipped_count=len(skipped), scanned=step["scanned"],
                   lines=step["lines"], matches=step["matches"],
                   skipped=[dict(r, path=relative(r["path"], cwd)) for r in skipped[:8]])
    for key in ("usable_matches", "omitted_counts", "hint"):
        if key in step:
            warning[key] = step[key]
    if "usable_counts" in step:
        warning["usable_counts"] = [dict(r, path=relative(r["path"], cwd)) for r in step["usable_counts"]]
    if len(skipped) > 8:
        warning["omitted"] = len(skipped) - 8
    if step.get("limited") or step.get("exhausted") is False:
        warning["limited"] = True
    return warning


def partial(result):
    """Keep search limits and skips explicit on every page, even the last."""
    if (result.keys() - ENVELOPE or result["status"] not in ("ok", "partial")
            or not result["steps"] or result.get("reason") not in (None, "page_limit")
            or result["complete"] == bool(result["next"])):
        return None
    step = result["steps"][0]
    tail = result["steps"][1:]
    if tail and (result["items"] or any(s["code"] != "dependency_failed" or s.keys() - STEP for s in tail)):
        return None
    if (step["status"], step["code"]) != (result["status"], result["code"]):
        return None
    if result["status"] == "partial":
        warning = search_warning(step, result["cwd"])
        if not warning:
            return None
    elif (step["directive"] == "search" and step["code"] in ("searched", "trace", "sites", "selections")
          and step.get("limited") is True and step.get("skipped") == []
          and not step.keys() - STEP - {"scanned", "lines", "matches", "skipped", "limited", "snapshot",
                                      "scope", "excluded_count", "excluded", "totals_complete"}):
        warning = dict(limited=True, inputs_complete=False, totals_complete=False, scanned=step["scanned"],
                       lines=step["lines"], matches=step["matches"])
        warning.update(details(step))
    else:
        return None
    rows = result["items"]
    if rows and all(set(r) == {"path", "line", "column", "end_column"} for r in rows):
        payload = by_path(rows, result["cwd"], ["line", "column", "end_column"], "files")
    elif rows and all(set(r) == {"path"} for r in rows):
        payload = {"files": [relative(r["path"], result["cwd"]) for r in rows]}
    elif rows and all(set(r) == {"path", "line", "text"} for r in rows):
        payload = by_path(rows, result["cwd"], ["line", "text"], "files")
    else:
        payload = data(result, step)
    if tail:
        warning["skipped_steps"] = dependencies(tail)
    out = dict(status=result["status"], code=result["code"], id=result["id"],
               pages_complete=result["complete"], **warning, data=payload)
    if result["next"] or result["offset"]:
        out.update(next=result["next"], offset=result["offset"], total=result["total_rows"])
    return out


def collection(result, parts=None):
    """Project ordered 'also' branches separately. Offsets in groups are global."""
    if (result.keys() - ENVELOPE - {"groups"} or result["schema"] != "collection.v1"
            or result.get("reason") not in (None, "page_limit")):
        return None
    start = result["offset"]
    stop = start + len(result["items"])
    final = stop == result["total_rows"]
    if (start < 0 or stop > result["total_rows"] or result["rows"] != stop - start
            or final != result["complete"] or final == bool(result["next"])):
        return None
    paged = start > 0 or not final
    answers, issues = [], []
    offset = step = 0
    for number, group in enumerate(result["groups"], 1):
        if (group.keys() != {"first_step", "last_step", "offset", "rows", "schema", "status", "code"}
                or group["offset"] != offset or group["rows"] < 0
                or group["first_step"] != step + 1 or group["last_step"] <= step):
            return None
        steps = result["steps"][step:group["last_step"]]
        step = group["last_step"]
        if group["status"] == "ok":
            # A limited search can stand on its own in an unpaged batch.
            # On split batches retain the warning even on unrelated pages.
            if needs_receipt(steps) and (paged or len(steps) != 1 or not steps[0].get("limited")):
                return None
        elif group["status"] == "failed" and group["code"] == "missing_field" and not group["rows"]:
            issue = missing_field(steps)
            if not issue:
                return None
            issues.append(dict(group=number, status=group["status"], code=group["code"], **issue))
        else:
            # Report every affected group on every page, even before its rows arrive.
            tail = steps[1:]
            if (not steps or (steps[0]["status"], steps[0]["code"]) != (group["status"], group["code"])
                    or tail and (group["rows"] or any(s["code"] != "dependency_failed" or s.keys() - STEP for s in tail))):
                return None
            failed = steps[0]
            warning = search_warning(failed, result["cwd"])
            if warning:
                # Coverage and verified counts already appear in issues.
                # Project only the rows here, without repeating absolute paths.
                steps = [dict({k: v for k, v in failed.items() if k in STEP}, status="ok")]
            elif (group["status"] in ("failed", "denied") and not group["rows"]
                  and group["code"] in ("not_found", "not_a_tier", "not_a_file", "definition_not_found", "permission_denied",
                                        "python_source_required", "stale_revision")
                  and not failed.keys() - STEP - {"path", "message", "symbol", "exhausted", "hint"}):
                warning = {k: v for k, v in failed.items() if k not in STEP}
                if "path" in warning:
                    warning["path"] = relative(warning["path"], result["cwd"])
            else:
                return None
            if tail:
                warning["skipped_steps"] = dependencies(tail)
            issues.append(dict(group=number, step=failed["step"], directive=failed["directive"],
                               status=failed["status"], code=failed["code"], **warning))
        first, offset = offset, offset + group["rows"]
        # Empty groups at a page boundary belong to the following page.
        if (first >= stop and not final) or (first < start and offset <= start):
            continue
        lo, hi = max(first, start), min(offset, stop)
        rows = result["items"][lo - start:hi - start]
        branch = dict(steps=steps, items=rows, schema=group["schema"], status="ok",
                      code=group["code"], cwd=result["cwd"], complete=True, next=None)
        if steps[-1].get("limited"):
            branch.update(id=result["id"], offset=0)
        answer = project(branch) if group["status"] in ("ok", "partial") else {"items": []}
        if answer is branch:
            return None
        if (rows and group["status"] == "partial"
                and all(set(r) == {"path", "line", "column", "end_column"} for r in rows)):
            answer = by_path(rows, result["cwd"], ["line", "column", "end_column"], "files")
        if (paged and rows and steps[-1]["directive"] in ("read definition", "read method", "read class")
                and branch["schema"] == "line.v1" and set(answer) == {"columns", "rows"}
                and all(set(r) == {"name", "line", "text"} and r["name"] == rows[0]["name"]
                        and r["line"] == rows[0]["line"] + i for i, r in enumerate(rows))):
            answer = dict(name=rows[0]["name"], first=rows[0]["line"], lines=[r["text"] for r in rows])
        if parts is not None:
            parts.append((branch, answer))
        if answer == {"items": rows} or (len(rows) == 1 and answer == rows[0]):
            answer = rows
        if paged or result["status"] != "ok":
            answer = dict(group=number, offset=lo - first, total=group["rows"], data=answer)
        answers.append(answer)
    if not answers or offset != result["total_rows"] or step != len(result["steps"]):
        return None
    if issues:
        if (result["status"], result["code"]) != (issues[0]["status"], issues[0]["code"]):
            return None
        return dict(status=result["status"], code=result["code"], id=result["id"], issues=issues,
                    pages_complete=result["complete"],
                    groups=answers, next=result["next"], total=result["total_rows"])
    if result["status"] != "ok" or result["code"] != "collected":
        return None
    if paged:
        return dict(groups=answers, next=result["next"], total=result["total_rows"])
    return answers
