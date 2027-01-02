"""Project and render Brick results for MCP. Preserve original receipts and cursors."""

import os
import re
from decimal import Decimal
from itertools import groupby

import windows_brick as brick

LOCATION = {"tier", "change tier", "return to previous tier", "push tier", "pop tier"}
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


class DirectiveAliases:
    """Shorten only generated directive names. The parser, policy and saved receipts stay canonical."""
    def __init__(self, language):
        self.language = language
        # Keep catalogue order for equally short synonyms.
        self.preferred = {s.name: min(s.aliases, key=len) for s in language.specs.values() if s.aliases}

    def name(self, name):
        spec = self.language.by_name.get(name.casefold())
        return self.preferred.get(spec.name, spec.name) if spec else name

    def alternatives(self, spec):
        first = self.name(spec.name)
        return [s for s in (spec.name, *spec.aliases) if s != first]

    def sentence(self, text):
        """Change directive heads only, and check for ambiguity before suggesting a replay."""
        try:
            steps = self.language.parse(text, fragment=True)
            proposed = text
            limit = len(text)
            for step in reversed(steps):
                start = step.span[0]
                end = start + len(step.spelling)
                if (not step.spelling or end > limit or text[start:end] != step.spelling
                        or self.language.by_name.get(" ".join(step.spelling.casefold().split())) is not step.spec):
                    continue
                proposed = proposed[:start] + self.name(step.name) + proposed[end:]
                limit = start
            if proposed != text:
                check = self.language.parse(proposed, fragment=True)
                if [s.typed() for s in steps] == [s.typed() for s in check]:
                    return proposed
        except brick.Fault:
            pass
        return text

    def completion(self, text):
        # Suggestions may be incomplete. Never rewrite the suffix, including literal paths.
        for prefix in ("help ", "show requirements for "):
            if text.startswith(prefix):
                return prefix + self.name(text[len(prefix):])
        if text.startswith("from "):
            words = text.split(" ", 2)
            if len(words) == 3:
                return " ".join([*words[:2], self.name(words[2])])
        return self.name(text)

    def schema(self, row):
        spec = self.language.by_id.get(row.get("id"))
        if not spec:
            if row.get("name") in ("agents", "record queries") and "examples" in row:
                return dict(row, examples=[self.sentence(s) for s in row["examples"]])
            return row
        if row.get("name") != spec.name:
            return row
        short = self.name(spec.name)
        item = dict(row, name=short)
        if "aliases" in row:
            item["aliases"] = self.alternatives(spec)
        if "usages" in row:
            item["usages"] = [short + s[len(spec.name):] if s == spec.name or s.startswith(spec.name + " ")
                              else s for s in row["usages"]]
        if "examples" in row:
            item["examples"] = [self.sentence(s) for s in row["examples"]]
        return item

    def present(self, reply):
        """Only language provider rows are schemas. Ordinary rows may have identical keys."""
        if reply.get("code") == "completions":
            return dict(reply, items=list(dict.fromkeys(map(self.completion, reply["items"]))))
        steps = reply.get("steps", ())
        if not steps:
            return reply
        items = reply["items"]
        groups = reply.get("groups", (dict(last_step=len(steps), rows=len(items), offset=0),))
        offset = reply.get("offset", 0) if "groups" in reply else 0
        changed = None
        for group in groups:
            step = steps[group["last_step"] - 1]
            spec = self.language.by_id.get(step.get("id"))
            if (not spec or spec.name not in ("help", "show requirements for", "list directives", "check directive", "explain")
                    or step["code"] not in ("help", "catalogue", "valid")):
                continue
            a = group["offset"] - offset
            for index in range(max(0, a), min(len(items), a + group["rows"])):
                if changed is None:
                    changed = list(items)
                changed[index] = self.schema(items[index])
        return dict(reply, items=changed) if changed is not None else reply

    def labels(self, reply):
        # Never walk into application data, log rows or nested historical receipts.
        if not isinstance(reply, dict):
            return reply
        if isinstance(reply.get("directive"), str):
            reply = dict(reply, directive=self.name(reply["directive"]))
        for key in ("steps", "skipped_steps", "issues"):
            if key in reply:
                reply = {**reply, key: [self.labels(row) for row in reply[key]]}
        if reply.get("suggestions") and all(isinstance(s, str) for s in reply["suggestions"]):
            reply = dict(reply, suggestions=[self.name(s) for s in reply["suggestions"]])
        return reply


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
    # Both forms encode exactly the same cells. Each repeated object
    # contributes the encoded keys and one colon per key. The column
    # envelope costs 12 extra bytes plus the names between its brackets.
    key_bytes = len(brick.encode(keys)) - 1
    if (len(rows) - 1) * key_bytes <= 11:
        return plain
    return {"columns": keys, "rows": [list(row.values()) for row in rows]}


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
    steps = [s for s in result["steps"] if s["code"] not in ("fallback_unused", "dependency_failed")]
    if not steps or any(s["status"] != "ok" and not s.get("handled") for s in steps[:-1]):
        return None
    if steps[-1].get("operation", row["id"]) != row["id"]:
        return None
    view = dict(id=row["id"], state=row["state"])
    # A pipe consumes earlier stdout. Independent commands and fallbacks
    # must still show where the earlier result went, including a handled failure.
    prior = [dict(id=s["operation"], exit=s.get("exit"), code=s["code"])
             for s, following in zip(steps, steps[1:])
             if following["directive"] == "run" and s.get("operation", "").startswith("WIN")]
    if prior:
        view["previous"] = prior
    for key in ("pid", "terminal", "unsent_bytes"):
        if key in row:
            view[key] = row[key]
    if row.get("input") and result["schema"] == "operation.v1":
        view["input"] = row["input"]
    for key in ("save_error", "saved"):
        if key in steps[-1]:
            view[key] = steps[-1][key]
    earlier = [dict(id=s["operation"], bytes=s["stderr_bytes"]) for s in steps[:-1]
               if s.get("stderr_bytes") and s.get("operation", "").startswith("WIN")]
    if earlier:
        view["earlier_stderr"] = earlier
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
            and not CONTROL.match(view.get("stdout", ""))):
        prefix = "- page " + view["next"] + "\n" if result["next"] else ""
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
                or last.keys() - STEP - {"message", "path", "field", "available", "line", "column", "hint"}
                or any(s["status"] != "ok" or s["directive"] in LOCATION
                       or details(s).keys() - {"exhausted"} for s in steps[:-1])):
            return result
        error = {"status": result["status"], "error": result["code"], "id": result["id"]}
        if len(steps) > 1:
            error["step"] = last["step"]
        for key in ("message", "path", "field", "available", "line", "column", "hint"):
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
        if last["code"] != "committed" or len(steps) != 1 and (
                last["directive"] not in ("save as", "append to")
                or any(details(s) or s["directive"] in LOCATION or s.get("operation") or s.get("job")
                       for s in steps[:-1])):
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
                                    "usable_matches", "totals_complete", "usable_counts", "omitted_counts", "hint", "verified_subset"}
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
    reduced = step.get("verified_subset") and tail and all(s["status"] == "ok" for s in tail)
    if tail and not reduced and (result["items"] or any(s["code"] != "dependency_failed" or s.keys() - STEP for s in tail)):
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
        payload = data(result, tail[-1] if reduced else step)
    if tail and not reduced:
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
            reduced = steps and steps[0].get("verified_subset") and tail and all(s["status"] == "ok" for s in tail)
            if (not steps or (steps[0]["status"], steps[0]["code"]) != (group["status"], group["code"])
                    or tail and not reduced and (group["rows"] or any(s["code"] != "dependency_failed" or s.keys() - STEP for s in tail))):
                return None
            failed = steps[0]
            warning = search_warning(failed, result["cwd"])
            if warning:
                # Coverage and verified counts already appear in issues.
                # Project only the rows here, without repeating absolute paths.
                steps = [dict({k: v for k, v in failed.items() if k in STEP}, status="ok")]
                if reduced:
                    steps.extend(tail)
            elif (group["status"] in ("failed", "denied") and not group["rows"]
                  and group["code"] in ("not_found", "not_a_tier", "not_a_file", "definition_not_found", "permission_denied",
                                        "python_source_required", "stale_revision")
                  and not failed.keys() - STEP - {"path", "message", "symbol", "exhausted", "hint"}):
                warning = {k: v for k, v in failed.items() if k not in STEP}
                if "path" in warning:
                    warning["path"] = relative(warning["path"], result["cwd"])
            else:
                return None
            if tail and not reduced:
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


# Tables and summaries


UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")
CONTROL = re.compile(r"(?m)^[ \t]*- (?:group|page|prefix|details|change|reuse|seen|ranges|repeats|rows|lines|step|same output as directive)(?=[ \t\r\n]|$)")
NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")


def safe(s):
    return isinstance(s, str) and s and s == s.strip() and not UNSAFE.search(s) and not CONTROL.match(s)


def cell(value):
    """Return one scalar, quoting strings that could be mistaken for other types."""
    if isinstance(value, Decimal) and value.is_finite():
        return str(value)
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
    if (len(keys) == 1 and len(rows) >= 4 and not keys[0].endswith(" (text)")
            and all(list(row) == keys and isinstance(row[keys[0]], str)
                    and NUMBER.fullmatch(row[keys[0]]) for row in rows)):
        return keys[0] + " (text)\n" + "\n".join(row[keys[0]] for row in rows)
    if any(k.endswith(" (text)") for k in keys):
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


CHANGE_VERBS = {"create": "Created", "remove": "Removed", "replace": "Replaced", "restore": "Restored"}
STATUS_LABELS = {"undo", "undone", "committed", "failed", "partial", "denied", "limited", "invalid",
                 "copied", "unpacked", "destroyed", "moved to rubbish", "restore id", "rubbish id",
                 *(v.lower() for v in CHANGE_VERBS.values())}


def fields(values):
    lines = []
    for key, value in values.items():
        if key.casefold() in STATUS_LABELS:
            return None
        text = cell(value)
        if not safe(key) or " - " in key or text is None:
            return None
        lines.append(f"{key} - {text}")
    return "\n".join(lines)


def column(rows):
    """An explicit get names the field. Keep the values and their types."""
    key, = rows[0]
    values = []
    for row in rows:
        if row.keys() != {key} or (value := cell(row[key])) is None:
            return None
        values.append(value)
    # The table's single type annotation is cheaper than repeated quotes.
    if len(values) >= 4 and all(v.startswith("'") and NUMBER.fullmatch(v[1:-1]) for v in values):
        return None
    return "\n".join(values)


