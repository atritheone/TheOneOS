"""Tiers, exact byte/line windows, search, metadata and comparisons."""

import base64
import difflib
import fnmatch
import hashlib
import os
import re
import stat
import time
from bisect import bisect_left
from collections import OrderedDict, deque
from datetime import UTC, datetime
from itertools import islice

from .context import (
    LIMITS,
    Fault,
    result,
    revision,
    seconds,
    stamp,
    statkey,
)


def sorted_entries(ctx, root):
    ctx.authorize(root)
    ctx.record(root)
    children = []
    omit = getattr(ctx, "omit_entry", None)
    with os.scandir(root) as scan:
        for entry in scan:
            ctx.tick(count=1)
            if omit and omit(root, entry):
                continue
            if root != ctx.state_parent or not ctx.private(root / entry.name):
                children.append(entry.name)
    return sorted(children, key=lambda s: (s.casefold(), s))


def walk(ctx, root, args, *, recursive=False, kind=None, fold_names=False):
    """One bounded, stable traversal shared by all providers."""
    depth = args.get("depth", 128 if recursive or args.get("recursive") else 1)
    if depth == 0:
        return
    hidden = args.get("hidden", False)
    include, exclude = args.get("matching"), args.get("except")
    if fold_names and include:
        include = include.casefold()
    stack = [(root, 0)]
    while stack:
        folder, level = stack.pop()
        children = []
        for name in sorted_entries(ctx, folder):
            if not hidden and name.startswith("."):
                continue
            child = folder / name
            rel = child.relative_to(root).as_posix() if exclude or include and "/" in include else name
            if exclude and (fnmatch.fnmatchcase(rel, exclude) or fnmatch.fnmatchcase(rel + "/", exclude)):
                continue
            info = ctx.metadata(child)
            if stat.S_ISDIR(info.st_mode):
                item_kind = "tier"
                if level + 1 < depth:
                    children.append((child, level + 1))
                elif depth == 128 and not args.get("depth"):
                    raise Fault("limit_exceeded", "Tier nesting exceeds 128 levels.")
            elif stat.S_ISREG(info.st_mode):
                item_kind = "file"
            else:
                item_kind = "special"
            if kind and item_kind != kind:
                continue
            if include:
                subject = rel if "/" in include else name
                if not fnmatch.fnmatchcase(subject.casefold() if fold_names else subject, include):
                    continue
            yield child, item_kind, level + 1, info
        stack.extend(reversed(children))


def path_row(ctx, path, kind=None, depth=0, info=None, *, fields=None):
    info = info or path.stat(follow_symlinks=False)
    key = ctx.record(path, statkey(info))
    if not kind:
        kind = "tier" if stat.S_ISDIR(info.st_mode) else "file" if stat.S_ISREG(info.st_mode) else "special"
    # Keep the same version guards even for a zero-column count. This only
    # skips formatting values the very next consumer cannot observe.
    if fields is not None and not fields:
        return {}
    row = {}
    if fields is None or "path" in fields:
        row["path"] = ctx.display(path)
    if fields is None or "name" in fields:
        row["name"] = path.name
    if fields is None or "kind" in fields:
        row["kind"] = kind
    if fields is None or "depth" in fields:
        row["depth"] = depth
    if fields is None or "size" in fields:
        row["size"] = info.st_size if kind == "file" else 0
    if fields is None or "modified" in fields:
        row["modified"] = datetime.fromtimestamp(info.st_mtime, UTC).isoformat()
    if fields is None or "hidden" in fields:
        row["hidden"] = path.name.startswith(".")
    if fields is None or "revision" in fields:
        row["revision"] = revision(key)
    return row


def filehash(ctx, path):
    h = hashlib.sha256()
    with ctx.open(path) as stream:
        while block := stream.read(131072):
            ctx.tick(len(block))
            h.update(block)
    ctx.record(path)
    return h.hexdigest()


def manifest(ctx, root, hidden):
    return {
        p.relative_to(root).as_posix(): filehash(ctx, p) if k == "file" else k
        for p, k, _, _ in walk(ctx, root, {"hidden": hidden}, recursive=True)
    }


