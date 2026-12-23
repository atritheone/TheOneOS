"""Model-facing text and JSON for Brick results.

Only the adapter creates control headers. All file and table content is data.
A None result asks the transport to use the existing JSON projection.
"""

import os
import re
from itertools import groupby

import windows_brick as brick

from .compact import PROJECTS, STEP, collection, project, relative, sliced

SOURCE = {"read", "read definition", "read class", "read method"}
UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")


def page_cost(data, item=None, raw=None):
    """Soft UTF-8 budgets inside Brick's existing row, byte and cursor limits."""
    schema = data.get("schema")
    steps = data.get("steps", ())
    source = schema == "line.v1" or (schema == "record.v1" and sliced(steps)
                                    and steps[0]["directive"] in SOURCE and "numbered" in steps[0])
    if item is None:
        return 12000 if source or schema == "collection.v1" else 6000
    if source and isinstance(item, dict) and isinstance(item.get("text"), str):
        return len(item["text"].encode()) + 6
    if schema == "path.v1" and "path" in item and data.get("code") == "listed":
        return len(relative(item["path"], data["cwd"]).encode()) + 3
    if schema == "symbol.v1" and data.get("code") == "searched" and "column" in item:
        return len(relative(item["path"], data["cwd"]).encode()) + 20
    if schema == "match.v1" and "matched" in item:
        return (len(relative(item["path"], data["cwd"]).encode()) + len(item["text"].encode()) + 20
                + sum(len(line.encode()) + 8 for line in item["before"] + item["after"]))
    return len(raw) + 1


def safe(s):
    return isinstance(s, str) and s and s == s.strip() and not UNSAFE.search(s)


def cost(text):
    """Rank alternatives locally. Approximate word pieces, digit runs and delimiters."""
    return sum((len(part) + 3) // 4 if part.isalpha() else 1 if part.isdigit() else (len(part) + 1) // 2
               for part in re.findall(r"[^\W\d_]+|\d{1,3}|[^\w\s]+|_+|[\n\t]", text))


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
            short = f"@prefix {prefix}\n" + "\n".join(names)
            if cost(short) < cost(plain):
                return short
    return plain if not plain.startswith(("@", "{", "[")) else None


def locations(rows, cwd):
    output = []
    for path, group in groupby(rows, key=lambda r: r["path"]):
        label = relative(path, cwd)
        if not safe(label):
            return None
        spans = [f'{r["line"]}:{r["column"]}-{r["end_column"]}' for r in group]
        if len(spans) == 1:
            output.append(f"{label}:{spans[0]}")
        else:
            output.extend([label, *spans])
    return "\n".join(output)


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


def lines(rows, step):
    path = step.get("path") or rows[0]["name"]
    first = rows[0]["line"]
    if not safe(path) or not all(
        set(r) == {"line", "name", "text"} and r["line"] == first + i and r["name"] == rows[0]["name"]
        and not UNSAFE.search(r["text"].replace("\t", "")) for i, r in enumerate(rows)
    ):
        return None
    body = "\n".join(f'{r["line"]}:{r["text"]}' if step.get("numbered") else r["text"] for r in rows)
    return f'{path} {first}-{first + len(rows) - 1}\n{body}'


def matches(rows, cwd):
    """Merge overlapping windows per file, retaining every match span."""
    output = []
    for path, group in groupby(rows, key=lambda r: r["path"]):
        label = relative(path, cwd)
        if not safe(label):
            return None
        output.append(label)
        window, hits = {}, {}
        for row in group:
            n = row["line"]
            if n in hits:
                return None
            hits[n] = f'{row["column"]}-{row["end_column"]}'
            for i, text in enumerate([*row["before"], row["text"], *row["after"]], n - len(row["before"])):
                if window.setdefault(i, text) != text or UNSAFE.search(text.replace("\t", "")):
                    return None
        for n, text in sorted(window.items()):
            output.append(f"{n}:{hits[n]}:{text}" if n in hits else f"{n} {text}")
    return "\n".join(output)


