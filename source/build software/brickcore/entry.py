"""Adapters for Brick's shipped entry point, its GUI and existing service handlers."""

import contextlib
import io
import json
import os
import sys
import time
from pathlib import Path

from .context import LIMITS, Fault, encode, result
from .protocol import Engine, events


def legacy(ctx, name, args):
    """Call a registered handler with its original vector; never evaluate a line."""
    host = ctx.host
    host.loadbrickservices()
    spec = host.directivespec(name)
    if not spec or not ctx.gui and not spec.get("headless"):
        raise Fault("graphical_only")
    if not ctx.gui and name in ("change master password", "change master name", "wait for", "follow log"):
        raise Fault("interactive_input_required")
    if name == "read" and args == ["-"]:
        raise Fault("input_required")
    if ctx.gui and name == "clear":
        spec["handler"](args)
        return result(code="cleared")
    before = host.SCROLL, host.STYLES, host.DIRECTIVEACTIVE, host.DIRECTIVEFAILED
    cwd, stdout, stderr = os.getcwd(), io.StringIO(), io.StringIO()
    try:
        host.SCROLL = host.GenerationDeque(maxlen=host.SCROLL_MAX)
        host.STYLES = host.GenerationDeque(maxlen=host.SCROLL_MAX)
        host.DIRECTIVEACTIVE, host.DIRECTIVEFAILED = True, False
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            os.chdir(ctx.cwd)
            response = host.directiveresult(spec["handler"](args), name)
        lines = list(host.SCROLL) + stdout.getvalue().splitlines()
        status = "ok" if response["ok"] else "failed"
        if host.SCROLL.dropped and status == "ok":
            status = "partial"
        return result(
            response["items"] or [{"text": s} for s in lines],
            response["code"],
            status=status,
            schema="legacy",
            dropped=host.SCROLL.dropped,
            data=response["data"],
            diagnostics=stderr.getvalue()[:1024],
        )
    finally:
        os.chdir(cwd)
        host.SCROLL, host.STYLES, host.DIRECTIVEACTIVE, host.DIRECTIVEFAILED = before


def create(host, gui):
    engine = Engine(host=host, gui=gui)
    ctx = engine.ctx
    ctx.legacy = lambda name, args: legacy(ctx, name, args)
    return engine


def tier_listing(reply):
    last = next((s for s in reversed(reply["steps"]) if s["status"] != "skipped"), {})
    return (
        last.get("directive") in ("open tier", "expose tier", "open tiers", "expose tiers")
        and last.get("code") == "listed"
    )


def human_reply(engine, reply):
    # Join the pages before grouping names. The JSON protocol keeps its
    # original order, fields and page boundaries.
    if engine.ctx.gui and not tier_listing(reply):
        return reply
    while reply["next"]:
        page = engine.run(op="page", cursor=reply["next"])
        if page["status"] != "ok":
            return page
        reply["items"].extend(page["items"])
        reply.update(
            next=page["next"], complete=page["complete"], rows=len(reply["items"]), reason=page["reason"]
        )
    return reply