def identifier_list(text, rows):
    """Use the shared-prefix notation for long columns of numbered IDs."""
    if len(rows) < 12 or len(rows[0]) != 1:
        return None
    key, = rows[0]
    first = rows[0][key]
    if not isinstance(first, str) or not (match := re.fullmatch(r"([A-Za-z][A-Za-z_.-]*)([0-9]+)", first)):
        return None
    stem, digits = match.groups()
    # Do not re-interpret a table, a numeric column or quoted text as IDs.
    values = text.split("\n")
    if len(values) != len(rows) or not all(
            len(v) == len(first) and v.startswith(stem) and v[len(stem):].isascii()
            and v[len(stem):].isdigit() and v == row.get(key) for v, row in zip(values, rows)):
        return None
    # Preserve every digit including zeros. Leave groups of three when
    # removing a shared leading digit saves another token on every line.
    prefix = stem
    trim = len(digits) % 3
    if trim and len(digits) > 3 and all(v.startswith(stem + digits[:trim]) for v in values):
        prefix += digits[:trim]
    return f"- prefix {prefix}\n" + "\n".join(v[len(prefix):] for v in values)


def compact_values(text, rows):
    """Shorten exact runs only. Never infer a range from just its endpoints."""
    if len(rows) < 8 or not rows[0]:
        return None
    key = next(iter(rows[0]))
    first = rows[0][key]
    if len(rows[0]) > 1:
        # Factor a repeated identifier prefix out of a plain table. Keep
        # every suffix digit (including leading zeros) and the column order.
        if (len(rows) < 16 or not isinstance(first, str) or not key.isidentifier()
                or not (match := re.fullmatch(r"([a-zA-Z]+)([0-9]+)", first))):
            return None
        prefix = match[1]
        header, _, body = text.partition("\n")
        lines = body.split("\n")
        if (header != "\t".join(rows[0]) or len(lines) != len(rows)
                or not all(isinstance(v := row.get(key), str) and v.startswith(prefix)
                           and v[len(prefix):].isascii() and v[len(prefix):].isdigit()
                           and line.startswith(v + "\t") for row, line in zip(rows, lines))):
            return None
        return f"- prefix {prefix} on {key}\n{header}\n" + "\n".join(line[len(prefix):] for line in lines)
    if type(first) in (int, Decimal):
        # Only homogeneous numeric columns, never strings or typed tables.
        if not all(type(row.get(key)) is type(first) and len(row) == 1 for row in rows):
            return None
        values = [str(row[key]) for row in rows]
        if "\n".join(values) != text:
            return None
        runs = []
        for value, group in groupby(values):
            count = sum(1 for _ in group)
            runs.append(value if count == 1 else f"{value}×{count}")
        if len(runs) + 6 < len(rows):
            shorter = preferred(text, "- repeats ×N\n" + "\n".join(runs))
            if shorter != text:
                return shorter
        return None
    if not isinstance(first, str) or not re.fullmatch(r"[a-zA-Z_][a-zA-Z_.-]*[0-9]{1,12}", first):
        return None
    values = text.split("\n")
    if len(values) != len(rows):
        return None
    pieces = []
    for value, row in zip(values, rows):
        match = re.fullmatch(r"([a-zA-Z_][a-zA-Z_.-]*)([0-9]{1,12})", value)
        if not match or ".." in value or len(row) != 1 or row.get(key) != value:
            return identifier_list(text, rows)
        pieces.append((match[1], len(match[2]), int(match[2])))
    spans = []
    start = 0
    for i in range(1, len(values) + 1):
        prefix, width, number = pieces[i - 1]
        if i < len(values) and pieces[i] == (prefix, width, number + 1):
            continue
        if i - start >= 5:
            spans.append(values[start] + ".." + values[i - 1])
        else:
            spans.extend(values[start:i])
        start = i
    simple = identifier_list(text, rows)
    if len(spans) < len(values):
        choice = preferred(simple or text, "- ranges inclusive\n" + "\n".join(spans))
        return choice if choice != text else None
    return simple


def capabilities(row):
    if set(row) != {"total", "engine", "allowed", "conditional", "denied", "writes", "tests",
                    "execution", "background", "max_jobs", "workspace", "runner", "aliases",
                    "foreground_seconds", "background_seconds", "query"}:
        return None
    return (
        "{total} directives, {engine} available in engine\n"
        "MCP - {allowed} allowed, {conditional} conditional, {denied} denied\n"
        "Workspace - {workspace}\nWrites {writes}, tests {tests} - {runner}\n"
        "Seconds - foreground {foreground_seconds}, background {background_seconds}\n"
        "Execution {execution}, background {background}, max jobs {max_jobs}, aliases {aliases}\n"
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
                         "step", "mcp", "executable", "reason", "message"}:
            return None
        lines = [f"{row['mcp'].capitalize()} - {row['name']}"]
        if len(rows) > 1 or row["step"] != 1 or row["group"] != 1:
            lines[0] = f"Group {row['group']} step {row['step']} ({row['link']}) - " + lines[0]
        if "reason" in row:
            lines.append(row["reason"])
        if "message" in row:
            lines.append(row["message"])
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


def literal_lines(raw):
    # Mark every continuation as data, including text resembling a page
    # cursor, a stream label or an MCP diagnostic. Keep raw bytes in full.
    return "| " + raw.replace("\n", "\n| ")


def test_summary(view):
    report, = view["items"]
    counts = ("tests", "passed", "failed", "errors", "skipped", "expected_failures", "unexpected_successes")
    if (set(report) - set(counts) - {"problems", "skips", "problems_omitted", "skips_omitted",
                                    "output", "output_truncated"}
            or not all(type(report[k]) is int for k in counts)):
        return None
    title = {"tests_failed": "Tests failed", "tests_passed": "Tests passed",
             "tests_skipped": "Tests skipped"}[view["code"]]
    lines = [f"{title} - {report['passed']}/{report['tests']} passed - {view['id']}"]
    for name in (*counts[2:], "problems_omitted", "skips_omitted"):
        if report.get(name):
            lines.append(name.replace("_", " ").capitalize() + " - " + str(report[name]))
    for item in report["problems"]:
        if set(item) != {"test", "status", "detail"} or not safe(item["test"]) or not safe(item["status"]):
            return None
        lines.extend((item["status"] + " - " + item["test"], literal_lines(item["detail"])))
    for item in report["skips"]:
        if set(item) != {"test", "reason"} or not safe(item["test"]):
            return None
        lines.extend(("Skipped - " + item["test"], literal_lines(item["reason"])))
    if report.get("output_truncated"):
        lines.append("Output truncated")
    if report.get("output"):
        lines.append(literal_lines(report["output"]))
    text = "\n".join(lines)
    if not UNSAFE.search(text.translate({9: None, 10: None, 13: None})):
        return text.encode()


# Remove terminal display controls only in the human view. Full receipts and
# byte reads still carry the exact ConPTY stream, including titles and colours.
VT = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[=>78])")


# ConPTY repaints the visible rows after a resize. Recognise only the
# cursor-hide, home, cleared rows, cursor-position sequence. Leave ordinary
# repeated log lines and blank lines alone.
REPAINT = re.compile(r"\x1b\[\??25l\x1b\[H((?:[^\x1b]*\x1b\[K\r?\n){2,})\x1b\[K\x1b\[\d+;\d+H")


def terminal_text(raw):
    parts = []
    end = 0
    for paint in REPAINT.finditer(raw):
        before = VT.sub("", raw[end:paint.start()])
        parts.append(before)
        redraw = VT.sub("", paint[1]).rstrip("\r\n")
        prior = before.rstrip("\r\n")
        if redraw and prior != redraw and not prior.endswith("\n" + redraw):
            parts.append(redraw + "\n")
        end = paint.end()
    parts.append(VT.sub("", raw[end:]))
    text = "".join(parts)
    return UNSAFE.sub(lambda m: m[0] if m[0] in "\r\n\t" else ascii(m[0])[1:-1], text)


def execution(view, result):
    if isinstance(view, str):
        # Check only the original stdout. The adapter may have added a real - page header.
        raw = result["items"][0].get("stdout", "")
        if UNSAFE.search(raw.translate({9: None, 10: None, 13: None})):
            return brick.encode(result["items"][0] | {"next": result.get("next")})
        if CONTROL.search(raw):
            page = "- page " + result["next"] + "\n" if result.get("next") else ""
            return (page + "stdout\n" + literal_lines(raw)).encode()
        return view.encode()
    if view.keys() - {"id", "state", "exit", "next", "error", "elapsed_ms", "sizes", "stdout", "stderr",
                      "stdout_binary_bytes", "stderr_binary_bytes", "stdout_encoding", "stderr_encoding",
                      "hint", "truncated", "pid", "input", "unsent_bytes", "terminal", "saved",
                      "save_error", "earlier_stderr", "previous"}:
        return None
    lines = [f"{view['id']} - {view['state']}"]
    if view.get("exit") is not None:
        lines[0] += f" - exit {view['exit']}"
    if view.get("error") and view["error"] != view["state"]:
        lines[0] += " - " + view["error"]
    if "pid" in view:
        lines[0] += f" - PID {view['pid']}"
    if view.get("terminal"):
        lines.append("Terminal - merged output")
    if view.get("input"):
        lines.append("Input - " + view["input"])
    if "unsent_bytes" in view:
        lines.append(f"Unsent - {view['unsent_bytes']} bytes")
    if "saved" in view:
        saved = view["saved"]
        lines.append(f"Saved - {saved['changed']} files")
        if saved.get("reversible"):
            lines.append("Undo - " + saved["change"])
    if "save_error" in view:
        lines.append("Save failed - " + view["save_error"])
    for entry in view.get("previous", []):
        status = entry["code"] if entry["exit"] is None else f"exit {entry['exit']}"
        lines.append(f"Previous - {status} - read log {entry['id']}")
    for entry in view.get("earlier_stderr", []):
        lines.append(f"Earlier stderr - {entry['bytes']} bytes - read log {entry['id']}")
    if "elapsed_ms" in view:
        lines.append(f"Elapsed - {view['elapsed_ms']} ms")
    if view.get("truncated"):
        lines.append("Output truncated")
    if "sizes" in view:
        lines.append("Bytes - " + arguments(view["sizes"]))
    for key in ("stdout", "stderr"):
        if key in view:
            raw = terminal_text(view[key]) if view.get("terminal") else view[key]
            if UNSAFE.search(raw.translate({9: None, 10: None, 13: None})):
                return None
            encoding = view.get(key + "_encoding")
            label = key + (f" ({encoding})" if encoding else "")
            if CONTROL.search(raw) or "\n" in raw.rstrip("\r\n") and "stdout" in view and "stderr" in view:
                lines.append(label + "\n" + literal_lines(raw))
            else:
                lines.append(label + " - " + raw)
        if key + "_binary_bytes" in view:
            lines.append(f"{key} - binary, {view[key + '_binary_bytes']} bytes")
    if view.get("hint"):
        lines.append(view["hint"])
    if view.get("next"):
        lines.insert(0, "- page " + view["next"])
    return "\n".join(lines).encode()


# Change and error diagnostics