def compare(ctx, a):
    left, right = (ctx.resolve(a[k]) for k in ("left", "right"))
    for p in (left, right):
        if not ctx.record(p):
            raise Fault("not_found", path=ctx.display(p))
    if left.is_dir() != right.is_dir():
        raise Fault("type_mismatch")
    rows = []
    if left.is_dir():
        x, y = manifest(ctx, left, True), manifest(ctx, right, True)
        for path in sorted(x.keys() | y.keys()):
            if x.get(path) != y.get(path):
                rows.append(
                    {
                        "path": path,
                        "state": "added" if path not in x else "removed" if path not in y else "changed",
                    }
                )
    else:
        if a.get("json"):
            from .records import json_equal, parse_json

            equal = json_equal(
                parse_json(ctx.read(left).decode("utf-8-sig")),
                parse_json(ctx.read(right).decode("utf-8-sig")),
            )
        else:
            equal = filehash(ctx, left) == filehash(ctx, right)
        if not equal:
            entry = {"path": ctx.display(left), "right": ctx.display(right), "state": "changed"}
            if not a.get("names") and not a.get("summary"):
                if max(left.stat().st_size, right.stat().st_size) <= 256 * 1024:
                    try:
                        x, y = (ctx.read(p).decode().splitlines(True) for p in (left, right))
                        entry["diff"] = "".join(difflib.unified_diff(x, y, entry["path"], entry["right"]))
                    except UnicodeError:
                        entry["binary"] = True
                else:
                    entry["diff_omitted"] = "over_256_kib"
            rows.append(entry)
    return result(
        [] if a.get("summary") else rows,
        "different" if rows else "equal",
        status="failed" if rows else "ok",
        kind="tiers" if left.is_dir() else "files",
        equal=not rows,
        differences=len(rows),
        schema="difference",
    )


BLOCK_SIZE = 65536


class LineOffsets:
    """Per-revision counts at fixed byte boundaries. No file content is retained."""

    def __init__(self, version):
        self.version = version
        self.counts = [0]
        self.unterminated = 0
        self.exact = {}

    def locate(self, ctx, source, skip, tail):
        size = self.version[2]
        blocks = (size + BLOCK_SIZE - 1) // BLOCK_SIZE
        current = len(self.counts) - 1
        chunk = b""

        def block(number):
            first = (number - 1) * BLOCK_SIZE
            source.seek(first)
            take = min(BLOCK_SIZE, size - first)
            data = source.read(take)
            if len(data) != take:
                raise Fault("stale_revision")
            ctx.tick(take)
            return data

        # A range needs only the prefix through its first line. A numbered
        # tail needs the total, including a possible unterminated final line.
        while current < blocks and (tail or self.counts[-1] < skip):
            current += 1
            chunk = block(current)
            count = chunk.count(b"\n")
            first = chunk.find(b"\n") + 1
            if self.unterminated + (first or len(chunk)) > LIMITS["file"]:
                raise Fault("line_too_long", line=self.counts[-1] + 1)
            self.unterminated = (
                len(chunk) - 1 - chunk.rfind(b"\n") if count else self.unterminated + len(chunk)
            )
            self.counts.append(self.counts[-1] + count)
        if tail:
            skip = max(0, self.counts[-1] + int(bool(self.unterminated)) - tail)
        if not skip:
            source.seek(0)
        elif skip > self.counts[-1]:
            source.seek(size)
        elif skip in self.exact:
            source.seek(self.exact[skip])
        else:
            number = bisect_left(self.counts, skip)
            if not chunk or number != current:
                chunk = block(number)
            # Find the byte immediately after the required LF, even when
            # another block starts in the middle of a UTF-8 code point.
            remaining = skip - self.counts[number - 1]
            left, right = 1, len(chunk)
            while left < right:
                mid = (left + right) // 2
                if chunk.count(b"\n", 0, mid) < remaining:
                    left = mid + 1
                else:
                    right = mid
            if len(self.exact) >= 32:
                self.exact.pop(next(iter(self.exact)))
            self.exact[skip] = (number - 1) * BLOCK_SIZE + left
            source.seek(self.exact[skip])
        return skip


def line_index(ctx, path):
    version = ctx.versions[path]
    # Reuse only the local POSIX drive with a full change timestamp. Other
    # volumes and host fixtures still get the single-pass block lookup.
    if (
        os.name != "posix"
        or ctx.drive(path) != 1
        or not version[4]
        or not version[1]
        or version[2] > LIMITS["total"]
    ):
        return LineOffsets(version)
    if not hasattr(ctx, "offsets"):
        ctx.offsets = OrderedDict()
    entry = ctx.offsets.pop(path, None)
    if entry is None or entry.version != version:
        entry = LineOffsets(version)
    ctx.offsets[path] = entry
    while len(ctx.offsets) > 16:
        ctx.offsets.popitem(last=False)
    return entry