def symbols(rows, cwd, name):
    output = []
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
            caller = f' in {r["caller"]}' if "caller" in r else ""
            output.append(f'{pos} {r["kind"]} {r["name"]}{caller}')
    if name in ("find callers of", "find references to", "find definition"):
        output.insert(0, "Lexical")
    return "\n".join(output)


def table(rows):
    keys = list(rows[0])
    if not keys or not all(safe(k) for k in keys):
        return None
    output = ["\t".join(keys)]
    for r in rows:
        if list(r) != keys:
            return None
        cells = []
        for v in r.values():
            if type(v) in (int, float):
                cells.append(str(v))
            elif safe(v) and v.casefold() not in ("true", "false", "null") and not re.fullmatch(
                r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", v
            ):
                cells.append(v)
            else:
                return None
        output.append("\t".join(cells))
    return "\n".join(output)


def body(result, view):
    rows, steps, cwd = result["items"], result["steps"], result["cwd"]
    last = steps[-1]
    name = last["directive"]
    if last["code"] == "not_modified":
        return "Unchanged"
    if not rows:
        if name == "search":
            return "No matches"
        if name in SOURCE and result["schema"] == "line.v1":
            return "No lines"
        return None
    if "cwd" in view:
        return cwd if set(view) == {"cwd"} and safe(cwd) else None
    if len(view) == 1 and set(view) <= {"value", "exists", "sum", "count", "average", "minimum", "maximum"}:
        value = next(iter(view.values()))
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
        return "\n".join(f'{r["line"]}:{r["text"]}' for r in rows)
    if last["code"] == "compared" and all(set(r) - {"revision"} == {"path", "state", "diff"} for r in rows):
        if len(rows) == 1 and rows[0]["state"] == "unchanged":
            return "Unchanged"
        if all(r["diff"] and safe(r["path"]) for r in rows):
            return "".join(r["state"] + " " + relative(r["path"], cwd) + "\n" +
                           r["diff"].split("\n", 2)[2] for r in rows)
    if name == "keep" or last["id"].startswith("windows.") or "rows" in view:
        return table(rows)
    return None


def error_view(result, view):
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
            view = dict(view, step=steps[end - 1]["step"], skipped=[
                {k: s[k] for k in ("step", "directive", "code")} for s in steps[end:]
            ])
    if view is result or "error" not in view:
        return None
    out = dict(view)
    if isinstance(out.get("path"), str):
        out["path"] = relative(out["path"], result["cwd"]) or "."
    if out["error"] == "missing_field" and out.get("available"):
        if out.get("message") == "Missing field. Available fields include " + ", ".join(out["available"]) + ".":
            del out["message"]
    return brick.encode(out)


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


def render(result, view):
    if result["status"] != "ok":
        return error_view(result, view)
    if "groups" in result:
        answers = collection(result)
        return brick.encode(answers) if answers is not None else None
    if view is result or "code" in view:
        return None
    if "change" in view:
        if view.get("changed") == 1 and view.get("reversible") and not result["next"]:
            # Revision evidence stays in the journal and the full diff view.
            return brick.encode({k: v for k, v in view.items() if k != "paths"})
        return None
    extra = view.get("details", ())
    for detail in extra:
        if (detail.keys() - {"step", "exhausted", "demand"} or detail.get("exhausted", False) is not False
                or type(detail.get("demand", 0)) is not int):
            return None
    names = paths(result, view) if "cwd" not in view else None
    if names is not None:
        text = listing(names)
    else:
        text = body(result, view)
        if not text or text.startswith(("@", "{", "[")):
            text = None
    if text and extra:
        text = "@details " + brick.encode(extra).decode() + "\n" + text
    if text and result["next"]:
        text = f'@page {result["next"]} {result["total_rows"]}\n' + text
    if "rows" in view or extra:
        # A short table can cost more with a header. Compare only safe alternatives.
        choices = [brick.encode(view).decode()]
        if factored := path_table(view):
            choices.append(brick.encode(factored).decode())
        if text:
            choices.insert(0, text)
        text = min(choices, key=cost) if len(choices) > 1 else choices[0]
    if not text:
        return None
    return text.encode("utf8")
