"""Construct local changes. Validation and selection finish before publication."""

import codecs
import fnmatch
import os
import re
import stat
import time
from pathlib import Path

from .context import LIMITS, Fault, ident, inside, result, stamp
from .files import sorted_entries, walk
from .journal import DIRECTORY, Change, control
from .records import json_text, parse_json, serialize


def attached(ctx, binary=False):
    if ctx.input is None:
        raise Fault("input_required")
    if isinstance(ctx.input, bytes):
        if not binary:
            ctx.input.decode("utf-8")
        return ctx.input
    if not isinstance(ctx.input, str):
        raise Fault("invalid_input")
    return ctx.input.encode()


def selection(ctx, value, wildcard, tier):
    if wildcard:
        directory, separator, pattern = value.rpartition("/")
        if not pattern or any(ch in directory for ch in "*?["):
            raise Fault("invalid_pattern", "Only the last path component can be a wildcard.")
        root = ctx.resolve(directory + "/" if separator else ".")
        rows = [
            root / name
            for name in sorted_entries(ctx, root)
            if not name.startswith(".") and fnmatch.fnmatchcase(name, pattern)
        ]
        paths = [p for p in rows if p.is_dir() == tier]
    else:
        paths = [ctx.resolve(value, links=False)]
    if not paths:
        raise Fault("no_matches")
    if len(paths) > LIMITS["selection"]:
        raise Fault("selection_too_large")
    for source in paths:
        ctx.authorize(source)
        if not ctx.record(source):
            raise Fault("not_found", path=ctx.display(source))
        if source.is_dir() != tier:
            raise Fault("type_mismatch", path=ctx.display(source))
        if not tier and not source.is_file():
            raise Fault("not_a_file")
    return paths


def transfer(tx, source, target, move=False, sync=False):
    ctx = tx.ctx
    if source == target or inside(target, source) or move and inside(source, target):
        raise Fault("invalid_destination")
    if move and ctx.drive(source) != ctx.drive(target) and not getattr(ctx, "cross_drive_moves", False):
        raise Fault("cross_drive_move")
    entries = [(source, "tier" if source.is_dir() else "file")]
    if source.is_dir():
        if inside(ctx.state, source):
            raise Fault("protected_target", status="denied")
        entries.extend((p, k) for p, k, _, _ in walk(ctx, source, {"hidden": True}, recursive=True))
    for path, kind in entries:
        dst = target / path.relative_to(source)
        ctx.authorize(path, write=move)
        if kind == "special":
            raise Fault("unsupported_file")
        data = DIRECTORY if kind == "tier" else ctx.read(path)
        tx.put(dst, data, source=path, replace=sync, mode=stat.S_IMODE(path.stat().st_mode) & 0o777)
    if move:
        for path, _ in reversed(entries):
            tx.put(path, None, replace=True)


def duplicate_target(ctx, source):
    stem, ext = os.path.splitext(source.name)
    number = 1
    while True:
        ctx.tick(count=1)
        suffix = "" if number == 1 else f" {number}"
        candidate = source.with_name(f"{stem} - copy{suffix}{ext}")
        if not os.path.lexists(candidate):
            return candidate
        number += 1


def copy_move(ctx, tx, name, a):
    if name == "rename files in":
        root = ctx.resolve(a["path"])
        if not a["old"]:
            raise Fault("invalid_arguments")
        for path, *_ in walk(ctx, root, {}, kind="file"):
            if a["old"] in path.name:
                new = path.name.replace(a["old"], a["new"])
                if not new or "/" in new or new in (".", ".."):
                    raise Fault("invalid_destination")
                transfer(tx, path, root / new, move=True)
        return
    is_tier = name.endswith(" tier") or name == "sync"
    source_name, destination = a["source"], a.get("destination")
    if name == "copy" and a.get("positional"):
        joined = source_name + " " + destination
        if ctx.resolve(joined, links=False).is_file():
            source_name, destination = joined, None
    selected = selection(ctx, source_name, a.get("wildcard"), is_tier)
    dest = ctx.resolve(destination, write=True) if destination is not None else None
    if len(selected) > 1 and (not dest or not dest.is_dir()):
        raise Fault("destination_tier_required")
    for source in selected:
        if a.get("unchanged") and source not in ctx.bound:
            raise Fault("revision_required")
        target = dest
        if target is None:
            target = (
                duplicate_target(ctx, source)
                if name == "copy"
                else source.with_name(source.stem + " copy" + source.suffix)
            )
        if dest and dest.is_dir() and name != "sync" and not name.startswith("rename"):
            target = dest / source.name
        transfer(tx, source, target, move=name.startswith(("move", "rename")), sync=name == "sync")


