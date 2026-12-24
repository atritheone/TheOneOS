"""Model-facing text and JSON for Brick results.

Only the adapter creates control headers. All file and table content is data.
A None result asks the transport to use the existing JSON projection.
"""

import os
import re
from itertools import groupby

import windows_brick as brick

from .compact import PROJECTS, STEP, collection, partial, project, relative, sliced

SOURCE = {"read", "read definition", "read class", "read method"}
UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")


def safe(s):
    return isinstance(s, str) and s and s == s.strip() and not UNSAFE.search(s)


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


def preferred(original, candidate):
    """Keep the simpler format for close calls."""
    saving = cost(original) - cost(candidate)
    return candidate if saving >= 4 else original


class PagePlan:
    """Fit a rendered prefix inside the engine's already bounded raw page."""
    def __init__(self, ctx, reuse):
        self.ctx = ctx
        self.enabled = reuse
        self.reuse = None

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
            view = project(page)
            return render(page, view, self.reuse) or brick.encode(view)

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
            short = f"@prefix {prefix}\n" + "\n".join(names)
            if cost(short) < cost(plain):
                return short
    return plain if not plain.startswith(("@", "{", "[")) else None


def locations(rows, cwd):
    output = []
    width = rows[0]["end_column"] - rows[0]["column"]
    uniform = len(rows) >= 16 and all(r["end_column"] - r["column"] == width for r in rows)
    column = rows[0]["column"]
    fixed = uniform and all(r["column"] == column for r in rows)
    short = [f"Locations lines at column {column} width {width}" if fixed else f"Locations line:column width {width}"]
    for path, group in groupby(rows, key=lambda r: r["path"]):
        label = relative(path, cwd)
        if not safe(label):
            return None
        entries = list(group)
        spans = [f'{r["line"]}:{r["column"]}-{r["end_column"]}' for r in entries]
        if uniform:
            short.append(label + "\t" + " ".join(
                str(r["line"]) if fixed else f'{r["line"]}:{r["column"]}' for r in entries
            ))
        if len(spans) == 1:
            output.append(f"{label}:{spans[0]}")
        else:
            output.extend([label, *spans])
    plain = "\n".join(output)
    return preferred(plain, "\n".join(short)) if uniform else plain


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


def sites(rows, cwd, trace, step=None, sources=None):
    out = ["Lexical excerpts (* match, > caller, + related)" if trace else "Lexical matches"]
    if step:
        matches, files = step["matches"], step["scanned"]
        out[0] += f" ({matches} matching line" + ("" if matches == 1 else "s")
        out[0] += f", {files} file" + ("" if files == 1 else "s") + " scanned)"
    if not trace and any(r.get("continuation") for r in rows):
        out[0] += " (+ continuation)"
    for path, file in groupby(rows, key=lambda r: r["path"]):
        label = relative(path, cwd)
        if not safe(label) or label.startswith("@"):
            return None
        out.append(label)
        for owner, block in groupby(file, key=lambda r: r["owner"]):
            if not safe(owner):
                return None
            out.append(owner)
            previous = None
            for r in block:
                if UNSAFE.search(r["text"].replace("\t", "")):
                    return None
                mark = {"match": "*", "context": "", "caller": ">", "related": "+"}[r["role"]] if trace else ""
                if sources and r["role"] in ("context", "related"):
                    source = sources.get((path, r["line"], r["text"]))
                    if source:
                        if previous == (source, mark):
                            out[-1] += f',{r["line"]}'
                        else:
                            out.append(f'{mark}group {source} lines {r["line"]}')
                        previous = source, mark
                        continue
                previous = None
                out.append(f'{mark}{r["line"]}:{r["text"]}')
                for line, text in enumerate(r.get("continuation", ()), r["line"] + 1):
                    if UNSAFE.search(text.replace("\t", "")):
                        return None
                    out.append(f"+{line}:{text}")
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
                if UNSAFE.search(row["text"].replace("\t", "")):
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
        # Generated IDs are predictable. Keep irregular catalogues in JSON.
        prefix = rows[0]["id"].partition(".")[0]
        fields = {"id", "name", "effect", "returns", "category", "available", "aliases"}
        lines = [f"IDs: {prefix}.name_with_underscores", "name\teffect\treturns\tcategory\tavailable\taliases"]
        for row in rows:
            if set(row) != fields or row["id"] != prefix + "." + row["name"].replace(" ", "_"):
                return None
            values = [row[k] for k in ("name", "effect", "returns", "category")]
            if not all(map(safe, [prefix, *values, *row["aliases"]])):
                return None
            lines.append("\t".join([*values, str(row["available"]), brick.encode(row["aliases"]).decode()]))
        return "\n".join(lines)
    if code == "help" and len(rows) == 1 and "usages" in rows[0]:
        # Show the language surface first. The full provider schema remains
        # available to clients requesting a machine-readable specification.
        spec = rows[0]
        lines = [spec["description"], *spec["usages"]]
        if spec["clauses"]:
            lines.append("Options: " + " | ".join(c["form"] for c in spec["clauses"]))
        for key in ("aliases", "effect", "available", "requires", "input", "accepts", "returns",
                    "result_fields", "defaults", "exclusive"):
            if spec.get(key) or key == "available":
                lines.append(key + " " + brick.encode(spec[key]).decode())
        lines.extend(spec["examples"])
        if "quotation" in spec:
            lines.append(spec["quotation"])
        if "operands" in spec:
            lines.append("Use reply=full for argument types, errors, limits and provider metadata.")
        return "\n".join(lines)
    return None