def display_rows(reply):
    """Format known schemas. Arbitrary file data never becomes display instructions."""
    schema = reply.get("schema", "").split(".")[0]
    if schema == "collection":
        offset = reply.get("offset", 0)
        for group in reply["groups"]:
            start = group["offset"] - offset
            end = start + group["rows"]
            if end <= 0 or start >= len(reply["items"]):
                continue
            steps = reply["steps"][group["first_step"] - 1 : group["last_step"]]
            if group["rows"]:
                yield "> " + " then ".join(s["directive"] for s in steps)
                yield from display_rows(
                    {
                        "schema": group["schema"],
                        "steps": steps,
                        "items": reply["items"][max(0, start) : end],
                    }
                )
        return
    last = next((s for s in reversed(reply["steps"]) if s["status"] != "skipped"), {})
    if schema == "difference" and last.get("directive") == "compare" and "equal" in last:
        yield "> " + last["kind"] + (" are identical" if last["equal"] else " are different")
        for row in reply["items"]:
            if "right" in row:
                if row.get("diff"):
                    yield row["diff"].rstrip("\n")
                elif row.get("diff_omitted"):
                    yield "> diff omitted for files over 256 KiB"
            else:
                yield row["state"] + "  " + row["path"]
        return
    if schema == "path" and tier_listing(reply):
        # JSON stays in traversal order. Group siblings across all pages
        # for the USB's depth-first, tier-first presentation.
        children = {}
        for row in reply["items"]:
            parent = row["path"].rpartition("/")[0] if row["depth"] > 1 else None
            children.setdefault(parent, []).append(row)

        def tree(parent):
            siblings = children.get(parent, ())
            for row in sorted(siblings, key=lambda item: (item["kind"] != "tier", item["name"].casefold())):
                yield "  " * (row["depth"] - 1) + row["name"]
                if row["kind"] == "tier":
                    yield from tree(row["path"])

        for index, line in enumerate(tree(None)):
            if index == 2000 and last["directive"] in ("open tiers", "expose tiers"):
                yield "> stopped after 2000 items"
                break
            yield line
        return
    for row in reply["items"]:
        if not isinstance(row, dict):
            yield json.dumps(row, ensure_ascii=False, default=str)
        elif schema == "schema" and "usages" in row:
            yield row["description"]
            yield from row["usages"]
            if row["clauses"]:
                yield "Optional endings   " + "   ·   ".join(c["form"] for c in row["clauses"])
            yield "Examples"
            for sample in row["examples"]:
                yield "  " + sample
        elif schema == "schema" and "name" in row:
            yield row["name"] + ("" if row["available"] else "  (unavailable here)")
        elif schema == "change" and "action" in row:
            action = row["action"]
            if last["code"] == "committed":
                action = {"create": "created", "replace": "updated", "remove": "removed"}.get(action, action)
            yield action + "  " + row["path"]
            if row.get("diff"):
                yield row["diff"].rstrip("\n")
        elif schema == "match" and "line" in row:
            yield f"{row['path']}  line {row['line']}, column {row['column']}"
            for context in row["before"]:
                yield "    " + context
            yield "  > " + row["text"]
            for context in row["after"]:
                yield "    " + context
        elif schema == "path" and "path" in row and last.get("directive") != "show details":
            path = row["path"]
            yield path + "/" if row.get("kind") == "tier" and not path.endswith("/") else path
        elif schema == "operation" and "state" in row:
            yield "  ".join(str(row[k]) for k in ("id", "name", "state") if k in row) + (
                "  exit " + str(row["exit"]) if row.get("exit") is not None else ""
            )
        elif schema in ("line", "text", "log", "legacy") and "text" in row:
            prefix = str(row["line"]) + "  " if last.get("numbered") and "line" in row else ""
            if row.get("stream") == "stderr":
                prefix = "stderr  "
            yield prefix + str(row["text"])
        elif len(row) == 1:
            yield str(next(iter(row.values())))
        else:
            yield "  ".join(f"{k} {v}" for k, v in row.items() if v is not None)


# Preserve the original Brick category order, followed by the newer families.
HELP_ORDER = (
    "tiers",
    "files",
    "inspection",
    "development",
    "media",
    "operations",
    "networking",
    "python",
    "rubbish",
    "system",
    "language",
    "records",
    "jobs",
    "projects",
    "archives",
    "repositories",
    "recipes",
)


def help_lines(ctx, reply, columns):
    """Recreate Brick's three-column guide from the same specs as the parser.

    Only presentation expands a category into rows. Protocol callers still get
    compact categories, paged catalogue records and exact per-directive schemas.
    """
    from textwrap import wrap

    from .executor import available
    from .guide import brief

    columns = max(24, columns)
    rows = reply["items"]
    if reply["code"] == "help":
        for row in rows:
            title = row["name"]
            if row["aliases"]:
                title += "  (" + ", ".join(row["aliases"]) + ")"
            if not row["available"]:
                title += "  (unavailable here)"
            yield title, True
            for line in display_rows({**reply, "items": [row]}):
                for part in wrap(line, width=columns, subsequent_indent="  ", break_on_hyphens=False):
                    yield part, line == "Examples"
        return

    categories = dict.fromkeys(HELP_ORDER)
    names = None if reply["code"] == "categories" else {row["name"] for row in rows}
    for spec in ctx.language.specs.values():
        if names is not None and spec.name not in names:
            continue
        if not categories.get(spec.category):
            categories[spec.category] = []
        summary = brief(spec)
        if not available(ctx, spec):
            summary += " (unavailable here)"
        categories[spec.category].append((spec.name, ", ".join(spec.aliases), summary))
    yield "> available directives", False
    for category, records in categories.items():
        if not records:
            continue
        yield "", False
        yield category, True
        yield "", False
        headings = ("directive", "aliases", "description")
        first = max(len(headings[0]), *(len(row[0]) for row in records))
        second = max(len(headings[1]), *(len(row[1]) for row in records))
        indent = first + second + 4
        # In a very narrow split, put the explanation on its own indented
        # line. Reflow words without letting them drift under the aliases.
        stacked = columns - indent < 21
        for index, (name, aliases, detail) in enumerate([headings, *records]):
            label = f"{name:<{first}}  {aliases:<{second}}"
            if stacked:
                for part in wrap(label.rstrip(), columns):
                    yield part, not index
                for part in wrap(detail, columns - 2, break_on_hyphens=False):
                    yield "  " + part, not index
            else:
                for number, part in enumerate(wrap(detail, columns - indent, break_on_hyphens=False)):
                    yield (" " * indent if number else label + "  ") + part, not index
            if not index:
                yield "", False
    yield "", False