def decode(raw):
    bom = codecs.BOM_UTF8 if raw.startswith(codecs.BOM_UTF8) else b""
    if b"\0" in raw:
        raise Fault("binary_file")
    return bom, raw[len(bom) :].decode("utf8")


def replace_text(ctx, tx, a):
    path = ctx.resolve(a["path"], write=True)
    if path.is_dir():
        if not a.get("matching"):
            raise Fault("selection_required", "Choose files with matching.")
        paths = [p for p, *_ in walk(ctx, path, a, recursive=True, kind="file")]
    else:
        paths = [path]
    if not paths:
        raise Fault("no_matches")
    invalid, totals = [], []
    for file in paths:
        raw = ctx.read(file)
        bom, text = decode(raw)
        hits = text.count(a["old"])
        totals.append({"path": ctx.display(file), "matches": hits})
        if not a.get("all") and hits != a.get("matches", 1):
            invalid.append(totals[-1])
            continue
        if len(text) + hits * (len(a["new"]) - len(a["old"])) > LIMITS["file"]:
            raise Fault("file_too_large")
        new = bom + text.replace(a["old"], a["new"]).encode()
        if a.get("syntax") or (a.get("once") and file.suffix == ".py"):
            try:
                compile(new, str(file), "exec", dont_inherit=True)
            except SyntaxError as e:
                raise Fault(
                    "syntax_error", e.msg, path=ctx.display(file), line=e.lineno, column=e.offset
                ) from None
        tx.put(file, new, replace=True, matches=hits)
    if invalid:
        return result(totals, "match_count", status="failed", changed=0, conflicts=len(invalid))
    return tx.finish(a.get("preview"))


def edit(ctx, tx, name, a):
    target = ctx.resolve(a["path"], write=True)
    raw = ctx.read(target)
    bom, text = decode(raw)
    eol = "\r\n" if "\r\n" in text else "\n"
    # Match text_lines() exactly. Unicode separators and a bare CR are data.
    lines = (
        re.findall(r"[^\n]*\n|[^\n]+\Z", text) if name in ("insert", "replace lines", "remove lines") else []
    )
    if name == "insert":
        if a["line"] > len(lines):
            raise Fault("invalid_range")
        value = a["text"] + eol
        if not lines[a["line"] - 1].endswith("\n"):
            value = eol + a["text"]
        lines.insert(a["line"], value)
        text = "".join(lines)
    elif name in ("replace lines", "remove lines"):
        if a["to"] > len(lines):
            raise Fault("invalid_range")
        value = attached(ctx).decode() if name == "replace lines" else ""
        lines[a["from"] - 1 : a["to"]] = [value]
        text = "".join(lines)
    elif name == "format":
        text = json_text(parse_json(text), pretty=True).replace("\n", eol) + (
            eol if text.endswith("\n") else ""
        )
    elif name == "convert" and (a.get("windows") or a.get("unix")):
        text = re.sub(r"\r\n?|\n", "\r\n" if a.get("windows") else "\n", text)
    tx.put(target, bom + text.encode("utf8"), replace=True)