def body(result, view):
    rows, steps, cwd = result["items"], result["steps"], result["cwd"]
    last = steps[-1]
    name = last["directive"]
    if last["code"] == "not_modified":
        return "Unchanged"
    if last["code"] == "differences":
        if len(rows) == 1 and rows[0].get("diff") and safe(rows[0]["path"]):
            row = rows[0]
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
                if not data or any(line.startswith("@change") for line in data.splitlines()):
                    return None
                changes.append(f"@change {state}\n" + data)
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
                                  *(f'{r["line"]}:{r["text"]}' for r in rows)])
            return min((text, numbered), key=cost)
        return text
    if name == "help" and result["schema"] == "schema.v1":
        return help_text(rows, last["code"])
    if name == "summarize" and len(rows) == 1 and len(rows[0]) > 1:
        return table(rows)
    if (name == "summarize by" and len(steps) == 2 and rows
            and steps[0]["directive"] in ("search", "find references to", "find callers of")
            and all(set(r) == {"path", "count"} for r in rows)):
        return table([dict(path=relative(r["path"], cwd), count=r["count"]) for r in rows])
    if last["code"] == "verified":
        if len(rows) == 1 and rows[0].get("verified") and safe(rows[0]["path"]):
            row = rows[0]
            syntax = f' syntax {row["syntax"]}' if "syntax" in row else ""
            if not row.keys() - {"path", "state", "verified", "syntax"}:
                return f'{relative(row["path"], cwd)} {row["state"]} verified{syntax}'
        return table([dict(r, path=relative(r["path"], cwd)) for r in rows])
    if name == "check syntax" and last.get("failures") == 0 and not rows:
        return f'Syntax valid ({last["checked"]} files)'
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


def batch(result, reuse):
    parts = []
    answers = collection(result, parts)
    if answers is None:
        return None
    plain = brick.encode(answers)
    if result["status"] != "ok" or not any(
            len(r["items"]) > 1 or (r["items"] and r["schema"] == "context.v1")
            or r["steps"][-1].get("suggestions") for r, _ in parts):
        return plain
    history = {}
    if reuse and isinstance(reuse[1], list):
        history = {s["first_step"]: s for s in reuse[1] if s.get("versions")}
    blocks = []
    sources = {}
    matches = {}
    if result["next"]:
        blocks.append(f'@page {result["next"]} {result["total_rows"]}'.encode())
    for number, (branch, answer) in enumerate(parts, 1):
        saved = history.get(branch["steps"][0]["step"])
        previous = reuse[2] if saved and number == 1 and isinstance(answers, dict) and answers["groups"][0]["offset"] else None
        local = (reuse[0], saved, previous, reuse[3]) if saved else None
        data = render(branch, answer, local) or brick.encode(answer)
        group_number = answers["groups"][number-1]["group"] if isinstance(answers, dict) else number
        if (branch["schema"] == "line.v1" and branch["code"] == "read" and len(branch["steps"]) == 1
                and not isinstance(answers, dict) and not data.startswith(b"@reuse")):
            path = branch["steps"][0]["path"]
            for row in branch["items"]:
                sources[path, row["line"], row["text"]] = group_number
        if (branch["code"] in ("trace", "sites") and branch["items"]
                and not isinstance(answers, dict) and branch["schema"] == "context.v1"):
            # Only refer to labelled matches visible in this very reply.
            # Preserve the new search's file count even when its hits coincide.
            body = data.partition(b"\n")[2] if data.startswith(b"@details ") else data
            if body.startswith((b"Lexical excerpts (", b"Lexical matches")):
                if sources and branch["code"] == "trace":
                    shared = sites(branch["items"], branch["cwd"], True, branch["steps"][-1], sources)
                    if shared:
                        data = data[:-len(body)] + preferred(body.decode(), shared).encode()
                hits = tuple((r["path"], r["line"], r["owner"], r["text"], tuple(r.get("continuation", ())))
                             for r in branch["items"] if r["role"] == "match")
                if hits and hits in matches and branch["code"] == "sites" and not answer.get("details"):
                    origin, mark = matches[hits]
                    header = body.split(b"\n", 1)[0].decode()
                    data = preferred(data.decode(), f"{header} = {mark}matches in group {origin}").encode()
                elif hits:
                    matches[hits] = group_number, "* " if branch["code"] == "trace" else ""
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
                    shared.append(f"Lexical {label} lines in group {origin}: " + ",".join(numbers))
                if shared:
                    data = preferred(data.decode(), "\n".join(shared)).encode()
            if data.startswith(b"Lexical\n"):
                for row in lines:
                    sources[(row["path"], row["line"], row["text"])] = group_number
        # User content must never forge a group boundary.
        if any(line.startswith((b"@group", b"@page")) for line in data.splitlines()):
            return plain
        if isinstance(answers, dict):
            group = answers["groups"][number - 1]
            header = f'@group {group["group"]} {group["offset"]} {group["total"]}'
        else:
            header = f"@group {number}"
        blocks.append(header.encode() + b"\n" + data)
    text = b"\n".join(blocks)
    return min((plain, text), key=lambda b: cost(b.decode()))