def changed_paths(paths):
    """One action per path, sharing repeated labels without changing order."""
    if not paths or any(not safe(p) or " - " in p or action not in CHANGE_VERBS for p, action in paths):
        return None
    action = paths[0][1]
    if len(paths) >= 3 and all(a == action for _, a in paths):
        names = listing([p for p, _ in paths])
        if names:
            return f"{CHANGE_VERBS[action]} - {len(paths)} paths\n{names}"
    lines = [f"{len(paths)} paths changed"] if len(paths) > 1 else []
    lines.extend(f"{CHANGE_VERBS[a]} - {p}" for p, a in paths)
    return "\n".join(lines)


def destroyed_paths(result, view):
    """Permanent removals have no undo manifest. Account for every path, in order."""
    steps, rows = result["steps"], result["items"]
    if (len(steps) != 1 or steps[0]["directive"] not in ("destroy", "destroy tier")
            or view.get("details") != [{"step": steps[0]["step"], "reversible": False}]
            or not rows or any(row.keys() != {"path"} for row in rows)):
        return None
    names = [relative(row["path"], result["cwd"]) for row in rows]
    if not all(map(safe, names)):
        return None
    total, offset = result["total_rows"], result["offset"]
    if total == len(names) == 1:
        return ("Destroyed - " + names[0]).encode()
    body = listing(names)
    if not body:
        return None
    more = result["next"]
    header = f"- page {more} {total}\n" if more else ""
    header += f"Destroyed - {total} paths"
    if offset or more:
        header += f" (showing {offset + 1}-{offset + len(names)})"
    header += "\n"
    return PanelText((header + body).encode(), header + "\n".join(names))


def rubbish_receipts(receipts, directive, cwd):
    """Keep the original target and restore ID together, outside the internal manifest."""
    deleting = directive in ("delete", "delete tier")
    if not receipts or (not deleting and directive not in ("restore id", "restore last deletion")):
        return None
    label = "Moved to rubbish" if deleting else "Restored"
    lines = []
    for row in receipts:
        if row.keys() != {"path", "id"} or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", row["id"]):
            return None
        name = relative(row["path"], cwd)
        if not safe(name) or " - " in name:
            return None
        if len(receipts) == 1:
            id_label = "Restore ID" if deleting else "Rubbish ID"
            return [f"{label} - {name}", f"{id_label} - {row['id']}"]
        lines.append(f"{name} - {row['id']}")
    return [f"{label} - {len(lines)} items", "Path - Rubbish ID", *lines]


def format_edit(view, result, destination=None):
    cwd, directive = result["cwd"], result["steps"][-1]["directive"]
    if (view.get("reversible") is not True or not view.get("change")
            or view.keys() - {"id", "change", "changed", "reversible", "undone", "paths", "differences",
                              "syntax", "next", "total", "rubbish"}):
        return None
    paths = view.get("paths", ())
    start = result.get("offset", 0)
    stop = start + len(paths)
    more = result.get("next")
    if (not paths or stop > view["changed"] or bool(more) != (stop < view["changed"])
            or result["complete"] == bool(more) or result.get("total_rows", view["changed"]) != view["changed"]
            or any(not safe(p) or " - " in p for p, _, _ in paths)):
        return None
    # A session undo alias also identifies the receipt. Keep both IDs for
    # canonical changes that weren't assigned an alias by the connector.
    lines = [] if view["change"].startswith("c") else ["Committed - " + view["id"]]
    if more:
        lines.insert(0, f'- page {more} {view["changed"]}')
    if view.get("undone"):
        lines.append("Undone - " + view["undone"])
    if "rubbish" in view:
        receipts = rubbish_receipts(view["rubbish"], directive, cwd)
        if not receipts or view.keys() & {"undone", "differences", "syntax"}:
            return None
        if not start:
            lines.extend(receipts)
        # The full internal transfer remains available via show change.
        # Keep the actual per-page paths whenever a cursor was issued.
        if not start and not more:
            lines.append("Undo - " + view["change"])
            return "\n".join(lines).encode()
    root = paths[0][0]
    if (not start and not more and directive in ("copy tier", "unpack", "copy") and len(paths) > 1
            and all(action == "create" for _, action, _ in paths)):
        if not all(path.startswith(root + "/") for path, _, _ in paths[1:]):
            root = root.rpartition("/")[0]
            if not root or not all(path.startswith(root + "/") for path, _, _ in paths):
                root = None
    else:
        root = None
    if root and safe(root):
        operation = "Unpacked" if directive == "unpack" else "Copied"
        lines.append(f"{operation} - {root}/ ({len(paths)} paths)")
    else:
        changes = changed_paths([(p, action) for p, action, _ in paths])
        if not changes:
            return None
        lines.append(changes)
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
    plain = "\n".join(lines)
    # A single explicit destination is already in the call. Never infer
    # names for wildcard expansion, directory targets or redirected writes.
    if (destination and len(lines) == 2 and not start and not more
            and lines[1].startswith("Undo - ") and "rubbish" not in view):
        for verb in ("Created", "Replaced", "Removed", "Unpacked", "Copied"):
            prefix = verb + " - " + destination
            if lines[0] == prefix or (destination == root and
                    lines[0] == f"{prefix}/ ({len(paths)} paths)"):
                count = f" ({len(paths)} paths)" if root else ""
                return PanelText(f"{verb}{count}\n{lines[1]}".encode(), plain)
    return plain.encode()


def format_issue(info):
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
    for key in ("line", "column", "field", "symbol"):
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
    if info.get("omitted") and "id" in info:
        lines.append("show skipped files for " + info["id"])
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


def format_failure(result, view):
    if "pending_changes" in result or result.get("receipt_error"):
        return None
    if view is result:
        if result["steps"] or result["items"] or result.get("next") or result.keys() - ENVELOPE - {"message"}:
            return None
    elif view.keys() - {"status", "error", "code", "id", "step", "path", "message", "line", "column", "field",
                        "available", "hint", "exhausted", "skipped_steps"}:
        return None
    if "path" in view:
        view = dict(view, path=relative(view["path"], result["cwd"]) or ".")
    answer = format_issue(view)
    return answer.encode() if answer else None


def format_syntax(result):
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
        lines.insert(0, f"- page {result['next']} {result['total_rows']}")
    return "\n".join(lines).encode()


# Response layout and paging
# Only the adapter creates control headers. All file and table content is data.
# A None result asks the transport to use the existing JSON projection.


SOURCE = {"read", "read definition", "read class", "read method"}


PIECES = re.compile(r"[_. /]?[A-Z]?[a-z]+|[_. /]?[A-Z]+|[0-9]{1,3}|[^\W\d_a-zA-Z]+|"
                    r"[^\w\s]+|_+|[ \t]*\n+|[ \t]+|\d+")