def text_lines(ctx, path, start=1, end=None, tail=None):
    """Yield absolute line numbers, preserving text and removing only the terminator."""
    with ctx.open(path) as source:
        offset = 0
        if start > 512 or tail and ctx.versions[path][2] > 4096:
            offset = line_index(ctx, path).locate(ctx, source, start - 1, tail)
            tail = None

        def generate():
            num = offset
            while end is None or num < end:
                line = source.readline(LIMITS["file"] + 1)
                if not line:
                    break
                if len(line) > LIMITS["file"]:
                    raise Fault("line_too_long", line=num + 1)
                ctx.tick(len(line))
                num += 1
                if num < start:
                    continue
                if b"\0" in line:
                    raise Fault("binary_file", "Use read as bytes.", line=num)
                try:
                    text = line.decode("utf-8-sig" if num == 1 else "utf-8")
                except UnicodeDecodeError as error:
                    raise Fault("invalid_encoding", line=num, byte=error.start + 1) from None
                if text.endswith("\n"):
                    text = text[:-1].removesuffix("\r")
                yield num, text

        yield from deque(generate(), maxlen=tail) if tail else generate()
    ctx.record(path)


def read(ctx, a, incoming):
    from .records import parse_data

    fmt = a.get("format", "table" if a.get("table") else "").casefold()
    byte_window = "byte" in a or "kilobytes" in a or fmt == "bytes"
    if a.get("each"):

        def each():
            for row in incoming:
                if row.get("kind") != "file":
                    raise Fault("not_a_file")
                yield from read(ctx, {**a, "path": row["path"], "each": False}, ()).items

        return result(each(), "read", schema="bytes" if byte_window else fmt or "line")
    path = ctx.resolve(a["path"])
    version = ctx.record(path)
    if not version:
        raise Fault("not_found", path=ctx.display(path))
    meta = {"path": ctx.display(path), "revision": revision(version)}
    if byte_window:
        count = a.get("kilobytes", 0) * 1024
        start = max(version[2] - count, 0) if count else a.get("byte", 1) - 1
        size = max(0, a.get("end", version[2]) - start)
        if size > LIMITS["file"]:
            raise Fault("limit_exceeded")
        with ctx.open(path) as source:
            source.seek(start)
            data = source.read(size)
            ctx.tick(len(data))
        ctx.record(path)
        return result(
            [{"base64": base64.b64encode(data).decode("ascii"), "byte": start + 1, "length": len(data)}],
            "read",
            schema="bytes",
            **meta,
        )
    if fmt:
        data = ctx.read(path)
        return result(parse_data(data, fmt, path), "read", schema=fmt, encoding="utf8", **meta)
    pairs = text_lines(ctx, path, a.get("from", 1), a.get("to", a.get("first")), a.get("last"))
    rows = ({"line": n, "text": text, "name": path.name} for n, text in pairs)
    return result(rows, "read", schema="line", encoding="utf8", numbered=bool(a.get("numbers")), **meta)


def pattern(text, case=False):
    """Fixed-width Unicode regex subset. No backreferences or unbounded repetition."""
    if len(text) > 256 or not text:
        raise Fault("invalid_pattern")
    try:
        # Each input position tests at most 256 atoms. Character classes, anchors,
        # literal escapes and '.' are allowed. No groups or repetition.
        escaped = in_class = False
        for i, char in enumerate(text):
            if escaped:
                if char.isdigit():
                    raise Fault("invalid_pattern", column=i + 1)
                escaped = False
            elif char == "\\":
                escaped = True
            elif in_class:
                in_class = char != "]"
            elif char == "[":
                in_class = True
            elif char in "()|?*+{}":
                raise Fault("invalid_pattern", "Use a fixed-width pattern.", column=i + 1)
        return re.compile(text, 0 if case else re.IGNORECASE)
    except re.error as error:
        raise Fault("invalid_pattern", str(error), column=(error.pos or 0) + 1) from None