def patch(ctx, tx, a):
    """Apply exact, existing-file unified hunks. Never search for a fuzzy offset."""
    base = ctx.resolve(a["path"])
    lines = ctx.read(ctx.resolve(a["patch"])).decode().splitlines(True)
    i = 0
    while i < len(lines):
        if not lines[i].startswith("--- ") or i + 1 >= len(lines) or not lines[i + 1].startswith("+++ "):
            raise Fault("invalid_patch", line=i + 1)
        old, new = [s[4:].rstrip("\r\n").split("\t", 1)[0] for s in lines[i : i + 2]]
        if old.startswith("a/") and new.startswith("b/"):
            old, new = old[2:], new[2:]
        if not old or old != new or old.startswith("/") or "\\" in old or ".." in old.split("/"):
            raise Fault("invalid_patch_path")
        target = base / old
        ctx.authorize(target, write=True)
        original = ctx.read(target).decode().splitlines(True)
        i += 2
        cursor, output, hunks = 0, [], 0
        while i < len(lines) and lines[i].startswith("@@"):
            match = re.match(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", lines[i])
            if not match:
                raise Fault("invalid_patch", line=i + 1)
            start, count, after, length = (int(x) if x is not None else 1 for x in match.groups())
            offset = start - bool(count)
            if (
                offset < cursor
                or offset > len(original)
                or len(output) + offset - cursor != after - bool(length)
            ):
                raise Fault("patch_conflict", line=i + 1)
            output.extend(original[cursor:offset])
            i += 1
            minus, plus = [], []
            while i < len(lines) and (len(minus) < count or len(plus) < length):
                marker, value = lines[i][:1], lines[i][1:]
                if marker not in ("-", "+", " "):
                    raise Fault("invalid_patch", line=i + 1)
                i += 1
                if i < len(lines) and lines[i].startswith("\\ No newline at end of file"):
                    value = value.removesuffix("\n")
                    i += 1
                if marker != "+":
                    minus.append(value)
                if marker != "-":
                    plus.append(value)
            if len(minus) != count or len(plus) != length or original[offset : offset + count] != minus:
                raise Fault("patch_conflict", path=ctx.display(target), line=start)
            output.extend(plus)
            cursor = offset + count
            hunks += 1
        if not hunks:
            raise Fault("invalid_patch")
        tx.put(target, "".join(output + original[cursor:]).encode(), replace=True)
    if not tx.changes:
        raise Fault("empty_patch")


def rubbish(ctx, name, a):
    folder = ctx.root / ".rubbish"
    index = folder / "index.txt"
    tx = Change(ctx, name)
    if not folder.exists():
        if ctx.host:
            raise Fault("rubbish_unavailable")
        tx.put(folder, DIRECTORY)
    prior = (
        ctx.read(index).decode() if index.exists() else "id\tname\torigpath\tisdir\tsize\tdeletedts\tuser\n"
    )
    rows = prior.splitlines(keepends=True)
    receipts = []
    if name.startswith("delete"):
        for path in selection(ctx, a["path"], a.get("wildcard"), name == "delete tier"):
            if inside(path, folder) or inside(folder, path) or any(c in str(path) for c in "\n\r\t"):
                raise Fault("invalid_target")
            rid = ctx.host.rubbishapi.makeid() if ctx.host else ident("R")
            payload = folder / rid
            tx.put(payload, DIRECTORY)
            transfer(tx, path, payload / "content", move=True)
            size = sum(
                len(v["new"])
                for p, v in tx.changes.items()
                if inside(p, payload) and isinstance(v["new"], bytes)
            )
            rows.append(
                f"{rid}\t{path.name}\t{path}\t{int(path.is_dir())}\t{size}\t{int(time.time())}\t{ctx.principal[0]}\n"
            )
            receipts.append({"id": rid, "path": ctx.display(path)})
    else:
        target_ids = [a["target"]] if name == "restore id" else list(ctx.deleted)
        if not target_ids:
            raise Fault("no_deletion")
        for rid in target_ids:
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", rid):
                raise Fault("invalid_id")
            same = [row for row in rows[1:] if row.split("\t")[0] == rid]
            if len(same) != 1:
                raise Fault("not_found")
            fields = same[0].rstrip("\r\n").split("\t")
            if len(fields) != 7 or fields[6] != ctx.principal[0]:
                raise Fault("permission_denied", status="denied")
            path = ctx.resolve(a["destination"], write=True) if "destination" in a else Path(fields[2])
            ctx.authorize(path, write=True)
            if inside(path, folder):
                raise Fault("invalid_destination")
            transfer(tx, folder / rid / "content", path, move=True)
            tx.put(folder / rid, None, replace=True)
            rows.remove(same[0])
            receipts.append({"id": rid, "path": ctx.display(path)})
    tx.put(index, "".join(rows).encode(), replace=True)
    answer = tx.finish(a.get("preview"))
    answer.data["rubbish"] = receipts
    if not a.get("preview"):
        ctx.deleted = [x["id"] for x in receipts] if name.startswith("delete") else []
    else:
        tx.rubbish = receipts
    return answer


def irreversible(ctx, name, a):
    if not a.get("confirmed"):
        raise Fault("confirmation_required", "Confirm with permanently.", status="needs_approval")
    if name == "empty":
        if not ctx.host:
            raise Fault("provider_unavailable")
        if any(row["user"] != ctx.principal[0] for row in ctx.host.rubbishrecords()):
            raise Fault("permission_denied", status="denied")
        return ctx.legacy("empty", [])
    paths = selection(ctx, a["path"], a.get("wildcard"), name == "destroy tier")
    items = []
    for path in paths:
        if inside(ctx.cwd, path) or inside(ctx.state, path) or inside(path, ctx.root / ".rubbish"):
            raise Fault("protected_target", status="denied")
        if path.is_dir():
            items.extend(reversed([p for p, *_ in walk(ctx, path, {"hidden": True}, recursive=True)]))
        items.append(path)
    for path in items:
        ctx.authorize(path, write=True)
        ctx.record(path)
    ctx.recheck(ctx.versions)
    deleted = []
    try:
        for path in items:
            ctx.tick()
            ctx.authorize(path, write=True)
            if path.is_dir():
                path.rmdir()
            else:
                ctx.recheck({path: ctx.versions[path]})
                path.unlink()
            deleted.append({"path": ctx.display(path)})
    except (OSError, Fault):
        if not deleted:
            raise
        return result(deleted, "partial_deletion", status="partial")
    ctx.versions.clear()
    return result(deleted, "destroyed", reversible=False)


def perform(ctx, name, a, incoming):
    try:
        return change(ctx, name, a, incoming)
    except Fault as error:
        if (
            name not in ("create", "create tier")
            or not a.get("missing")
            or a.get("preview")
            or error.code not in ("already_exists", "stale_revision", "name_collision")
        ):
            raise
        # A concurrent creator may win at selection, validation, or publication.
        # Preserve all guards on the inputs to this directive.
        ctx.recheck(ctx.bound)
        path = ctx.resolve(a["path"], write=True)
        if not (path.is_dir() if name == "create tier" else path.is_file()):
            raise
        ctx.versions = dict(ctx.bound)
        key = ctx.record(path)
        return result([{"path": ctx.display(path), "revision": key}], "unchanged", changed=0)


def change(ctx, name, a, incoming):
    if name in ("apply plan", "undo change", "recover changes"):
        return control(ctx, name, a)
    if name in ("delete", "delete tier", "restore last deletion", "restore id"):
        return rubbish(ctx, name, a)
    if name in ("destroy", "destroy tier", "empty"):
        return irreversible(ctx, name, a)
    tx = Change(ctx, name)
    if name in ("create", "create tier"):
        path = ctx.resolve(a["path"], write=True)
        tier = name == "create tier"
        tx.missing = a.get("missing") and not a.get("preview")
        if ctx.record(path) and a.get("missing"):
            if not (path.is_dir() if tier else path.is_file()):
                raise Fault("type_mismatch")
            return result(
                [{"path": ctx.display(path), "revision": ctx.versions[path]}], "unchanged", changed=0
            )
        if a.get("parents"):
            missing = []
            for parent in path.parents:
                if parent.exists():
                    break
                missing.append(parent)
            for parent in reversed(missing):
                tx.put(parent, DIRECTORY)
        tx.put(path, DIRECTORY if tier else b"")
    elif name in (
        "copy",
        "rename",
        "move",
        "copy tier",
        "rename tier",
        "move tier",
        "rename files in",
        "sync",
    ):
        copy_move(ctx, tx, name, a)
    elif name == "replace":
        return replace_text(ctx, tx, a)
    elif name == "apply patch":
        patch(ctx, tx, a)
    elif name in ("insert", "replace lines", "remove lines", "convert", "format"):
        edit(ctx, tx, name, a)
    elif name == "write":
        if a.get("editor"):
            if a.get("preview") or not ctx.gui:
                raise Fault("graphical_only")
            return ctx.legacy("write", [a["path"]])
        for path in a["paths"]:
            tx.put(ctx.resolve(path, write=True), (a["text"] + "\n").encode())
    else:
        path = ctx.resolve(a["path"], write=True)
        append = name.startswith("append ") or name == "write in"
        existing = ctx.read(path) if append and stamp(path) else b""
        if name in ("save as", "append to"):
            data = serialize(incoming, path.suffix, schema=ctx.incoming_schema, existing=existing)
        elif name == "write in":
            data = existing + (a["text"] + "\n").encode()
        elif name.startswith(("save ", "append ")):
            data = existing + attached(ctx, "bytes" in name)
        else:
            raise Fault("provider_unavailable")
        tx.put(path, data, replace=append or a.get("replacing"))
    return tx.finish(a.get("preview"))