def reused(result, inspections, current, previous, cache):
    """Render exact references only when requested and cheaper than the original."""
    from .inspections import source_rows

    # A delivered trace can supply lines to later reads. A plain source
    # reference cannot replace a trace's declaration names and match roles.
    if result["code"] in ("trace", "sites") or not isinstance(current, dict) or not current.get("versions"):
        return None
    rows = list(source_rows(result["items"], current.get("path")))
    cwd = result["cwd"]
    hits = []
    if result["code"] == "selections":
        if not current.get("hits"):
            return None
        here = {(r["path"], r["line"]) for r in rows}
        hits = [h for h in current["hits"] if (h["path"], h["line"]) in here]
    elif result["schema"] == "match.v1":
        hits = result["items"]
    if any(not safe(relative(r["path"], cwd)) or relative(r["path"], cwd).startswith("@")
           or r.get("text", "").startswith(("@seen", "@page", "@reuse"))
           or UNSAFE.search(r.get("text", "").replace("\t", "")) for r in rows):
        return None
    key = id(current)
    if key not in cache:
        cache[key] = inspections.previous_lines(current, rows)
    seen = cache[key].copy()
    if previous and result["schema"] == "match.v1":
        # Only the preceding window can overlap the leading edge of this page.
        prior = {(r["path"], r["line"]): r["text"] for r in source_rows([previous], None)}
        seen.update((r["path"], r["line"]) for r in rows
                    if prior.get((r["path"], r["line"])) == r["text"])
    if not seen:
        return None
    out = ["@reuse"]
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
            last = None
            for row in group:
                if last is None or row["line"] != last + 1:
                    first = row["line"]
                    out.append("")
                last = row["line"]
                out[-1] = f'@seen {relative(path, cwd)} {first}-{last}'
        else:
            block = context_rows(group, cwd, "signatures")
            if not block:
                return None
            out.append(block)
    return "\n".join(out)


def render(result, view, reuse=None):
    if "groups" in result:
        return batch(result, reuse)
    if result["status"] != "ok":
        warning = partial(result)
        return brick.encode(warning) if warning else error_view(result, view)
    if view is result or "code" in view:
        return None
    if "change" in view:
        if (view.get("changed") and view.get("reversible") and not result["next"]
                and not result.get("offset") and result["complete"]
                and not view.keys() - {"id", "change", "changed", "reversible", "undone", "paths", "differences", "syntax"}):
            # Revision evidence stays in the journal and the full diff view.
            out = {k: v for k, v in view.items() if k != "paths"}
            if view["changed"] > 1:
                if len(view.get("paths", ())) != view["changed"]:
                    return None
                out["paths"] = [[path, action] for path, action, revision in view["paths"]]
            if "differences" in out:
                diffs = []
                for row in out["differences"]:
                    if "diff" not in row or row.keys() - {"revision", "path", "state", "diff"}:
                        return None
                    diff = row["diff"].split("\n", 2)[2] if row["diff"] else ""
                    diffs.append(dict(path=relative(row["path"], result["cwd"]), state=row["state"], diff=diff))
                out["differences"] = diffs
                if len(diffs) > 1 and [d["path"] for d in diffs] == [p for p, _ in out.get("paths", ())]:
                    for d, (_, action) in zip(diffs, out.pop("paths")):
                        d["action"] = action
            return brick.encode(out)
        return None
    extra = view.get("details", ())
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
        if result["code"] == "trace" and detail.keys() == {"step", "bare_calls"}:
            continue
        if (result["code"] == "catalogue" and result["schema"] == "schema.v1"
                and detail.keys() == {"step", "digest"}):
            continue  # Retain the catalogue digest in the @details header.
        if (detail.keys() - {"step", "exhausted", "demand", "deferred"} or detail.get("exhausted", False) is not False
                or type(detail.get("demand", 0)) is not int or type(detail.get("deferred", 0)) is not int):
            return None
    names = paths(result, view) if "cwd" not in view else None
    if names is not None:
        text = listing(names)
    else:
        text = body(result, view)
        change_header = text and result["code"] == "differences" and text.startswith("@change ")
        if not text or (not change_header and text.startswith(("@", "{", "["))):
            text = None
    if text and reuse and not extra and not result["steps"][0].get("numbered"):
        candidate = reused(result, *reuse)
        if candidate:
            text = preferred(text, candidate)
    if text and extra:
        text = "@details " + brick.encode(extra).decode() + "\n" + text
    if text and result["next"]:
        text = f'@page {result["next"]} {result["total_rows"]}\n' + text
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