def literal_matches(ctx, path, expressions, context, source, counters):
    """Search the entire bounded text in C. Touch individual lines only for hits."""
    raw = ctx.read(path)
    if b"\0" in raw:
        raise Fault("binary_file")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise Fault("invalid_encoding", byte=e.start + 1) from None
    lines = text.count("\n") + int(bool(text) and not text.endswith("\n"))
    counters["lines"] += lines
    offset = 0
    number = 1
    last = -1
    for first in expressions[0].finditer(text):
        if first.start() < last:
            continue
        ctx.tick()
        left = text.rfind("\n", offset, first.start()) + 1
        left = max(offset, left)
        right = text.find("\n", first.end())
        if right == -1:
            right = len(text)
        last = right + 1
        number += text.count("\n", offset, left)
        offset = left
        line = text[left:right].removesuffix("\r")
        hits = [expr.search(line) for expr in expressions]
        if not all(hits):
            continue
        start = min(hit.start() for hit in hits)
        end = max(hit.end() for hit in hits)
        before, after = [], []
        previous = left
        following = right + 1
        for _ in range(context):
            if previous:
                prior = text.rfind("\n", 0, previous - 1) + 1
                before.append(text[prior : previous - 1].removesuffix("\r"))
                previous = prior
            if following < len(text):
                nxt = text.find("\n", following)
                if nxt == -1:
                    nxt = len(text)
                after.append(text[following:nxt].removesuffix("\r"))
                following = nxt + 1
        counters["matches"] += 1
        yield dict(
            source,
            line=number,
            text=line,
            column=start + 1,
            end_column=end + 1,
            matched=line[start:end],
            before=before[::-1],
            after=after,
        )


def search(ctx, a):
    root = ctx.resolve(a.get("path", "."))
    if "path" not in a:
        needle = a["term"].casefold()
        rows = (
            path_row(ctx, *entry)
            for entry in walk(ctx, root, a, recursive=True)
            if needle in entry[0].name.casefold()
        )
        return result(rows, "found", schema="path")
    flags = 0 if a.get("case") else re.IGNORECASE
    terms = a["terms"] if a.get("all") else [a["term"]]
    expressions = []
    for term in terms:
        if not term:
            raise Fault("empty_search")
        if a.get("pattern"):
            expressions.append(pattern(term, a.get("case")))
        else:
            escaped = re.escape(term)
            expressions.append(re.compile(r"\b" + escaped + r"\b" if a.get("whole") else escaped, flags))
    context = a.get("context", 0)
    out = result(code="searched", schema="match", scanned=0, lines=0, matches=0, skipped=[])

    def matches():
        paths = (p for p, *_ in walk(ctx, root, a, recursive=True, kind="file")) if root.is_dir() else (root,)
        for path in paths:
            out.data["scanned"] += 1
            key = ctx.record(path)
            if not key:
                raise Fault("not_found", path=ctx.display(path))
            source = {
                "path": ctx.display(path),
                "file": ctx.display(path),
                "name": path.name,
                "revision": revision(key),
            }
            if (
                key[2] <= LIMITS["file"]
                and not a.get("pattern")
                and all("\n" not in s and "\r" not in s for s in terms)
            ):
                try:
                    for row in literal_matches(ctx, path, expressions, context, source, out.data):
                        yield row
                        if out.data["matches"] == a.get("limit"):
                            out.data["limited"] = True
                            return
                except Fault as error:
                    if error.code not in ("invalid_encoding", "binary_file") or path == root:
                        raise
                    out.data["skipped"].append({"path": source["path"], "reason": error.code})
                    out.status = "partial"
                continue
            before = deque(maxlen=context)
            lines = text_lines(ctx, path)
            try:
                ahead = deque(islice(lines, context + 1))
                while ahead:
                    n, text = ahead.popleft()
                    out.data["lines"] += 1
                    hits = [expr.search(text) for expr in expressions]
                    if all(hits):
                        start = min(hit.start() for hit in hits)
                        end = max(hit.end() for hit in hits)
                        out.data["matches"] += 1
                        yield dict(
                            source,
                            line=n,
                            text=text,
                            column=start + 1,
                            end_column=end + 1,
                            matched=text[start:end],
                            before=list(before),
                            after=[s for _, s in ahead],
                        )
                        if out.data["matches"] == a.get("limit"):
                            out.data["limited"] = True
                            return
                    before.append(text)
                    ahead.extend(islice(lines, 1))
            except Fault as error:
                if error.code not in ("invalid_encoding", "binary_file") or path == root:
                    raise
                out.data["skipped"].append({"path": source["path"], "reason": error.code})
                out.status = "partial"
            finally:
                lines.close()

    out.items = matches()
    return out


