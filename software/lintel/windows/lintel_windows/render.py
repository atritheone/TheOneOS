"""Model-facing text for unambiguous, successful Brick results.

Only the adapter creates control headers. All file and table content is data.
A None result asks the transport to use the existing JSON projection.
"""

import re
from itertools import groupby

import windows_brick as brick

from .compact import PROJECTS, relative

SOURCE = {"read", "read definition", "read class", "read method"}
UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")


def page_cost(data, item=None, raw=None):
    """Soft UTF-8 budgets inside Brick's existing row, byte and cursor limits."""
    source = data.get("schema") == "line.v1"
    if item is None:
        return 12000 if source else 6000
    if source and isinstance(item, dict) and isinstance(item.get("text"), str):
        return len(item["text"].encode()) + 6
    if data.get("schema") == "path.v1" and "path" in item and data.get("code") == "listed":
        return len(relative(item["path"], data["cwd"]).encode()) + 3
    if data.get("schema") == "match.v1" and "matched" in item:
        return (len(relative(item["path"], data["cwd"]).encode()) + len(item["text"].encode()) + 20
                + sum(len(line.encode()) + 8 for line in item["before"] + item["after"]))
    return len(raw) + 1


def safe(s):
    return isinstance(s, str) and s and s == s.strip() and not UNSAFE.search(s)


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
    if "lines" in view or name in SOURCE and result["schema"] == "line.v1":
        step = next(s for s in reversed(steps) if s["directive"] in SOURCE)
        return lines(rows, dict(step, path=relative(step["path"], cwd)))
    if "matches" in view:
        return matches(rows, cwd)
    if name in PROJECTS or name == "find callers of":
        return symbols(rows, cwd, name)
    if "entries" in view and all(k in ("file", "tier") for _, k in view["entries"]):
        names = [p + ("/" if k == "tier" else "") for p, k in view["entries"]]
        return "\n".join(names) if all(map(safe, names)) else None
    for key in ("files", "tiers", "names"):
        if key in view and all(map(safe, view[key])):
            return "\n".join(view[key])
    if name == "search" and result["schema"] in ("path.v1", "symbol.v1"):
        if all(set(r) == {"path"} for r in rows):
            names = [relative(r["path"], cwd) for r in rows]
            return "\n".join(names) if all(map(safe, names)) else None
        if all(set(r) == {"path", "line", "column", "end_column"} and safe(r["path"]) for r in rows):
            return "\n".join(f'{relative(r["path"], cwd)}:{r["line"]}:{r["column"]}-{r["end_column"]}' for r in rows)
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
    if name == "keep" or last["id"].startswith("windows."):
        return table(rows)
    return None


def render(result, view):
    if view is result or result["status"] != "ok" or "details" in view or "code" in view:
        return None
    if "change" in view:
        if view.get("changed") == 1 and view.get("reversible") and not result["next"]:
            # Revision evidence stays in the journal and the full diff view.
            return brick.encode({k: v for k, v in view.items() if k != "paths"})
        return None
    text = body(result, view)
    if not text or text.startswith(("@", "{", "[")):
        return None
    if result["next"]:
        text = f'@page {result["next"]} {result["total_rows"]}\n' + text
    return text.encode("utf8")
