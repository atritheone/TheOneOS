"""Bounded, per-connection snapshots of fully delivered read results."""

import copy
import json
import time
from collections import Counter, OrderedDict

import windows_brick as brick
from windows_brick import Fault, encode, result

from . import context

SOURCES = {
    "read", "list files", "list tiers", "search", "search files", "search names", "search tiers",
    "show outline of", "show dependencies of", "find references to", "find definition", "find callers of",
    "read definition", "read method", "read class", "read context for", "show signatures of",
    "show public definitions in", "hash", "check syntax", *context.BEHAVIOR,
}
COMPARE = {
    **{"read changes to " + k: "read " + k for k in ("definition", "method", "class")},
    **{"show changes to " + k + " of": "show " + k + " of" for k in ("outline", "dependencies")},
}
HELP = {
    "combined": ["in FILE show signatures and dependencies", "in PATH show largest 10 files and total size",
                 "list files in DIR recursively matching *.py then summarize count and total size and largest 3",
                 "inspect NAME in FILE including callers and conditions",
                 "inspect NAME in FILE including calls and error handling",
                 "show calls and return statements of NAME in FILE",
                 "search TERM in PATH giving locations and enclosing definitions",
                 "search TERM in PATH giving matches and counts by file",
                 "find callers of NAME in PATH giving signatures and counts",
                 "find references to NAME in PATH grouped by file",
                 "read FILE as csv then summarize total price and count where price exceeds 30",
                 "verify change ID checking syntax and showing affected definitions",
                 "show differences and affected definitions for change ID"],
    "behavior": ["show calls made by NAME in FILE", "show conditions in NAME in FILE",
                 "show return statements of NAME in FILE", "show error handling in NAME in FILE",
                 "show assignments to FIELD in FILE", "show uses of FIELD in NAME in FILE"],
    "code": ["trace TERM in DIR", "search TERM in DIR giving sites", "search TERM in DIR giving counts by file",
             "inspect NAME in FILE including callers", "show signatures of *name* in PATH", "help behavior",
             "read definition NAME in FILE giving updates",
             "search TERM in PATH giving implementations", "find callers of NAME in PATH giving definitions"],
    "reuse": ["read definition NAME in FILE if changed", "from last result then count",
              "read FILE as csv then remember as X without output", "check value X", "refresh value X"],
    "edit": ['replace "OLD" with "NEW" in FILE expecting 1 match showing differences',
             'replace "OLD" with "NEW" in FILE.py at line 10 checking syntax showing differences',
             'replace "OLD" with "NEW" in FILE.py checking syntax showing differences', "check syntax FILE",
             "show differences for change ID", "verify change ID checking syntax", "undo change ID"],
    "changes": ["read changes to definition NAME in FILE", "search TERM in PATH giving changes",
                "verify change ID checking syntax", "show affected definitions for change ID"],
    "analysis": ["list files then count", "read FILE as csv then summarize count and total price",
                 "read FILE as csv then summarize by region giving count where status is open and price exceeds 30",
                 "from X if current then sum price"],
}


def difference(old, new, schema, label):
    if schema == "line.v1":
        before, after = (''.join(r["text"] + "\n" for r in rows).encode() for rows in (old, new))
        row = brick.text_difference(label, before, after)
        row.update(previous_line=old[0]["line"], line=new[0]["line"],
                   state="moved" if before == after else "changed")
        return [row]
    # Compare multisets, retaining duplicates and the order of both sides.
    changes = []
    for kind, source, other in (("removed", old, new), ("added", new, old)):
        available = Counter(map(encode, other))
        for row in source:
            key = encode(row)
            if available[key]:
                available[key] -= 1
            else:
                changes.append({"state": kind, "row": row})
    return changes or [{"state": "reordered", "rows": new}]


def complete(response):
    return response["status"] == "ok" and all(
        s["status"] == "ok" and not s.get("skipped") and not s.get("limited")
        and s.get("exhausted") is not False for s in response["steps"]
    )