def cost(text):
    """Estimate code and structured text without loading a model vocabulary."""
    total = 0
    for match in PIECES.finditer(text):
        token = match[0]
        n = len(token)
        if not token.isascii():
            total += max(1, (len(token.encode()) + 3) // 4)
        elif token.isspace():
            total += int(n > 1 or token != " " or text[match.end():match.end()+1].isdigit())
        elif token[-1].isalpha():
            total += 1 + (n - 1) // 9
        elif token.isdigit():
            total += 1
        else:
            total += (n + 1) // 2
    return total


def preferred(original, candidate, minimum=4):
    """Keep the simpler format for close calls."""
    saving = cost(original) - cost(candidate)
    return candidate if saving >= minimum else original


class Projections(dict):
    """Only explicit, parser-confirmed hints for this call, never input bodies."""

    def __init__(self, steps):
        super().__init__()
        self.columns = {}
        self.paths = {}
        self.byte_ranges = {}
        for i, step in enumerate(steps, 1):
            name, args = step.name, step.args
            if name == "get":
                self[i] = args["field"]
            elif name in ("keep", "highest", "lowest") and args.get("fields"):
                self.columns[i] = list(args["fields"])
            elif name in ("summarize", "summarize by") and args.get("metrics"):
                metrics = args["metrics"]
                if all(re.fullmatch(r"count|(?:total|minimum|maximum|average) \w+", m) for m in metrics):
                    group = [args["group"]] if "group" in args else []
                    self.columns[i] = group + [m.replace(" ", "_") for m in metrics]
            path = args.get("destination" if name in ("copy", "copy tier", "pack", "unpack") else "path")
            if isinstance(path, str) and safe(path) and not args.get("wildcard"):
                self.paths[i] = path
            if name == "read" and "byte" in args and "end" in args:
                self.byte_ranges[i] = args["byte"], args["end"]


def projected_text(text, result, hints):
    """Only elide data implied by this exact directive, on a complete reply."""
    if (not isinstance(hints, Projections) or result.get("offset", 0)
            or not result.get("complete") or result.get("next") or not result["items"]):
        return None
    last = result["steps"][-1]
    i = last["step"]
    rows = result["items"]
    heading, sep, body = text.partition("\n")
    if not sep:
        return None
    columns = hints.columns.get(i)
    if (columns and len(columns) >= 2 and columns == list(rows[0])
            and heading == "\t".join(columns) and all(k.isidentifier() for k in columns)
            and not CONTROL.search(body) and len(heading) > 10):
        # The regular table renderer already checked row order, quoting and
        # cell types. A prefix or repeat marker must never be reinterpreted.
        return "- rows\n" + body
    if result["schema"] == "bytes.v1" and len(rows) == 1 and i in hints.byte_ranges:
        start, end = hints.byte_ranges[i]
        if heading == f"base64 {start}-{end}" and body == rows[0].get("base64"):
            return "base64\n" + body
    if i in hints.paths and (result["schema"] == "line.v1" or last["directive"] in SOURCE):
        path = hints.paths[i]
        span = heading.removeprefix(path + " ")
        if span != heading and re.fullmatch(r"\d+-\d+", span) and len(path) > 8:
            return "- lines " + span + "\n" + body
    return None


class PagePlan:
    """Fit a rendered prefix inside the engine's already bounded raw page."""
    def __init__(self, ctx, reuse, steps):
        self.ctx = ctx
        self.enabled = reuse
        self.reuse = None
        # A projected object can expose keys other than the one selected.
        # Only omit a header when the parser confirms that exact field.
        if len(steps) == 1 and steps[0].name == "read next page of":
            cursor = ctx.cursors.get(steps[0].args.get("target"))
            self.fields = cursor.get("get_fields") if cursor else None
        else:
            self.fields = Projections(steps)

    def row_limit(self, data, start, default):
        # Only automatic, explicit scalar projections may use a denser page.
        # Keep the engine byte ceiling, renderer budget and ordinary record cap.
        if (not self.fields or default != 200 or data["schema"] != "record.v1"
                or data["status"] != "ok" or "groups" in data or len(data["items"]) <= start + default):
            return default
        last = data["steps"][-1]
        field = self.fields.get(last["step"])
        if last["directive"] != "get" or field is None:
            return default
        rows = data["items"][start:start + 512]
        if all(isinstance(row, dict) and len(row) == 1
               and type(row.get(field)) in (int, str, bool, float, Decimal) for row in rows):
            return len(rows)
        return default

    def __call__(self, data, start, stop, saved, raw_size):
        rows = data["items"]
        schema = data["schema"]
        if self.enabled and saved:
            previous = rows[start - 1] if start and schema in ("match.v1", "collection.v1") else None
            self.reuse = self.ctx.inspections, saved, previous, {}
        if (stop <= start + 1 or data["status"] != "ok"
                or any(s.get("change") for s in data["steps"])):
            return stop
        steps = data["steps"]
        source = (schema == "line.v1" or schema == "record.v1" and sliced(steps)
                  and steps[0]["directive"] in SOURCE and "numbered" in steps[0])
        budget = 12000 if source or schema in ("collection.v1", "context.v1") else 6000
        # Avoid projecting and rendering small pages twice. The engine has
        # already measured the raw rows and enforced its hard page limits.
        if raw_size <= budget // 2:
            return stop

        def preview(end):
            self.ctx.tick()
            more = end < len(rows)
            page = dict(data, items=rows[start:end], offset=start, total_rows=len(rows),
                        rows=end-start, next="R12345678" if more else None, complete=not more,
                        reason="page_limit" if more else None)
            view = page if "groups" in page else project(page)
            return render(page, view, self.reuse, fields=self.fields) or brick.encode(view)

        try:
            page = preview(stop)
            used = len(page)
            # Avoid a final continuation when its header, call and envelope
            # would outweigh a small overrun of the soft target.
            if used <= budget or stop == len(rows) and used <= budget + 128:
                return stop
            # A verbose but token-light final page can save a round trip.
            # Keep dense data on the normal byte budget and cap the overrun.
            if stop == len(rows) and used <= budget * 2 and cost(page.decode()) <= budget // 3:
                return stop
            lo, hi = start + 1, stop
            # Probe proportionally first, then refine a bounded interval.
            probe = min(hi-1, max(lo, start + (stop-start) * budget // used))
            for _ in range(6):
                if hi <= lo + 1:
                    break
                if len(preview(probe)) <= budget:
                    lo = probe
                else:
                    hi = probe
                probe = (lo + hi) // 2
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            return stop

        # Prefer a natural break near the end. Keep overlapping search
        # windows together when possible, retaining all original match rows.
        ends = {g["offset"] + g["rows"] for g in data.get("groups", ())}
        for end in range(lo, max(start, lo - max(1, (lo-start)//6)), -1):
            if end in ends:
                return end
            left, right = rows[end-1], rows[end]
            if schema in ("context.v1", "match.v1", "symbol.v1", "path.v1"):
                if left.get("path") != right.get("path"):
                    return end
                if schema == "match.v1" and (
                        left["line"] + len(left["after"]) < right["line"] - len(right["before"])):
                    return end
                if schema == "context.v1" and right["line"] > left["line"] + 1:
                    return end
        return lo


def directory(paths):
    """Exact shared directory, without normalizing case, separators or dot segments."""
    if len(paths) < 2 or not all(map(safe, paths)):
        return ""
    prefix = os.path.commonprefix(paths).rpartition("/")
    return prefix[0] + prefix[1]


def listing(paths):
    if not all(map(safe, paths)):
        return None
    plain = "\n".join(paths)
    prefix = directory(paths)
    if prefix:
        names = [p[len(prefix):] for p in paths]
        if all(map(safe, names)):
            short = f"- prefix {prefix}\n" + "\n".join(names)
            if cost(short) < cost(plain):
                return short
    return plain if not plain.startswith(("{", "[")) else None


def shared_span(rows, title, minimum):
    """Factor a repeated column or match width without inferring it from the query."""
    if len(rows) < minimum:
        return None, False
    width = rows[0]["end_column"] - rows[0]["column"]
    if any(r["end_column"] - r["column"] != width for r in rows):
        return None, False
    column = rows[0]["column"]
    fixed = all(r["column"] == column for r in rows)
    form = f"lines at column {column}" if fixed else "line:column"
    return f"{title} {form} width {width}", fixed


def locations(rows, cwd):
    output = []
    header, fixed = shared_span(rows, "Locations", 16)
    short = [header] if header else []
    for path, group in groupby(rows, key=lambda r: r["path"]):
        label = relative(path, cwd)
        if not safe(label):
            return None
        entries = list(group)
        spans = [f'{r["line"]}:{r["column"]}-{r["end_column"]}' for r in entries]
        if header:
            short.append(label + "\t" + " ".join(
                str(r["line"]) if fixed else f'{r["line"]}:{r["column"]}' for r in entries
            ))
        if len(spans) == 1:
            output.append(f"{label} - {spans[0]}")
        else:
            output.extend([label, *spans])
    plain = "\n".join(output)
    return preferred(plain, "\n".join(short)) if header else plain


def path_table(view):
    """Factor a path column without losing other columns, types or page metadata."""
    keys = view.get("columns", ())
    if "rows" not in view or "path" not in keys:
        return None
    index = keys.index("path")
    paths = [row[index] for row in view["rows"]]
    prefix = directory(paths)
    if not prefix:
        return None
    rows = [row[:index] + [row[index][len(prefix):]] + row[index + 1:] for row in view["rows"]]
    return {"path_prefix": prefix, **view, "rows": rows}


def shared_fields(view):
    """Factor constant metadata out of uniform records, preserving column order."""
    keys, rows = view.get("columns", ()), view.get("rows", ())
    if len(rows) < 4 or len(keys) < 2:
        return None
    # Compare wire values so false, zero, 0.0 and "0" never collapse into one.
    fixed = {}
    for i, (key, cell) in enumerate(zip(keys, rows[0])):
        if key == "path":
            continue
        encoded = brick.encode(cell)
        if len(encoded) >= 8 and all(brick.encode(r[i]) == encoded for r in rows[1:]):
            fixed[key] = cell
    if not fixed or len(fixed) == len(keys):
        return None
    return dict(view, common=fixed, field_order=keys, columns=[k for k in keys if k not in fixed],
                rows=[[v for k, v in zip(keys, row) if k not in fixed] for row in rows])


def lines(rows, step):
    path = step.get("path") or rows[0]["name"]
    first = rows[0]["line"]
    if not safe(path) or not all(
        set(r) == {"line", "name", "text"} and r["line"] == first + i and r["name"] == rows[0]["name"]
        and not CONTROL.search(r["text"]) and not UNSAFE.search(r["text"].replace("\t", ""))
        for i, r in enumerate(rows)
    ):
        return None
    body = "\n".join(f'{r["line"]} - {r["text"]}' if step.get("numbered") else r["text"] for r in rows)
    return f'{path} {first}-{first + len(rows) - 1}\n{body}'


def matches(rows, cwd, seen=None):
    """Merge overlapping windows per file, retaining every match span."""
    header, fixed = shared_span(rows, "Matches", 8)
    output = [header] if header else []
    for path, group in groupby(rows, key=lambda r: r["path"]):
        label = relative(path, cwd)
        if not safe(label):
            return None
        output.append(label)
        window, hits = {}, {}
        for row in group:
            n = row["line"]
            if n in hits and hits[n] == "":
                return None
            if header:
                hit = "" if fixed else f':{row["column"]}'
            else:
                hit = f':{row["column"]}-{row["end_column"]}'
            hits[n] = hits[n] + "," + hit[1:] if n in hits else hit
            for i, text in enumerate([*row["before"], row["text"], *row["after"]], n - len(row["before"])):
                if window.setdefault(i, text) != text or CONTROL.search(text) or UNSAFE.search(text.replace("\t", "")):
                    return None
        for n, text in sorted(window.items()):
            if seen and (path, n) in seen:
                text = "- seen"
            output.append(f"{n}{hits[n]} - {text}" if n in hits else f"{n} {text}")
    return "\n".join(output)


def symbols(rows, cwd, name):
    output = []
    positions = []
    for path, group in groupby(rows, key=lambda r: r["path"]):
        label = relative(path, cwd)
        if not safe(label):
            return None
        output.append(label)
        for r in group:
            if not safe(r["name"]) or r.keys() - {"path", "line", "end_line", "byte_column", "name", "kind", "caller"}:
                return None
            pos = str(r["line"])
            if r.get("end_line", r["line"]) != r["line"]:
                pos += "-" + str(r["end_line"])
            if "byte_column" in r:
                pos += ":" + str(r["byte_column"])
            positions.append(pos)
            caller = f' in {r["caller"]}' if "caller" in r else ""
            output.append(f'{pos} {r["kind"]} {r["name"]}{caller}')
    if name in ("find callers of", "find references to", "find definition"):
        output.insert(0, "Lexical")
    plain = "\n".join(output)
    if len(rows) < 5 or not all(r.keys() == rows[0].keys() for r in rows):
        return plain
    columns = "line[-end]" + (":byte" if "byte_column" in rows[0] else "")
    common = rows[0]["name"]
    if name in ("find callers of", "find references to") and all(r["name"] == common for r in rows):
        calls = name == "find callers of"
        field = "caller" if calls else "kind"
        if any(not safe(r.get(field)) or (calls and r["kind"] != "call") for r in rows):
            return plain
        title = "calls to" if calls else "references to"
        out = [f"Lexical {title} {common} ({columns})"]
        for path, group in groupby(zip(rows, positions), key=lambda pair: pair[0]["path"]):
            out.append(relative(path, cwd))
            for label, items in groupby(group, key=lambda pair: pair[0][field]):
                out.append(label + "\t" + " ".join(pos for _, pos in items))
        return preferred(plain, "\n".join(out))
    if name not in ("show outline of", "show dependencies of", "search") or "caller" in rows[0]:
        return plain
    out = [f"Symbols ({columns} name)"]
    for (path, kind), group in groupby(zip(rows, positions), key=lambda p: (p[0]["path"], p[0]["kind"])):
        out.append(relative(path, cwd) + "\t" + kind)
        out.extend(pos + " " + row["name"] for row, pos in group)
    return preferred(plain, "\n".join(out))


def metadata(view):
    """Share exact date and revision components without rounding their values."""
    columns, rows = view.get("columns", ()), view.get("rows", ())
    if len(rows) < 6:
        return None
    affixes = {}
    for i, name in enumerate(columns):
        if name not in ("revision", "modified", "created", "timestamp"):
            continue
        values = [r[i] for r in rows]
        if not all(map(safe, values)) or len(set(values)) == 1:
            continue
        prefix = os.path.commonprefix(values)
        suffix = os.path.commonprefix([v[len(prefix):][::-1] for v in values])[::-1]
        if len(prefix) + len(suffix) >= 8:
            affixes[name] = [prefix, suffix]
    if not affixes:
        return None
    shortened = [list(row) for row in rows]
    for name, (prefix, suffix) in affixes.items():
        i = columns.index(name)
        for row in shortened:
            row[i] = row[i].removeprefix(prefix).removesuffix(suffix)
    return dict(view, affixes=affixes, rows=shortened)


def line_runs(numbers):
    """Group consecutive lines without treating gaps as delivered."""
    last = None
    for number in numbers:
        if last is None or number != last + 1:
            if last is not None:
                yield first, last
            first = number
        last = number
    if last is not None:
        yield first, last


def ranges(numbers):
    return ",".join(str(a) if a == b else f"{a}-{b}" for a, b in line_runs(numbers))


def sites(rows, cwd, trace, step=None, sources=None, seen=None):
    def location(r):
        # A continued call is one display unit, even when its first line
        # is known. Always show explicit matches in a self-contained trace.
        role = r["role"] if trace else "match"
        if not r.get("continuation"):
            if seen and (r["path"], r["line"]) in seen:
                return role, "- seen"
            if sources and (not trace or role in ("context", "related")):
                source = sources.get((r["path"], r["line"], r["text"]))
                if source:
                    return role, f"group {source} lines"
        return role, None

    out = ["Lexical excerpts (* match, > caller, + related)" if trace else "Lexical matches"]
    if step:
        matches, files = step["matches"], step["scanned"]
        out[0] += f" ({matches} matching line" + ("" if matches == 1 else "s")
        out[0] += f", {files} file" + ("" if files == 1 else "s") + " scanned)"
    if not trace and any(r.get("continuation") for r in rows):
        out[0] += " (+ continuation)"
    for path, file in groupby(rows, key=lambda r: r["path"]):
        label = relative(path, cwd)
        if not safe(label):
            return None
        out.append(label)
        for owner, block in groupby(file, key=lambda r: r["owner"]):
            if not safe(owner):
                return None
            out.append(owner)
            for (role, reference), group in groupby(block, key=location):
                mark = {"match": "*", "context": "", "caller": ">", "related": "+"}[role] if trace else ""
                if reference:
                    out.append(f"{mark}{reference} " + ranges(r["line"] for r in group))
                    continue
                for r in group:
                    if UNSAFE.search(r["text"].replace("\t", "")):
                        return None
                    out.append(f'{mark}{r["line"]} - {r["text"]}')
                    for line, text in enumerate(r.get("continuation", ()), r["line"] + 1):
                        if UNSAFE.search(text.replace("\t", "")):
                            return None
                        out.append(f"+{line} - {text}")
    return "\n".join(out)


def context_rows(rows, cwd, code):
    out = [] if code == "signatures" else ["Lexical"]
    for (path, notes), group in groupby(rows, key=lambda r: (r["path"], "note" in r)):
        label = relative(path, cwd)
        if not safe(label):
            return None
        if notes:
            out.append(label)
            notes_out = []
            for row in group:
                if not safe(row["note"]):
                    return None
                notes_out.append(f'{row["line"]} {row["note"]}')
            if code == "signatures" and len(notes_out) >= 5:
                grouped = []
                def owner(line):
                    name = line.split(" ", 1)[1].partition("(")[0]
                    return name.rpartition(".")[0] + "." if "." in name and " " not in name else ""
                for prefix, chunk in groupby(notes_out, key=owner):
                    entries = list(chunk)
                    if prefix and len(entries) >= 4:
                        grouped.append("Members of " + prefix[:-1])
                        grouped.extend(line.replace(" " + prefix, " ", 1) for line in entries)
                        grouped.append("End members")
                    else:
                        grouped.extend(entries)
                out.append(preferred("\n".join(notes_out), "\n".join(grouped)))
            else:
                out.extend(notes_out)
        else:
            previous = None
            for row in group:
                if CONTROL.search(row["text"]) or UNSAFE.search(row["text"].replace("\t", "")):
                    return None
                if previous is None or previous + 1 != row["line"]:
                    header = len(out)
                    first = row["line"]
                    out.append("")
                previous = row["line"]
                out[header] = f"{label} {first}-{previous}"
                out.append(row["text"])
    return "\n".join(out)


def help_text(rows, code):
    if code == "examples":
        return "\n".join(r["example"] for r in rows)
    if code == "catalogue" and rows:
        # Keep each ID explicit when more than one provider is present.
        prefix = rows[0]["id"].partition(".")[0]
        shared = all(r["id"] == prefix + "." + r["name"].replace(" ", "_") for r in rows)
        fields = {"id", "name", "effect", "returns", "category", "available", "aliases"}
        header = "name\teffect\treturns\tcategory\tavailable\taliases"
        if "mcp" in rows[0]:
            fields.add("mcp")
            header += "\tmcp\treason"
        lines = [f"IDs - {prefix}.name_with_underscores", header] if shared else ["id\t" + header]
        for row in rows:
            if set(row) - {"reason"} != fields or not safe(row["id"]):
                return None
            values = [row[k] for k in ("name", "effect", "returns", "category")]
            if not shared:
                values.insert(0, row["id"])
            policy = [row["mcp"], row.get("reason", "-")] if "mcp" in fields else []
            if not all(map(safe, [prefix, *values, *row["aliases"], *policy])):
                return None
            lines.append("\t".join([*values, str(row["available"]), brick.encode(row["aliases"]).decode(), *policy]))
        return "\n".join(lines)
    if code == "help" and len(rows) == 1 and "usages" in rows[0]:
        return help_entry(rows[0], False)
    return None


def partial_text(result, warning):
    header = format_issue(warning)
    if not header:
        return None
    lines = [header]
    if warning.get("next"):
        lines.insert(0, f"- page {warning['next']} {warning['total']}")
    if "offset" in warning:
        lines.append(f"Rows - offset {warning['offset']} of {warning['total']}")
    if result["items"]:
        view = warning["data"]
        data = body(result, view)
        if data and not CONTROL.search(data):
            lines.append(data)
        else:
            lines.append(brick.encode(view).decode())
    return "\n".join(lines).encode()


def problem_batch(result, answers, parts):
    """Render every issue, including failures outside the current page."""
    issues = {item["group"]: item for item in answers["issues"]}
    groups = {group["group"]: (group, branch, view)
              for group, (branch, view) in zip(answers["groups"], parts, strict=True)}
    blocks = [f"{answers['status'].capitalize()} - {answers['code']} - {answers['id']}"]
    if answers.get("next"):
        blocks.insert(0, f"- page {answers['next']} {answers['total']}")
    elif answers["pages_complete"]:
        blocks.append(f"Rows returned - {answers['total']} (all pages)")
    for number in sorted(groups.keys() | issues.keys()):
        label = f"- group {number}"
        if number in groups:
            group, branch, view = groups[number]
            if result.get("offset") or answers.get("next"):
                label += f" {group['offset']} {group['total']}"
        blocks.append(label)
        if number in issues:
            info = format_issue(issues[number])
            if not info:
                return None
            blocks.append(info)
            if number not in groups or not branch["items"]:
                continue
        data = render(branch, view) or brick.encode(view)
        if any(line.startswith((b"- group", b"- page")) for line in data.splitlines()):
            data = brick.encode(view)
        blocks.append(data.decode())
    return "\n".join(blocks).encode()


def redundant_detail(info, steps):
    """A successful pipeline already confirms these intermediate steps."""
    source = steps[info["step"] - steps[0]["step"]]
    if source is steps[-1] or source["status"] != "ok":
        return False
    fields = info.keys() - {"step"}
    if fields == {"value"}:
        return source["directive"] == "remember as" and source["code"] == "remembered"
    if fields == {"unpacked_bytes"}:
        return source["directive"] == "verify" and source["code"] == "verified"
    if fields == {"checked", "failures", "resolution"}:
        return (source["directive"] == "check syntax" and info["resolution"] == "syntax"
                and info["checked"] == 1 and info["failures"] == 0)
    if fields == {"kind", "equal", "differences"}:
        return source["directive"] == "compare" and info["equal"] is True and info["differences"] == 0
    return fields == {"demand"}


def detail_text(details):
    """Only summarise recognised annotations. Preserve everything else verbatim."""
    lines = []
    for info in details:
        if info.keys() == {"step", "value"} and safe(info["value"]):
            lines.append("Saved " + info["value"])
            continue
        window = info.get("snapshot")
        if (isinstance(window, dict) and info.keys() == {"step", "snapshot"}
                and window.keys() == {"first_byte", "bytes", "lines", "pending_bytes", "line_numbers"}
                and window["line_numbers"] == "snapshot"):
            lines.append("Snapshot - {lines} lines, {bytes} bytes from {first_byte}, "
                         "{pending_bytes} pending".format_map(window))
            continue
        if info.keys() == {"step", "unpacked_bytes"}:
            lines.append(f"Unpacked - {info['unpacked_bytes']} bytes")
            continue
        if info.keys() == {"step", "checked", "failures", "resolution"} and info["resolution"] == "syntax":
            lines.append("Syntax - {checked} checked, {failures} failed".format_map(info))
            continue
        if (info.keys() == {"step", "kind", "equal", "differences"} and info["equal"] is True
                and info["differences"] == 0 and info["kind"] == "files"):
            lines.append("Files identical")
            continue
        words = []
        if info.get("scope") == "text_files":
            words.append(f"text files, {info['excluded_count']} excluded")
        if "totals_complete" in info:
            words.append("complete totals" if info["totals_complete"] else "incomplete totals")
        if info.get("exhausted") is False:
            words.append("more input possible")
        for key in ("demand", "deferred", "bare_calls", "digest", "top"):
            if key in info:
                words.append(f"{key} {info[key]}")
        if not words or info.keys() - {"step", "scope", "totals_complete", "excluded_count", "exhausted",
                                      "demand", "deferred", "bare_calls", "digest", "top"}:
            return brick.encode(details).decode()
        lines.append(f"Step {info['step']} - " + ", ".join(words))
    return "\n- details ".join(lines)


def listing_metadata(rows, cwd):
    # Each basename is implicit in the relative path. Revisions stay available
    # in full and in explicit projections (keep revision, etc.).
    expected = {"path", "name", "kind", "depth", "size", "modified", "hidden", "revision"}
    if any(set(r) != expected or r["path"].rsplit("/", 1)[-1] != r["name"] for r in rows):
        return None
    return table([dict(path=relative(r["path"], cwd), kind=r["kind"], depth=r["depth"], size=r["size"],
                       modified=r["modified"], hidden=r["hidden"]) for r in rows])


def operations(rows):
    if any("dropped" in row for row in rows):
        # Runner jobs retain their J identifiers and separate stream counts.
        # Show both job types together without borrowing one job's timing.
        items = []
        for row in rows:
            counts = row.get("sizes", {})
            items.append(dict(id=row["id"], pid=row["pid"], state=row["state"], exit=row["exit"],
                              input=row.get("input", "closed"), stdout_bytes=counts.get("stdout", row.get("stdout_bytes")),
                              stderr_bytes=counts.get("stderr", row.get("stderr_bytes")),
                              truncated=row.get("truncated", any(row.get("dropped", {}).values())),
                              unsent=row.get("unsent_bytes", 0), name=row.get("name", "")))
        return table(items)
    required = {"id", "state", "exit", "sizes", "elapsed_ms", "truncated"}
    optional = [k for k in ("pid", "input", "terminal", "unsent_bytes") if any(k in row for row in rows)]
    if any(not required <= row.keys() or row.keys() - required - set(optional)
           or set(row["sizes"]) != {"stdout", "stderr"} for row in rows):
        return None
    return table([dict(id=r["id"], state=r["state"], exit=r["exit"], ms=r["elapsed_ms"],
                       stdout_bytes=r["sizes"]["stdout"], stderr_bytes=r["sizes"]["stderr"],
                       truncated=r["truncated"], **{k: r.get(k) for k in optional}) for r in rows])


def body(result, view, selections=None):
    rows, steps, cwd = result["items"], result["steps"], result["cwd"]
    last = steps[-1]
    name = last["directive"]
    if last["code"] == "not_modified":
        return "Unchanged"
    if last["code"] == "differences":
        if len(rows) == 1 and rows[0].get("diff") and safe(rows[0]["path"]):
            row = rows[0]
            if CONTROL.search(row["diff"]):
                return None
            return (f'{row["path"]} starts {row["previous_line"]} -> {row["line"]}\n'
                    + row["diff"].split("\n", 2)[2])
        if all(set(r) == {"state", "row"} and "path" in r["row"] for r in rows):
            changes = []
            for state, group in groupby(rows, key=lambda r: r["state"]):
                items = [r["row"] for r in group]
                if all(set(r) == {"path", "line", "note"} for r in items):
                    data = context_rows(items, cwd, "signatures")
                elif all(set(r) == {"path", "line", "column", "end_column"} for r in items):
                    data = locations(items, cwd)
                elif all(set(r) == {"path"} for r in items):
                    data = listing([relative(r["path"], cwd) for r in items])
                else:
                    return None
                if not data or any(line.startswith("- change") for line in data.splitlines()):
                    return None
                changes.append(f"- change {state}\n" + data)
            return "\n".join(changes)
        return None
    if last["code"] == "relocated":
        return None
    if rows and result["schema"] == "context.v1":
        if last["code"] in ("trace", "sites"):
            return sites(rows, cwd, last["code"] == "trace", last)
        text = context_rows(rows, cwd, last["code"])
        if text and last["code"] == "behavior" and all(
                r["path"] == rows[0]["path"] and "text" in r for r in rows):
            numbered = "\n".join(["Lexical", relative(rows[0]["path"], cwd),
                                  *(f'{r["line"]} - {r["text"]}' for r in rows)])
            return min((text, numbered), key=cost)
        return text
    if rows and steps[0]["directive"] == "list directives" and sliced(steps):
        return help_text(rows, "catalogue")
    if result["schema"] == "schema.v1" and rows:
        if name == "help" and last["code"] == "capabilities":
            return capabilities(rows[0])
        if name == "show requirements for" and len(rows) == 1 and "usages" in rows[0]:
            return help_entry(rows[0], True)
        if name in ("help", "list directives"):
            return help_text(rows, last["code"])
    if name in ("check directive", "explain") and rows and result["schema"] == "step.v1":
        return validation(rows, name == "explain")
    if name == "show skipped files for":
        if not rows:
            return "No skipped files"
        return table([dict(r, path=relative(r["path"], cwd)) for r in rows])
    if name == "session operations" and rows:
        return operations(rows)
    if last["code"] == "log" and name in ("read log", "read its log", "follow log"):
        if not rows:
            return "No new output" if name == "follow log" else "No output"
        if last.get("terminal") and all(set(r) == {"stream", "text"} for r in rows):
            return "Terminal\n" + literal_lines(terminal_text("\n".join(r["text"] for r in rows)))
    if (last["code"] == "detached" and len(rows) == 1 and set(rows[0]) == {"name", "state", "pid"}
            and safe(rows[0]["name"])):
        return f"Detached - {rows[0]['name']} - PID {rows[0]['pid']}"
    if name == "hash" and "items" in view:
        return table(view["items"])
    if name == "show change" and last["code"] == "manifest" and rows:
        # 'paths only' selects the stored manifest. Digests, source names
        # and revision stamps stay available in the structured replies.
        return changed_paths([(relative(r["path"], cwd), r["action"]) for r in rows])
    if name == "summarize" and len(rows) == 1 and len(rows[0]) > 1:
        return table(rows)
    if (name == "summarize by" and len(steps) == 2 and rows
            and steps[0]["directive"] in ("search", "find references to", "find callers of")
            and all(set(r) == {"path", "count"} for r in rows)):
        return table([dict(path=relative(r["path"], cwd), count=r["count"]) for r in rows])
    # These operations preserve the provider's path column. A field called
    # "path" in arbitrary user data must retain its original value.
    if (rows and len(steps) > 1 and steps[0]["directive"] in ("list files", "list tiers")
            and all(s["directive"] in {"highest", "lowest", "keep", "take", "take last", "skip", "where", "summarize by"}
                    for s in steps[1:])
            and all(isinstance(r.get("path"), str) for r in rows)):
        if sliced(steps):
            text = listing_metadata(rows, cwd)
            if text:
                return text
        return table([dict(r, path=relative(r["path"], cwd)) for r in rows])
    if last["code"] == "verified":
        if len(rows) == 1 and rows[0].get("verified") and safe(rows[0]["path"]):
            row = rows[0]
            syntax = f' syntax {row["syntax"]}' if "syntax" in row else ""
            if not row.keys() - {"path", "state", "verified", "syntax"}:
                return f'{relative(row["path"], cwd)} {row["state"]} verified{syntax}'
        return table([dict(r, path=relative(r["path"], cwd)) for r in rows])
    if name == "check syntax" and last.get("failures") == 0 and not rows:
        return 'Syntax valid (1 file)' if last["checked"] == 1 else f'Syntax valid ({last["checked"]} files)'
    if not rows:
        if name == "search" or steps[0]["directive"] == "search" and name == "summarize by":
            return "No matches"
        if name in SOURCE and result["schema"] == "line.v1":
            return "No lines"
        if name in ("list files", "list tiers", "session operations", "list windows tools"):
            return {"list files": "No files", "list tiers": "No tiers", "session operations": "No operations",
                    "list windows tools": "No explicit tool grants"}[name]
        return None
    if "cwd" in view:
        return cwd if set(view) == {"cwd"} and safe(cwd) else None
    scalars = view.keys() - {"details"}
    if len(scalars) == 1 and scalars <= {"value", "exists", "sum", "count", "average", "minimum", "maximum"}:
        value = view[next(iter(scalars))]
        if type(value) in (bool, int, float):
            return brick.encode(value).decode()
    if name == "remember as" and last["code"] == "saved_value":
        return f'Saved {rows[0]["saved"]} ({rows[0]["rows"]} rows)'
    origin = steps[0] if sliced(steps) else last
    if ("lines" in view or origin["directive"] in SOURCE
            and (result["schema"] == "line.v1" or "numbered" in origin)):
        step = next(s for s in reversed(steps) if s["directive"] in SOURCE)
        return lines(rows, dict(step, path=relative(step["path"], cwd)))
    if "matches" in view:
        return matches(rows, cwd)
    if name in PROJECTS or name == "find callers of":
        return symbols(rows, cwd, name)
    if "names" in view and all(map(safe, view["names"])):
        return "\n".join(view["names"])
    if origin["directive"] == "search":
        if all(set(r) == {"path", "line", "column", "end_column"} and safe(r["path"]) for r in rows):
            return locations(rows, cwd)
        if result["schema"] == "symbol.v1" and all("kind" in r for r in rows):
            return symbols(rows, cwd, name)
    if name == "keep" and all(list(r) == ["line", "text"] and type(r["line"]) is int
                              and isinstance(r["text"], str) and not UNSAFE.search(r["text"].replace("\t", ""))
                              for r in rows):
        return "\n".join(f'{r["line"]} - {r["text"]}' for r in rows)
    if last["code"] == "compared" and all(set(r) - {"revision"} == {"path", "state", "diff"} for r in rows):
        if len(rows) == 1 and rows[0]["state"] == "unchanged":
            return "Unchanged"
        if all(r["diff"] and safe(r["path"]) and not CONTROL.search(r["diff"]) for r in rows):
            return "".join(r["state"] + " " + relative(r["path"], cwd) + "\n" +
                           r["diff"].split("\n", 2)[2] for r in rows)
    if result["schema"] == "bytes.v1" and all(set(r) == {"base64", "byte", "length"} for r in rows):
        if len(rows) == 1 and rows[0]["length"] > 0:
            row = rows[0]
            return f'base64 {row["byte"]}-{row["byte"] + row["length"] - 1}\n{row["base64"]}'
        return table(rows)
    if selections and len(rows[0]) == 1:
        for step in reversed(steps):
            if step["directive"] == "get":
                if selections.get(step["step"]) in rows[0] and (values := column(rows)):
                    return values
                break
            if step["directive"] not in ("sort by", "remove duplicates", "reverse order", "take",
                                        "take last", "skip", "where"):
                break
    if name == "keep" or last["id"].startswith("windows.") or "rows" in view or "items" in view:
        if len(rows) == 1 and len(rows[0]) <= 6 and (len(rows[0]) == 1 or len(brick.encode(rows[0])) > 100):
            return fields(rows[0])
        return table(rows)
    return None


def filter_hint(view):
    """Suggest the pipeline order once, without reinterpreting a path or field."""
    for issue in view.get("issues", [view]):
        code = issue.get("error", issue.get("code"))
        operand = {"not_found": "path", "missing_field": "field"}.get(code)
        if operand and "where" in str(issue.get(operand, "")).casefold().split():
            return dict(view, hint="For a row filter use read FILE then where FIELD is VALUE then summarize count.")
    return view


def error_view(result, view, aliases=None):
    """Keep actionable error fields and identify every dependent step that did not run."""
    if view is result and result["status"] == "failed":
        steps = result["steps"]
        end = len(steps)
        while end and steps[end - 1]["status"] == "skipped" and steps[end - 1]["code"] == "dependency_failed":
            end -= 1
        if 0 < end < len(steps) and all(not (s.keys() - STEP) for s in steps[end:]):
            failure = dict(result, steps=steps[:end])
            view = project(failure)
            if view is failure:
                return None
            view = dict(view, step=steps[end - 1]["step"], skipped_steps=dependencies(steps[end:]))
    if aliases and view is not result:
        view = aliases.labels(view)
    if diagnostics_text := format_failure(result, view if view is result else filter_hint(view)):
        return diagnostics_text
    if view is result or "error" not in view:
        return None
    out = dict(view)
    if isinstance(out.get("path"), str):
        out["path"] = relative(out["path"], result["cwd"]) or "."
    if out["error"] == "missing_field" and out.get("available"):
        if out.get("message") == "Missing field. Available fields include " + ", ".join(out["available"]) + ".":
            del out["message"]
    return brick.encode(filter_hint(out))


def paths(result, view):
    if "entries" in view and all(k in ("file", "tier") for _, k in view["entries"]):
        return [p + ("/" if k == "tier" else "") for p, k in view["entries"]]
    for key in ("files", "tiers"):
        if key in view and "columns" not in view:
            return view[key]
    rows, steps = result["items"], result["steps"]
    origin = steps[0] if sliced(steps) else steps[-1]
    if origin["directive"] == "search" and rows and all(set(r) == {"path"} for r in rows):
        return [relative(r["path"], result["cwd"]) for r in rows]
    return None


class PanelText(bytes):
    """Model text with a separate, directly copyable inline presentation."""

    def __new__(cls, data, plain, streams=()):
        value = super().__new__(cls, data)
        value.plain = plain
        value.streams = streams
        return value


def log_text(result):
    rows, steps = result["items"], result["steps"]
    # Simple filters still return log lines. Explicit projections and parsed
    # records keep their requested structure, even with identical field names.
    index = len(steps) - 1
    while index > 0 and steps[index]["directive"] in ("take", "take last", "skip", "where"):
        index -= 1
    source = steps[index]
    if (source["directive"] not in ("read log", "read its log", "follow log") or source["code"] != "log"
            or source.get("terminal") or any(source.get("dropped", {}).values())
            or source.get("format") not in (None, "text", "lines")
            or not (source.get("operation") or source.get("job") and source.get("format"))
            or any(step["status"] != "ok" or step.get("exit") not in (None, 0)
                   or step.get("saved") or step.get("change") or step.get("truncated")
                   or step.get("skipped") or step.get("limited") for step in steps)):
        return None
    if not rows:
        return b"No new output" if source["directive"] == "follow log" else b"No output"
    # Only line records, never user-supplied JSON/CSV fields or Runner byte chunks.
    if any(r.keys() != {"stream", "text"} or r["stream"] not in ("stdout", "stderr")
           or not isinstance(r["text"], str) or UNSAFE.search(r["text"].replace("\t", "")) for r in rows):
        return None
    plain, model, streams = [], [], []
    if result["next"]:
        header = f'- page {result["next"]} {result["total_rows"]}'
        plain.append(header)
        model.append(header)
    for stream, group in groupby(rows, lambda r: r["stream"]):
        start = len(plain)
        if stream == "stderr" or streams:
            model.append("- " + stream)
        for row in group:
            line = row["text"]
            plain.append(line)
            # Process output cannot impersonate paging, group or stream boundaries.
            model.append("| " + line if CONTROL.match(line) or line.strip() in ("- stderr", "- stdout") else line)
        streams.append((start, len(plain), stream))
    return PanelText("\n".join(model).encode() or b"\n", "\n".join(plain) or "\n", streams)


def batch(result, reuse, aliases=None, fields=None):
    parts = []
    answers = collection(result, parts)
    if answers is None:
        return None
    if isinstance(answers, dict) and "issues" in answers:
        if aliases:
            answers = aliases.labels(answers)
        return problem_batch(result, answers, parts) or brick.encode(filter_hint(answers))
    plain = brick.encode(answers)
    if result["status"] != "ok":
        return plain
    text = group_text(result, parts, answers, reuse, fields)
    if text is None:
        return plain
    if isinstance(text, PanelText):
        return text
    choices = [plain, text]
    # Replacing a few lines in one group can force a later search to
    # repeat them. Compare whole replies using the same evaluated rows.
    if (reuse and not isinstance(answers, dict) and b"\n- reuse\n" in text
            and any(r["code"] in ("sites", "trace", "behavior") for r, _ in parts[1:])):
        standalone = group_text(result, parts, answers, None, fields)
        if standalone:
            choices.insert(1, standalone)
    return min(choices, key=lambda b: cost(b.decode()) + (3 if b == plain else 0))


def group_text(result, parts, answers, reuse, fields):
    history = {}
    if reuse and isinstance(reuse[1], list):
        history = {s["first_step"]: s for s in reuse[1] if s.get("versions")}
    blocks = []
    sources = {}
    matches = {}
    visible = {}
    if result["next"]:
        blocks.append(f'- page {result["next"]} {result["total_rows"]}'.encode())
    for number, (branch, answer) in enumerate(parts, 1):
        saved = history.get(branch["steps"][0]["step"])
        previous = reuse[2] if saved and number == 1 and isinstance(answers, dict) and answers["groups"][0]["offset"] else None
        local = (reuse[0], saved, previous, reuse[3]) if saved else None
        data = render(branch, answer, local, fields=fields) or brick.encode(answer)
        group_number = answers["groups"][number-1]["group"] if isinstance(answers, dict) else number
        if (branch["schema"] == "line.v1" and branch["code"] == "read" and len(branch["steps"]) == 1
                and not isinstance(answers, dict) and not data.startswith(b"- reuse")):
            path = branch["steps"][0]["path"]
            for row in branch["items"]:
                sources[path, row["line"], row["text"]] = group_number
        if (branch["code"] in ("trace", "sites") and branch["items"]
                and not isinstance(answers, dict) and branch["schema"] == "context.v1"):
            # Only refer to labelled matches visible in this very reply.
            # Preserve the new search's file count even when its hits coincide.
            body = data.partition(b"\n")[2] if data.startswith(b"- details ") else data
            if body.startswith((b"Lexical excerpts (", b"Lexical matches")):
                hits = tuple((r["path"], r["line"], r["owner"], r["text"], tuple(r.get("continuation", ())))
                             for r in branch["items"] if r["role"] == "match")
                if hits and hits in matches and branch["code"] == "sites" and not answer.get("details"):
                    origin, mark = matches[hits]
                    header = body.split(b"\n", 1)[0].decode()
                    data = preferred(data.decode(), f"{header} = {mark}matches in group {origin}").encode()
                else:
                    trace = branch["code"] == "trace"
                    if sources:
                        shared = sites(branch["items"], branch["cwd"], trace, branch["steps"][-1], sources)
                        if shared:
                            data = data[:-len(body)] + preferred(body.decode(), shared).encode()
                    if hits:
                        matches[hits] = group_number, "* " if trace else ""
                for r in branch["items"]:
                    sources.setdefault((r["path"], r["line"], r["text"]), group_number)
        if (branch["schema"] == "context.v1" and branch["items"] and not answer.get("details")
                and data.startswith(b"Lexical\n")):
            lines = [r for r in branch["items"] if "text" in r]
            if branch["code"] == "behavior" and len(lines) == len(branch["items"]):
                shared = []
                for (label, origin), group in groupby(lines, key=lambda r: (
                        relative(r["path"], branch["cwd"]), sources.get((r["path"], r["line"], r["text"])))):
                    if not origin:
                        shared = []
                        break
                    numbers = [str(r["line"]) for r in group]
                    shared.append(f"Lexical {label} lines in group {origin} - " + ",".join(numbers))
                if shared:
                    data = preferred(data.decode(), "\n".join(shared)).encode()
            if data.startswith(b"Lexical\n"):
                for row in lines:
                    sources[(row["path"], row["line"], row["text"])] = group_number
        # User content must never forge a group boundary.
        if any(line.startswith((b"- group", b"- page")) for line in data.splitlines()):
            return None
        if isinstance(answers, dict):
            group = answers["groups"][number - 1]
            header = f'- group {group["group"]} {group["offset"]} {group["total"]}'
        else:
            header = f"- group {number}"
            # A self-contained batch can refer to an identical output already
            # printed above. Never refer across calls, pages or process streams.
            if (type(data) is bytes and len(data) >= 64 and not reuse
                    and branch["items"] and not answer.get("details")):
                first = visible.setdefault((branch["schema"], data), number)
                if first != number:
                    blocks.append(f"{header} - same output as group {first}".encode())
                    continue
        blocks.extend((header.encode(), data))
    joined = b"\n".join(blocks)
    if not any(isinstance(block, PanelText) for block in blocks):
        return joined
    lines, streams = [], []
    for block in blocks:
        if isinstance(block, PanelText):
            offset = len(lines)
            streams.extend((offset + a, offset + b, key) for a, b, key in block.streams)
            lines.extend(block.plain.split("\n"))
        else:
            lines.extend(block.decode().split("\n"))
    return PanelText(joined, "\n".join(lines), streams)


def reused(result, inspections, current, previous, cache):
    """Render exact references only when requested and cheaper than the original."""
    from .inspection import source_rows

    if not isinstance(current, dict) or not current.get("versions"):
        return None
    rows = list(source_rows(result["items"], current.get("path")))
    if any(CONTROL.search(row.get("text", "")) for row in rows):
        return None
    cwd = result["cwd"]
    hits = []
    if result["code"] == "selections":
        if not current.get("hits"):
            return None
        here = {(r["path"], r["line"]) for r in rows}
        hits = [h for h in current["hits"] if (h["path"], h["line"]) in here]
    elif result["schema"] == "match.v1":
        hits = result["items"]
    if any(not safe(relative(r["path"], cwd))
           or UNSAFE.search(r.get("text", "").replace("\t", "")) for r in rows):
        return None
    key = id(current)
    if key not in cache:
        cache[key] = inspections.previous_lines(current, rows)
    # A page budget probe may have indexed a longer prefix.
    seen = cache[key].intersection((r["path"], r["line"]) for r in rows)
    if previous and result["schema"] == "match.v1":
        # Only the preceding window can overlap the leading edge of this page.
        prior = {(r["path"], r["line"]): r["text"] for r in source_rows([previous], None)}
        seen.update((r["path"], r["line"]) for r in rows
                    if prior.get((r["path"], r["line"])) == r["text"])
    if not seen:
        return None
    if result["code"] in ("trace", "sites"):
        text = sites(result["items"], cwd, result["code"] == "trace", result["steps"][-1], seen=seen)
        return "- reuse\n" + text if text else None
    alternative = None
    if result["schema"] == "match.v1" and hits and all("before" in r and "after" in r for r in hits):
        # The positions belong to the new query. Only the source text can
        # be shared, and a whole window must still account for its context.
        if len(seen) == len(rows) and all(not r["before"] and not r["after"] for r in hits):
            positions = locations(hits, cwd)
            if positions:
                alternative = "- reuse\n- seen text for listed matches\n" + positions
        elif len(seen) < len(rows):
            window = matches(hits, cwd, seen)
            if window:
                alternative = "- reuse\n" + window
    if result["schema"] == "line.v1" and len(seen) < len(rows):
        # A range read after a search often alternates fresh and known
        # lines. Name the file once and mark each gap in its original place.
        path, start = rows[0]["path"], rows[0]["line"]
        if all(r["path"] == path and r["line"] == start + i for i, r in enumerate(rows)):
            block = ["- reuse", f'{relative(path, cwd)} {start}-{rows[-1]["line"]}']
            for known, group in groupby(rows, key=lambda r: (path, r["line"]) in seen):
                if known:
                    block.append("- seen " + ranges(r["line"] for r in group))
                else:
                    block.extend(r["text"] for r in group)
            return "\n".join(block)
    out = ["- reuse"]
    if result["schema"] == "context.v1":
        out.append("Lexical")
    if hits:
        for path, group in groupby(hits, key=lambda r: r["path"]):
            entries = list(group)
            spans = [f'{r["line"]}:byte{r["byte_column"]}' if "byte_column" in r
                     else f'{r["line"]}:{r["column"]}-{r["end_column"]}' for r in entries]
            label = relative(path, cwd)
            if not safe(label):
                return None
            first = entries[0]["line"]
            column = spans[0].split(":", 1)[1]
            if len(entries) >= 5 and all(s == f"{first+i}:{column}" for i, s in enumerate(spans)):
                out.append(f"Matches {label} each line {first}-{entries[-1]['line']}:{column}")
            else:
                out.append(f'Matches {label} ' + " ".join(spans))
    for (path, known), group in groupby(rows, key=lambda r: (
            r["path"], "text" in r and (r["path"], r["line"]) in seen)):
        if known:
            label = relative(path, cwd)
            numbers = (row["line"] for row in group)
            if result["schema"] == "match.v1":
                out.append(f"- seen {label} " + ranges(numbers))
            else:
                # Source and definition blocks retain one header per excerpt.
                out.extend(f"- seen {label} {a}-{b}" for a, b in line_runs(numbers))
        else:
            block = context_rows(group, cwd, "signatures")
            if not block:
                return None
            out.append(block)
    text = "\n".join(out)
    return preferred(text, alternative) if alternative else text


def runner_text(result):
    """Render actual Runner receipts only. Structured log rows stay data."""
    if not result["steps"] or result["next"] or result.get("offset") or result.keys() - ENVELOPE:
        return None
    steps, rows = result["steps"], result["items"]
    last = steps[-1]
    if any(s["status"] != "ok" or s.get("change") or s.get("saved") or s.get("limited") or s.get("skipped")
           for s in steps[:-1]):
        return None
    if (result["schema"] == "operation.v1" and len(rows) == 1 and "dropped" in rows[0]
            and last["directive"] in ("run", "operation details", "send input to", "close input of",
                                      "interrupt operation", "wait for", "stop operation")):
        row = rows[0]
        view = dict(id=row["id"], pid=row["pid"], state=row["state"], exit=row["exit"],
                    sizes=dict(stdout=row["stdout_bytes"], stderr=row["stderr_bytes"]))
        for key in ("input", "unsent_bytes"):
            if key in row:
                view[key] = row[key]
        if any(row["dropped"].values()):
            view["truncated"] = True
        if result["status"] != "ok":
            view["error"] = result["code"]
        return execution(view, result)
    if last["directive"] not in ("run", "read its log", "read log", "follow log") or not last.get("job"):
        return None
    if last.get("format") or any(set(r) != {"stream", "text"} or r["stream"] not in ("stdout", "stderr") for r in rows):
        return None
    if result["schema"] not in ("log.v1", "operation.v1") or last["code"] not in (
            "log", "exited", "nonzero_exit", "timed_out", "output_limit", "input_incomplete", "save_output_failed"):
        return None
    view = dict(id=last["job"], state=last["code"])
    for key in ("exit", "unsent_bytes", "save_error", "saved"):
        if last.get(key) is not None:
            view[key] = last[key]
    for row in rows:
        key = row["stream"]
        view[key] = view.get(key, "") + row["text"]
    if any(last.get("dropped", {}).values()):
        view["truncated"] = True
    if result["status"] != "ok":
        view["error"] = result["code"]
    if (view.get("stdout") and not view.keys() - {"id", "state", "exit", "stdout"}
            and not CONTROL.search(view["stdout"])
            and not UNSAFE.search(view["stdout"].translate({9: None, 10: None, 13: None}))):
        return view["stdout"].encode("utf8")
    return execution(view, result)


def render(result, view, reuse=None, aliases=None, fields=None):
    if "groups" in result:
        return batch(result, reuse, aliases, fields)
    if view is not result and result["status"] == "ok" and result["schema"] in ("log.v1", "record.v1"):
        if log := log_text(result):
            return log
    if summary := runner_text(result):
        return summary
    if (view is not result and view.get("code") in ("tests_passed", "tests_failed", "tests_skipped")
            and view.keys() == {"id", "status", "code", "items"}):
        return test_summary(view)
    if result["status"] != "ok":
        if problem := format_syntax(result):
            return problem
        warning = partial(result)
        if warning:
            if aliases:
                warning = aliases.labels(warning)
            return partial_text(result, warning) or brick.encode(warning)
        return error_view(result, view, aliases)
    if view is result:
        return None
    if "code" in view:
        if (view.get("code") == "unchanged" and view.keys() == {"id", "code", "changed", "items"}
                and view["changed"] == 0 and not result.get("next") and result.get("complete")
                and all(safe(relative(row["path"], result["cwd"])) and (
                    row.keys() == {"path", "action"} and row["action"] == "unchanged"
                    or row.keys() == {"path", "revision"} and result["steps"][-1]["directive"] in ("create", "create tier")
                ) for row in view["items"])):
            return ("Unchanged - " + view["id"] + "".join(
                "\n" + relative(row["path"], result["cwd"]) for row in view["items"])).encode()
        if "pages_complete" in view:
            return partial_text(result, aliases.labels(view) if aliases else view)
        return None
    if "change" in view:
        destination = fields.paths.get(1) if isinstance(fields, Projections) and len(result["steps"]) == 1 else None
        return format_edit(view, result, destination)
    if result["code"] == "destroyed":
        return destroyed_paths(result, view)
    extra = view.get("details", ())
    steps = result["steps"]
    if (len(steps) == 1 and steps[0]["directive"] == "check json" and steps[0]["code"] == "valid"
            and view == {"items": [{"valid": True}], "details": [{"step": steps[0]["step"], "value": True}]}):
        return b"true"
    if (all(d.keys() == {"step", "snapshot"} for d in extra) and result["schema"] == "text.v1"
            and result["steps"][-1]["directive"] in
            ("format as", "emit", "parse input as", "parse as", "show time", "read")):
        # A requested serialisation is already the representation. Never
        # interpret page/control markers supplied by the data itself.
        text = "".join(r["text"] for r in result["items"])
        if text and not CONTROL.search(text) and not UNSAFE.search(text.translate({9: None, 10: None, 13: None})):
            prefix = f'- page {result["next"]} {result["total_rows"]}\n' if result["next"] else ""
            if extra:
                prefix += "- details " + detail_text(extra) + "\n"
            return (prefix + text).encode("utf8")
    if (result["code"] in ("trace", "sites") and not result["items"] and len(extra) == 1
            and extra[0].keys() == {"step", "suggestions"}):
        hints = sites(extra[0]["suggestions"], result["cwd"], False)
        if hints:
            return hints.replace("Lexical matches", "No literal matches. Possible related sites", 1).encode()
    if result["steps"][-1]["directive"] == "check syntax" and len(result["steps"]) == 1:
        checked = body(result, view)
        if checked:
            return checked.encode()
    for detail in extra:
        if (not detail.keys() - {"step", "scope", "excluded_count", "totals_complete", "exhausted"}
                and detail.get("scope") == "text_files" and "excluded_count" in detail):
            continue
        if (detail.keys() == {"step", "value"} and safe(detail["value"])
                and steps[detail["step"] - steps[0]["step"]]["directive"] == "remember as"):
            continue
        if detail.keys() == {"step", "unpacked_bytes"} and type(detail["unpacked_bytes"]) is int:
            continue
        if (detail.keys() == {"step", "checked", "failures", "resolution"}
                and detail["resolution"] == "syntax" and type(detail["checked"]) is int
                and type(detail["failures"]) is int):
            continue
        if (detail.keys() == {"step", "kind", "equal", "differences"} and detail["equal"] is True
                and detail["differences"] == 0 and detail["kind"] == "files"):
            continue
        if detail.keys() == {"step", "snapshot"} and isinstance(detail["snapshot"], dict):
            continue
        if result["code"] == "trace" and detail.keys() == {"step", "bare_calls"}:
            continue
        if (result["steps"] and result["steps"][0]["code"] == "catalogue" and "digest" in detail
                and not detail.keys() - {"step", "digest", "demand", "deferred", "exhausted"}):
            continue  # Retain the catalogue digest in the - details header.
        if (detail.keys() - {"step", "exhausted", "demand", "deferred", "top"} or detail.get("exhausted", False) is not False
                or type(detail.get("demand", 0)) is not int or type(detail.get("deferred", 0)) is not int):
            return None
    names = paths(result, view) if "cwd" not in view else None
    if names is not None:
        text = listing(names)
    else:
        text = body(result, view, fields)
        change_header = text and result["code"] == "differences" and text.startswith("- change ")
        if not text or (not change_header and (CONTROL.match(text) or text.startswith(("{", "[")))):
            text = None
    if text and extra:
        # Only auto text can omit routine confirmations and planner hints.
        # Compact JSON, full receipts and incomplete-input warnings stay intact.
        extra = [d for d in extra if not redundant_detail(d, steps)]
    if (text and reuse and not result["steps"][0].get("numbered")
            and all(detail.keys() == {"step", "bare_calls"} for detail in extra)):
        candidate = reused(result, *reuse)
        if candidate:
            # Cross-referencing a short guard or call can cost a follow-up.
            text = preferred(text, candidate, 48 if result["code"] in ("trace", "sites") else 4)
    if text:
        header = f'- page {result["next"]} {result["total_rows"]}\n' if result["next"] else ""
        if extra:
            header += "- details " + detail_text(extra) + "\n"
        short_header = header
        if len(extra) == 1 and extra[0].keys() == {"step", "exhausted"} and extra[0]["exhausted"] is False:
            short_header = header.partition("- details ")[0] + f"- step {extra[0]['step']} may have more input\n"
        shortened = compact_values(text, result["items"]) or projected_text(text, result, fields)
        if shortened or short_header != header:
            return PanelText((short_header + (shortened or text)).encode(), header + text)
        text = header + text
    if "rows" in view or extra:
        # A short table can cost more with a header. Compare only safe alternatives.
        choices = [brick.encode(view).decode()]
        prefixed = path_table(view)
        common = shared_fields(prefixed or view)
        for factored in (prefixed, common, metadata(common or prefixed or view)):
            if factored:
                choices.append(brick.encode(factored).decode())
        if text:
            choices.insert(0, text)
        text = min(enumerate(choices), key=lambda pair: cost(pair[1]) + 3 * bool(pair[0]))[1]
    if not text:
        return None
    return text.encode("utf8")
