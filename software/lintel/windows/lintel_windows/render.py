"""Model-facing text and JSON for Brick results.

Only the adapter creates control headers. All file and table content is data.
A None result asks the transport to use the existing JSON projection.
"""

import os
import re
from itertools import groupby

import windows_brick as brick

from .compact import PROJECTS, STEP, collection, dependencies, partial, project, relative, sliced
from . import diagnostics
from .presentation import CONTROL, UNSAFE, capabilities, fields, help_entry, safe, table, validation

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
            view = page if "groups" in page else project(page)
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
        if not safe(label) or label.startswith("@"):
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
                text = "@seen"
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
                return role, "@seen"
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
        if not safe(label) or label.startswith("@"):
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
    header = diagnostics.issue(warning)
    if not header:
        return None
    lines = [header]
    if warning.get("next"):
        lines.insert(0, f"@page {warning['next']} {warning['total']}")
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
        blocks.insert(0, f"@page {answers['next']} {answers['total']}")
    elif answers["pages_complete"]:
        blocks.append(f"Rows returned - {answers['total']} (all pages)")
    for number in sorted(groups.keys() | issues.keys()):
        label = f"@group {number}"
        if number in groups:
            group, branch, view = groups[number]
            if result.get("offset") or answers.get("next"):
                label += f" {group['offset']} {group['total']}"
        blocks.append(label)
        if number in issues:
            info = diagnostics.issue(issues[number])
            if not info:
                return None
            blocks.append(info)
            if number not in groups or not branch["items"]:
                continue
        data = render(branch, view) or brick.encode(view)
        if any(line.startswith((b"@group", b"@page")) for line in data.splitlines()):
            data = brick.encode(view)
        blocks.append(data.decode())
    return "\n".join(blocks).encode()


def detail_text(details):
    """Only summarise recognised annotations. Preserve everything else verbatim."""
    lines = []
    for info in details:
        words = []
        if info.get("scope") == "text_files":
            words.append(f"text files, {info['excluded_count']} excluded")
        if "totals_complete" in info:
            words.append("complete totals" if info["totals_complete"] else "incomplete totals")
        if info.get("exhausted") is False:
            words.append("more input possible")
        for key in ("demand", "deferred", "bare_calls", "digest"):
            if key in info:
                words.append(f"{key} {info[key]}")
        if not words or info.keys() - {"step", "scope", "totals_complete", "excluded_count", "exhausted",
                                      "demand", "deferred", "bare_calls", "digest"}:
            return brick.encode(details).decode()
        lines.append(f"Step {info['step']} - " + ", ".join(words))
    return "\n@details ".join(lines)


def listing_metadata(rows, cwd):
    # Each basename is implicit in the relative path. Revisions stay available
    # in full and in explicit projections (keep revision, etc.).
    expected = {"path", "name", "kind", "depth", "size", "modified", "hidden", "revision"}
    if any(set(r) != expected or r["path"].rsplit("/", 1)[-1] != r["name"] for r in rows):
        return None
    return table([dict(path=relative(r["path"], cwd), kind=r["kind"], depth=r["depth"], size=r["size"],
                       modified=r["modified"], hidden=r["hidden"]) for r in rows])


def operations(rows):
    if any(set(row) != {"id", "state", "exit", "sizes", "elapsed_ms", "truncated"}
           or set(row["sizes"]) != {"stdout", "stderr"} for row in rows):
        return None
    return table([dict(id=r["id"], state=r["state"], exit=r["exit"], ms=r["elapsed_ms"],
                       stdout_bytes=r["sizes"]["stdout"], stderr_bytes=r["sizes"]["stderr"],
                       truncated=r["truncated"]) for r in rows])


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
    if name == "session operations" and rows:
        return operations(rows)
    if name == "hash" and "items" in view:
        return table(view["items"])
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
        if name == "search":
            return "No matches"
        if name in SOURCE and result["schema"] == "line.v1":
            return "No lines"
        if name in ("list files", "list tiers", "session operations", "list windows tools"):
            return {"list files": "No files", "list tiers": "No tiers", "session operations": "No operations",
                    "list windows tools": "No explicit tool grants"}[name]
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
        return "\n".join(f'{r["line"]} - {r["text"]}' for r in rows)
    if last["code"] == "compared" and all(set(r) - {"revision"} == {"path", "state", "diff"} for r in rows):
        if len(rows) == 1 and rows[0]["state"] == "unchanged":
            return "Unchanged"
        if all(r["diff"] and safe(r["path"]) for r in rows):
            return "".join(r["state"] + " " + relative(r["path"], cwd) + "\n" +
                           r["diff"].split("\n", 2)[2] for r in rows)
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
            view = dict(view, step=steps[end - 1]["step"], skipped_steps=dependencies(steps[end:]))
    if diagnostics_text := diagnostics.failure(result, view if view is result else filter_hint(view)):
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