def observe(ctx, name, a):
    path = ctx.resolve(a["path"])
    end = time.monotonic() + seconds(a)
    prior = stamp(path)
    offset = prior[2] if prior else 0

    def changes():
        nonlocal prior, offset
        while time.monotonic() < end:
            ctx.pause(min(0.1, end - time.monotonic()))
            key = stamp(path)
            if key == prior:
                continue
            if name == "watch" or not key:
                yield {"path": ctx.display(path), "revision": revision(key), "exists": bool(key)}
            else:
                if not prior or key[:2] != prior[:2] or key[2] < offset:
                    offset = 0
                ctx.versions.pop(path, None)
                with ctx.open(path) as stream:
                    stream.seek(offset)
                    data = stream.read(LIMITS["file"] + 1)
                    ctx.tick(len(data))
                    offset += len(data)
                    yield {"text": data.decode(), "revision": revision(key)}
            prior = key

    return result(changes(), "observed")


def perform(ctx, name, a, incoming):
    if name == "read":
        return read(ctx, a, incoming)
    if name == "search":
        return search(ctx, a)
    if name in ("watch", "follow"):
        return observe(ctx, name, a)
    if name == "compare":
        return compare(ctx, a)
    if name == "tier":
        return result([{"path": ctx.display()}], "location")
    if name == "remember this tier as":
        ctx.saved[a["name"]] = ctx.cwd
        return result(code="remembered")
    if name == "show saved tiers":
        return result([{"name": k, "path": ctx.display(p)} for k, p in ctx.saved.items()])
    if name == "forget saved tier":
        if ctx.saved.pop(a["name"], None) is None:
            raise Fault("not_found")
        return result(code="forgotten")
    if name in ("change tier", "return to previous tier"):
        if name == "return to previous tier":
            path = ctx.previous
        elif a.get("saved"):
            path = ctx.saved.get(a["name"])
        else:
            path = ctx.resolve(a["path"])
        if path is None or not stamp(path):
            raise Fault("not_found", path=a.get("path"))
        ctx.authorize(path)
        if not path.is_dir():
            raise Fault("not_a_tier")
        if not os.access(path, os.X_OK):
            raise PermissionError()
        ctx.previous, ctx.cwd = ctx.cwd, path
        return result([{"path": ctx.display()}], "changed_tier")
    path = ctx.resolve(a.get("path", "."), write=bool(a.get("writing")))
    if name.startswith("check "):
        try:
            info = path.stat(follow_symlinks=False)
        except FileNotFoundError:
            exists = False
        else:
            if not os.access(path, os.R_OK):
                raise PermissionError()
            exists = {
                "check file": stat.S_ISREG(info.st_mode),
                "check tier": stat.S_ISDIR(info.st_mode),
                "check path": True,
            }[name]
        if a.get("writing") and not os.access(path if exists else path.parent, os.W_OK):
            raise PermissionError()
        return result([{"path": ctx.display(path), "exists": exists}], "checked", predicate=exists)
    if name.startswith(("open ", "expose ", "list ", "search ")):
        kind = {
            "list files": "file",
            "list tiers": "tier",
            "search files": "file",
            "search tiers": "tier",
        }.get(name)
        search_names = name.startswith("search ")
        revealed = getattr(ctx, "revealed", False) or getattr(ctx.host, "SHOWHIDDEN", False)
        options = dict(a, hidden=a.get("hidden") or revealed or name.startswith("expose "))
        needle = None
        if search_names and not any(c in options["matching"] for c in "*?["):
            needle = options.pop("matching").casefold()
        entries = walk(
            ctx,
            path,
            options,
            recursive=name in ("open tiers", "expose tiers") or search_names,
            kind=kind,
            fold_names=search_names,
        )
        if needle:
            entries = (e for e in entries if needle in e[0].name.casefold())
        fields = ctx.path_fields
        return result((path_row(ctx, *row, fields=fields) for row in entries), "listed", schema="path")
    if name == "show details":
        row = path_row(ctx, path)
        if row["kind"] == "tier" and not a.get("shallow"):
            row.update(files=0, tiers=0)
            for _, kind, _, info in walk(ctx, path, {"hidden": True}, recursive=True):
                if kind == "file":
                    row["files"] += 1
                    row["size"] += info.st_size
                elif kind == "tier":
                    row["tiers"] += 1
        elif row["kind"] == "file":
            row["sha256"] = filehash(ctx, path)
        return result([row], "details")
    if name == "hash":
        if path.is_dir() and a.get("recursive"):
            return result(
                [
                    {"path": k, "sha256": v if v != "tier" else None}
                    for k, v in manifest(ctx, path, a.get("hidden")).items()
                ],
                "hashed",
            )
        return result([{"path": ctx.display(path), "sha256": filehash(ctx, path)}], "hashed")
    raise Fault("provider_unavailable")