def render(host, reply, *, context=None, columns=110):
    """GUI rendering never participates in deciding success."""
    if reply.get("pending_changes"):
        host.guiprint("> interrupted changes · list changes or recover changes", colour=host.ERRORCOLOUR)
    if (
        context is not None
        and reply["status"] == "ok"
        and len(reply["steps"]) == 1
        and reply["steps"][0]["directive"] == "help"
        and reply["code"] in ("categories", "catalogue", "help")
    ):
        for text, bold in help_lines(context, reply, columns):
            host.guiprint(text, bold=bold)
    else:
        for text in display_rows(reply):
            host.guiprint(text)
    for step in reply["steps"]:
        if step.get("plan"):
            host.guiprint("> plan " + step["plan"])
        if step.get("change"):
            host.guiprint("> change " + step["change"])
        if step["code"] == "different" and step["directive"] == "compare" and step is reply["steps"][-1]:
            continue
        if step["status"] != "ok":
            problem = step.get("message") or step["code"].replace("_", " ")
            if step.get("path"):
                problem += "  " + step["path"]
            host.guiprint(
                "> " + step["directive"] + "  " + problem,
                colour=host.ERRORCOLOUR if step["status"] != "skipped" else host.TEXTCOLOUR,
            )
    if reply["status"] != "ok" and not reply["steps"]:
        host.guiprint(
            "> " + (reply.get("message") or reply["code"].replace("_", " ")), colour=host.ERRORCOLOUR
        )
    elif (
        not reply["items"]
        and reply["status"] == "ok"
        and reply["code"] not in ("cleared", "equal")
        and not (reply["steps"] and reply["steps"][-1]["directive"] == "follow log")
        and not tier_listing(reply)
    ):
        host.guiprint("> " + reply["code"].replace("_", " "))
    if reply["next"]:
        host.guiprint("> read next page of " + reply["next"])


def gui(engine, text, *, call=None):
    ctx = engine.ctx
    host = ctx.host
    ctx.cwd = Path.cwd()
    if call is None:
        reply = engine.run(text)
    else:
        reply = engine.run(op="call", call=call)
    if ctx.cwd != Path.cwd():
        os.chdir(ctx.cwd)
        host.DRIVENUMBER = ctx.drive(ctx.cwd)
    width = getattr(getattr(host, "gfx", None), "_xres", 0)
    margin = sum(getattr(host, key, 0) for key in ("LEFTPAD", "SCROLLBAR_WIDTH", "SCROLLBAR_MARGIN"))
    columns = (width - margin) // max(1, getattr(host, "SPACEW", 1)) if width else 110
    reply = human_reply(engine, reply)
    render(host, reply, context=ctx, columns=columns)
    return {"ok": reply["status"] == "ok", "code": reply["code"], "data": reply, "items": reply["items"]}


def execute(engine, text, *, setup_ms=None):
    with contextlib.redirect_stdout(sys.stderr):
        reply = engine.run(text)
    reply.update(
        import_ms=getattr(engine.ctx.host, "BRICKIMPORTMS", None),
        setup_ms=setup_ms,
        format=2,
        passed=reply["status"] == "ok",
    )
    if reply["next"]:
        reply.update(next=None, reason="use_session_for_paging", passed=False)
        if reply["status"] == "ok":
            reply.update(status="partial", code="session_required_for_paging")
    print(json.dumps(reply, ensure_ascii=True, separators=(",", ":"), default=str))
    if reply["passed"]:
        return 0
    if not reply["steps"] and reply["status"] == "failed":
        return 2
    return {"denied": 3, "timed_out": 4, "cancelled": 5, "needs_approval": 6}.get(reply["status"], 1)


def dispatch(session, engine, frame):
    encoded_bytes, encode_ns = 0, 0

    def send(value):
        nonlocal encoded_bytes, encode_ns
        if value["terminal"]:
            value["encode_before_final_ms"] = round(encode_ns / 1e6, 3)
            value["bytes_before_final"] = encoded_bytes
        started_ns = time.perf_counter_ns()
        raw = encode(value)
        encoded_bytes += len(raw) + 1
        encode_ns += time.perf_counter_ns() - started_ns
        print(raw.decode(), file=session.output, flush=True)

    identity = frame.get("id")
    started = False

    def start():
        nonlocal started
        send({"v": 2, "id": identity, "kind": "started", "terminal": False, "seq": 0})
        started = True

    sent = size = 0
    seq = 1

    def on_log(row):
        # Stream the first page with the same size and fragmentation rules
        # as a normal reply. Later pages remain available through the cursor.
        nonlocal sent, size, seq
        size += len(encode(row)) + 1
        if sent >= frame.get("page_rows", LIMITS["page_rows"]) or (sent and size > LIMITS["page"]):
            return
        chunk = {"id": identity, "schema": "log.v1", "items": [row], "offset": sent}
        for event in events(chunk, seq=seq):
            if not event["terminal"]:
                send(event)
                seq += 1
        sent += 1

    reply = engine.request(frame, on_start=start, on_log=on_log)
    if not started:
        start()
    if sent:
        # A cancellation after live output must still acknowledge those rows.
        reply = dict(reply, items=[], rows=sent)
    for event in events(reply, seq=seq):
        send(event)
    return reply["code"] != "closed"