def batch(result, reuse):
    parts = []
    answers = collection(result, parts)
    if answers is None:
        return None
    if isinstance(answers, dict) and "issues" in answers:
        return problem_batch(result, answers, parts) or brick.encode(filter_hint(answers))
    plain = brick.encode(answers)
    if result["status"] != "ok":
        return plain
    text = group_text(result, parts, answers, reuse)
    if text is None:
        return plain
    choices = [plain, text]
    # Replacing a few lines in one group can force a later search to
    # repeat them. Compare whole replies using the same evaluated rows.
    if (reuse and not isinstance(answers, dict) and b"\n@reuse\n" in text
            and any(r["code"] in ("sites", "trace", "behavior") for r, _ in parts[1:])):
        standalone = group_text(result, parts, answers, None)
        if standalone:
            choices.insert(1, standalone)
    return min(choices, key=lambda b: cost(b.decode()) + (3 if b == plain else 0))


def group_text(result, parts, answers, reuse):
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
        if any(line.startswith((b"@group", b"@page")) for line in data.splitlines()):
            return None
        if isinstance(answers, dict):
            group = answers["groups"][number - 1]
            header = f'@group {group["group"]} {group["offset"]} {group["total"]}'
        else:
            header = f"@group {number}"
        blocks.append(header.encode() + b"\n" + data)
    return b"\n".join(blocks)


def reused(result, inspections, current, previous, cache):
    """Render exact references only when requested and cheaper than the original."""
    from .inspections import source_rows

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
    if any(not safe(relative(r["path"], cwd)) or relative(r["path"], cwd).startswith("@")
           or r.get("text", "").startswith(("@seen", "@page", "@reuse", "@group"))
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
        return "@reuse\n" + text if text else None
    alternative = None
    if result["schema"] == "match.v1" and hits and all("before" in r and "after" in r for r in hits):
        # The positions belong to the new query. Only the source text can
        # be shared, and a whole window must still account for its context.
        if len(seen) == len(rows) and all(not r["before"] and not r["after"] for r in hits):
            positions = locations(hits, cwd)
            if positions:
                alternative = "@reuse\n@seen text for listed matches\n" + positions
        elif len(seen) < len(rows):
            window = matches(hits, cwd, seen)
            if window:
                alternative = "@reuse\n" + window
    if result["schema"] == "line.v1" and len(seen) < len(rows):
        # A range read after a search often alternates fresh and known
        # lines. Name the file once and mark each gap in its original place.
        path, start = rows[0]["path"], rows[0]["line"]
        if all(r["path"] == path and r["line"] == start + i for i, r in enumerate(rows)):
            block = ["@reuse", f'{relative(path, cwd)} {start}-{rows[-1]["line"]}']
            for known, group in groupby(rows, key=lambda r: (path, r["line"]) in seen):
                if known:
                    block.append("@seen " + ranges(r["line"] for r in group))
                else:
                    block.extend(r["text"] for r in group)
            return "\n".join(block)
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
            label = relative(path, cwd)
            numbers = (row["line"] for row in group)
            if result["schema"] == "match.v1":
                out.append(f"@seen {label} " + ranges(numbers))
            else:
                # Source and definition blocks retain one header per excerpt.
                out.extend(f"@seen {label} {a}-{b}" for a, b in line_runs(numbers))
        else:
            block = context_rows(group, cwd, "signatures")
            if not block:
                return None
            out.append(block)
    text = "\n".join(out)
    return preferred(text, alternative) if alternative else text


def render(result, view, reuse=None):
    if "groups" in result:
        return batch(result, reuse)
    if result["status"] != "ok":
        if problem := diagnostics.syntax(result):
            return problem
        warning = partial(result)
        if warning:
            return partial_text(result, warning) or brick.encode(warning)
        return error_view(result, view)
    if view is result:
        return None
    if "code" in view:
        if "pages_complete" in view:
            return partial_text(result, view)
        return None
    if "change" in view:
        if result.get("offset") or result.get("next") or not result["complete"]:
            return None
        return diagnostics.edit(view, result["cwd"])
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
        if (not detail.keys() - {"step", "scope", "excluded_count", "totals_complete", "exhausted"}
                and detail.get("scope") == "text_files" and "excluded_count" in detail):
            continue
        if detail.keys() == {"step", "snapshot"} and isinstance(detail["snapshot"], dict):
            continue
        if result["code"] == "trace" and detail.keys() == {"step", "bare_calls"}:
            continue
        if (result["steps"] and result["steps"][0]["code"] == "catalogue" and "digest" in detail
                and not detail.keys() - {"step", "digest", "demand", "deferred", "exhausted"}):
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
    if (text and reuse and not result["steps"][0].get("numbered")
            and all(detail.keys() == {"step", "bare_calls"} for detail in extra)):
        candidate = reused(result, *reuse)
        if candidate:
            # Cross-referencing a short guard or call can cost a follow-up.
            text = preferred(text, candidate, 48 if result["code"] in ("trace", "sites") else 4)
    if text and extra:
        text = "@details " + detail_text(extra) + "\n" + text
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