class Inspections:
    def __init__(self):
        self.history = OrderedDict()
        self.sources = {}
        self.index = context.Index()
        self.last = None
        self.size = 0
        self.defer = False
        self.pending = None
        self.hits = None
        self.positions = None
        self.by_source = {}

    def capture(self, row):
        """Keep positions for implementation searches only while rendering the request."""
        if self.hits is not None:
            if len(self.hits) >= 1024:
                self.hits = None
            else:
                self.hits.append({k: row[k] for k in ("path", "line", "column", "end_column", "byte_column")
                                  if k in row})

    def previous_lines(self, current, rows):
        """Compare only delivered, same-revision lines at their exact locations."""
        versions = current["versions"]
        wanted = {(r["path"], r["line"]): r["text"] for r in rows if "text" in r}
        seen = set()
        candidates = set()
        bounds = {}
        for path, line in wanted:
            lo, hi = bounds.get(path, (line, line))
            bounds[path] = min(lo, line), max(hi, line)
        for label, (lo, hi) in bounds.items():
            for uid, (start, end) in self.by_source.get((label, versions.get(label)), {}).items():
                if start <= hi and lo <= end:
                    candidates.add(uid)
        for uid in reversed(self.history):
            if uid not in candidates:
                continue
            saved = self.history[uid]
            prior = saved["versions"]
            for r in source_rows(json.loads(saved["rows"]), saved.get("path")):
                path = r["path"]
                key = path, r["line"]
                if (path in versions and prior.get(path) == versions[path] and "text" in r
                        and wanted.get(key) == r["text"]):
                    seen.add(key)
            if len(seen) == len(wanted):
                break
        return seen

    def commit(self, uid, saved):
        if self.defer:
            self.pending = uid, saved
            return
        if isinstance(saved, list):
            for number, branch in enumerate(saved):
                self.commit((uid, number), branch)
            self.last = None
            return
        self.last = uid
        size = len(saved["rows"])
        while self.history and (len(self.history) >= 128 or self.size + size > 8 * 1024 * 1024):
            old, entry = self.history.popitem(last=False)
            self.size -= len(entry["rows"])
            for key in entry.get("versions", {}).items():
                self.by_source[key].pop(old, None)
                if not self.by_source[key]:
                    del self.by_source[key]
        if not saved["rows"]:
            saved = dict(saved, versions={})
        for key in saved.get("versions", {}).items():
            self.by_source.setdefault(key, {})[uid] = saved["ranges"][key[0]]
        self.history[uid] = dict(saved, time=time.monotonic())
        self.history[uid].pop("hits", None)
        self.size += size

    def delivered(self, cursor, success):
        pending, self.pending = self.pending, None
        if not success and cursor:
            cursor["inspection"] = None
        if success and pending:
            self.commit(*pending)

    def prepare(self, ctx, steps, response):
        """Compute deltas before paging. Publication waits for the last page."""
        self.last = None
        first = steps[0]
        original = COMPARE.get(first.name, first.name)
        if (not complete(response) or any(s.get("deferred") for s in response["steps"])
                or any("complete_lines" in step.args for step in steps)):
            return None
        if "groups" in response:
            # A batch is addressable as a receipt, not a single typed stream.
            # Publish independent query baselines together after its final page.
            saved = []
            for group in response["groups"]:
                i, end = group["first_step"] - 1, group["last_step"]
                if end != i + 1 or steps[i].name not in SOURCES:
                    continue
                start = group["offset"]
                branch = dict(group, steps=response["steps"][i:end], cwd=response["cwd"],
                              items=response["items"][start:start + group["rows"]])
                entry = self.prepare(ctx, steps[i:end], branch)
                if entry:
                    entry["first_step"] = i + 1
                    saved.append(entry)
            return saved
        if original not in SOURCES:
            return None
        if steps[-1].name == "remember as":
            name = steps[-1].args["name"]
            chain = steps[:-1]
            # Keep a replay recipe only for deterministic, read-only file queries.
            if (first.name in SOURCES and all(s.spec.effect == "read" and
                    s.link in ("start", "then") and not {"reference", "each", "conditional", "delta", "updates"} & s.args.keys()
                    and (s is first or s.spec.family == "records" and "value" not in s.name and s.name != "from")
                    for s in chain)):
                self.sources[name] = (ctx.display(), copy.deepcopy(chain))
            return None
        if any(s.spec.effect != "read" or s.link not in ("start", "then", "also") for s in steps):
            return None
        args = {k: v for k, v in first.args.items() if k not in ("conditional", "delta", "updates")}
        delta = first.name in COMPARE or first.args.get("delta")
        updates = first.args.get("updates")
        conditional = first.args.get("conditional") and first.name != "read"
        if response["code"] == "not_modified":
            return None
        scope = (response["cwd"], original, sorted(args.items()), response["schema"],
                 response["steps"][0].get("path"))
        key = brick.digest(encode(scope)) if len(steps) == 1 else None
        prior = None
        if delta or conditional or updates:
            prior = max((v for v in self.history.values() if v["key"] == key),
                        key=lambda v: v["time"], default=None)
            if prior and not prior["rows"]:
                prior = None
        raw = encode(response["items"])
        saved = dict(key=key, rows=raw, schema=response["schema"])
        if self.positions and first.span in self.positions:
            saved["hits"] = self.positions[first.span]
        large = len(raw) > 256 * 1024
        if large:
            if delta:
                raise Fault("snapshot_too_large", "Narrow the selection or request the complete result.")
            # Publish an unavailable marker only when the large read finishes.
            # An older, smaller baseline must not survive as the latest version.
            if not key:
                return None
            saved["rows"] = b""
        elif prior and prior["rows"] == raw:
            response.update(items=[], code="not_modified")
            response["steps"][0].update(code="not_modified", rows=0)
        elif delta or (updates and prior):
            if not prior:
                raise Fault("snapshot_unavailable", "Read the same selection first.")
            rows = difference(json.loads(prior["rows"]), response["items"], response["schema"], args.get("path", "."))
            candidate = dict(response, items=rows, code="differences", schema="difference.v1",
                             steps=[dict(response["steps"][0], code="differences", rows=len(rows))])
            if not updates or (not any(r.get("diff_omitted") for r in rows)
                               and delivery_cost(candidate) < delivery_cost(response)):
                response.update(candidate)
        elif prior and response["schema"] == "line.v1":
            old, new = json.loads(prior["rows"]), response["items"]
            if [r["text"] for r in old] == [r["text"] for r in new] and new:
                response.update(items=[dict(state="moved", path=args["path"], line=new[0]["line"],
                                            end_line=new[-1]["line"])], code="relocated", schema="difference.v1")
                response["steps"][0].update(code="relocated", rows=1)
        if (self.defer and len(steps) == 1 and response["items"]
                and response["schema"] in ("line.v1", "context.v1", "match.v1")
                and response["code"] in ("read", "context", "selections", "behavior", "searched", "trace", "sites")):
            path = response["steps"][0].get("path")
            labels = {r.get("path", path) for r in response["items"] if "text" in r}
            if labels and None not in labels and len(labels) <= 256:
                versions = {}
                names = {label.rsplit("/", 1)[-1] for label in labels}
                for file, stamp in ctx.versions.items():
                    if stamp and file.name in names and (label := ctx.display(file)) in labels:
                        versions[label] = stamp
                        if len(versions) == len(labels):
                            break
                if versions:
                    ranges = {}
                    for row in response["items"]:
                        if "text" in row:
                            label = row.get("path", path)
                            line = row["line"]
                            lo, hi = ranges.get(label, (line, line))
                            tail = row.get("after", row.get("continuation", ()))
                            ranges[label] = (min(lo, line - len(row.get("before", ()))),
                                             max(hi, line + len(tail)))
                    saved.update(versions=versions, path=path, ranges=ranges)
        return saved

    def value(self, ctx, name, a):
        if name == "from" and not a.get("current"):
            uid = self.last if a.get("last") else a["target"]
            saved = self.history.get(uid)
            if saved is None or not saved["rows"]:
                raise Fault("snapshot_unavailable")
            self.history.move_to_end(uid)
            return result(json.loads(saved["rows"]), "snapshot", schema=saved["schema"].removesuffix(".v1"),
                          snapshot=uid, age_seconds=int(time.monotonic() - saved["time"]))
        key = a["name"]
        if key not in ctx.values:
            raise Fault("unknown_value")
        if key not in self.sources:
            raise Fault("source_unavailable")
        cwd, steps = self.sources[key]
        if cwd != ctx.display():
            raise Fault("cwd_mismatch")
        # Isolate chain-local dispatch state, but charge all I/O to the parent request.
        local = copy.copy(ctx)
        local.versions, local.links, local.row_event = {}, {}, None
        try:
            fresh = brick.chain(local, steps)
        finally:
            ctx.bytes, ctx.entries = local.bytes, local.entries
        if not complete(fresh) or any(s.get("deferred") for s in fresh["steps"]):
            raise Fault("refresh_failed", outcome=fresh["code"], steps=fresh["steps"])
        ctx.recheck(local.versions)
        for path, stamp in local.versions.items():
            ctx.record(path, stamp)
        current = encode(ctx.values[key]) == encode(fresh["items"])
        if name == "check value":
            return result([dict(current=current)], "checked")
        if name == "refresh value":
            ctx.incoming_schema = fresh["schema"].removesuffix(".v1")
            ctx.keep(key, fresh["items"])
            self.sources[key] = cwd, steps
            return result([dict(saved=key, rows=len(fresh["items"]))], "refreshed")
        if not current:
            raise Fault("stale_value", "Use refresh value " + key)
        return result(ctx.values[key], "current", schema=ctx.value_schemas[key])

    def provide(self, ctx, step, a, incoming):
        name = step.name
        if name == "forget value":
            self.sources.pop(a["name"], None)
        if name == "help" and a.get("topic") in HELP:
            return result([{"example": s} for s in HELP[a["topic"]]], "examples")
        if name in ("check value", "refresh value", "from"):
            return self.value(ctx, name, a)
        if name in COMPARE:
            return brick.perform_projects(ctx, COMPARE[name], a, incoming)
        if name in context.BEHAVIOR:
            return context.behavior(ctx, self.index, name, a)
        if name in ("read context for", "show signatures of", "show public definitions in"):
            return context.inspect(ctx, self.index, name, a)
        if name == "search" and (a.get("trace") or a.get("sites")):
            from .tracing import evidence
            return evidence(ctx, self.index, a)
        if name in ("search", "find callers of") and (a.get("implementations") or a.get("signatures")):
            self.hits = [] if self.positions is not None and a.get("implementations") else None
            try:
                answer = context.matches(ctx, self.index, name, a)
                if self.hits and len(encode(self.hits)) <= 128 * 1024:
                    self.positions[step.span] = self.hits
                return answer
            finally:
                self.hits = None
        if name in ("verify change", "show affected definitions for change"):
            return context.verify(ctx, name, a)
        return NotImplemented


def source_rows(rows, path):
    """Expand search windows without duplicating overlapping source lines."""
    seen = set()
    for row in rows:
        if "before" in row or "continuation" in row:
            before = row.get("before", ())
            text = [*before, row["text"], *row.get("after", row.get("continuation", ()))]
            for n, line in enumerate(text, row["line"] - len(before)):
                key = row["path"], n
                if key not in seen:
                    seen.add(key)
                    yield dict(path=row["path"], line=n, text=line)
        elif "name" in row:
            yield dict(path=path, line=row["line"], text=row["text"])
        else:
            yield row


def delivery_cost(response):
    """Compare equivalent updates using the same representations as MCP auto."""
    from .compact import project
    from .render import render, cost

    view = project(response)
    return cost((render(response, view) or encode(view)).decode())
