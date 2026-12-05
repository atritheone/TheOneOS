"""Build and query a release-matched, local t1os source reference."""
from argparse import ArgumentParser
import ast
import hashlib
from contextlib import closing
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import subprocess

from train import DIRECTIVES, REPO, WORK, directive_examples

DATABASE = WORK / "t1os-reference.sqlite"
TEXT_EXT = {
    ".am", ".c", ".cc", ".cfg", ".cpp", ".css", ".h", ".html", ".in", ".ini",
    ".json", ".md", ".mk", ".patch", ".ps1", ".py", ".sh", ".toml",
    ".ts", ".tsx", ".tsv", ".txt", ".xml", ".yaml", ".yml",
}
ROOT_FILES = {"README.md", "LICENCE.md", "The One OS.txt", ".gitignore", ".gitattributes"}
STOP = set("a all an and are as at be by can could did do does for from give has have how i in is it its me my of on one or os should show system t1os tell than that the their them there these they this to us use was were what when where which who why will with would you your".split())
WORKTREE_SCOPE = ("source", "README.md", "The One OS.txt", "scripts/VM TESTING.md")


def scoped_paths(question):
    text = question.casefold()
    paths = []
    if re.search(r'\b(?:angel|hardware recovery|identity-bound root|boot partition|operating-system reset)\b', text):
        paths.append('source/entry/init/angel.md')
    if 'roothealth' in text:
        paths.extend(('source/entry/roothealth/readme.md', 'source/entry/roothealth/repair-contract.md'))
    if re.search(r'\b(?:cpython|python|site-packages|cp314)\b', text):
        paths.append('source/python/readme.md')
    if re.search(r'\b(?:brick|goddess)\b', text):
        if re.search(r'\b(?:headless|bridge|disposable|jsonl|virtualbox)\b', text):
            paths.append('scripts/vm testing.md')
        if re.search(r'\b(?:memory|remembered|approval|arithmetic|calculator|exact expression)\b', text):
            paths.extend(('source/build software/goddess/pilot.py', 'source/build software/goddess/calculation.py'))
        paths.append('source/build software/brick/brick.py')
    return paths


def git(*args):
    return subprocess.check_output(["git", "-C", str(REPO), *args])


def include(path):
    item = PurePosixPath(path)
    name = item.name.lower()
    denied = ("credential", "private_key", "private-key", "password")
    if any(term in name for term in denied) or name in {"package-lock.json", "pnpm-lock.yaml", "yarn.lock"}:
        return False
    return path in ROOT_FILES or item.suffix.lower() in TEXT_EXT or name in {"makefile", "configure", "cmakelists.txt"}


def source_blobs(revision):
    """Read immutable blobs from the selected Git tree in a single process."""
    records = git("ls-tree", "-r", "-z", "--full-tree", revision).split(b"\0")
    with subprocess.Popen(
        ["git", "-C", str(REPO), "cat-file", "--batch"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
    ) as process:
        for record in filter(None, records):
            header, raw_path = record.split(b"\t", 1)
            mode, kind, oid = header.split(b" ")
            path = raw_path.decode("utf-8")
            if kind != b"blob" or mode == b"120000" or not include(path):
                continue
            process.stdin.write(oid + b"\n")
            process.stdin.flush()
            returned, kind, size = process.stdout.readline().rstrip().split(b" ")
            if returned != oid or kind != b"blob":
                raise ValueError(f"Unexpected Git blob for {path}")
            data = process.stdout.read(int(size))
            if process.stdout.read(1) != b"\n":
                raise ValueError(f"Truncated Git blob for {path}")
            if b"\0" not in data:
                yield path, data.decode("utf-8-sig", errors="replace")
        process.stdin.close()
        if process.wait():
            raise RuntimeError("git cat-file failed")


def worktree_overlays(revision):
    changed = git('diff', '--name-only', '--no-renames', '-z', revision, '--', *WORKTREE_SCOPE)
    added = git('ls-files', '--others', '--exclude-standard', '-z', '--', *WORKTREE_SCOPE)
    overlays = {}
    for path in sorted({item.decode('utf-8') for item in (changed+added).split(b'\0') if item}):
        if not include(path):
            continue
        file = REPO / path
        if file.is_symlink() or not file.is_file():
            overlays[path] = None
            continue
        content = file.read_bytes()
        if b'\0' not in content:
            overlays[path] = content
    return overlays


def overlay_sha256(overlays):
    manifest = [(path, None if data is None else hashlib.sha256(data).hexdigest())
                for path, data in sorted(overlays.items())]
    return hashlib.sha256(json.dumps(manifest, ensure_ascii=False).encode('utf-8')).hexdigest()


def release_sources(revision, overlays):
    remaining = dict(overlays)
    for path, body in source_blobs(revision):
        if path in remaining:
            data = remaining.pop(path)
            if data is not None:
                yield path, data.decode('utf-8-sig', errors='replace')
        else:
            yield path, body
    for path, data in remaining.items():
        if data is not None and include(path):
            yield path, data.decode('utf-8-sig', errors='replace')


def excerpt_rows(path, body):
    lines = body.splitlines()
    for offset in range(0, len(lines), 24):
        selected = lines[offset:offset + 32]
        text = "\n".join(line[:320] for line in selected)
        if text.strip():
            yield (path, offset + 1, offset + len(selected), "", text)


def build(database, revision, brick_overlay=None, *, overlays=None):
    database.parent.mkdir(parents=True, exist_ok=True)
    temporary = database.with_suffix(".building.sqlite")
    if temporary.exists():
        raise FileExistsError(f"Reference already exists or is being built: {database}")
    file_count = chunk_count = 0
    overlays = dict(overlays or {})
    if brick_overlay is not None:
        overlays[DIRECTIVES] = brick_overlay.read_bytes()
    with closing(sqlite3.connect(temporary)) as conn, conn:
        brick_bytes = overlays.get(DIRECTIVES) or git("show", f"{revision}:{DIRECTIVES}")
        brick = brick_bytes.decode("utf-8-sig")
        conn.execute("CREATE TABLE manifest (revision TEXT PRIMARY KEY, brick_sha256 TEXT, overlay_sha256 TEXT)")
        conn.execute("INSERT INTO manifest VALUES (?, ?, ?)",
                     (revision, hashlib.sha256(brick_bytes).hexdigest(), overlay_sha256(overlays)))
        conn.execute(
            "CREATE VIRTUAL TABLE excerpts USING fts5("
            "path, first_line UNINDEXED, last_line UNINDEXED, name, body)"
        )
        for path, body in release_sources(revision, overlays):
            file_count += 1
            rows = list(excerpt_rows(path, brick if path == DIRECTIVES else body))
            conn.executemany("INSERT INTO excerpts VALUES (?, ?, ?, ?, ?)", rows)
            chunk_count += len(rows)
        directives = list(directive_examples(brick))
        brick_lines = brick.splitlines()
        handlers = {node.name: node for node in ast.parse(brick).body if isinstance(node, ast.FunctionDef)}
        conn.execute("CREATE TABLE directive_handlers (definition_line INTEGER PRIMARY KEY, first_line INTEGER, last_line INTEGER, body TEXT)")
        for row in directives:
            line = int(row["source"].rsplit(":", 1)[1])
            names = [row["directive"], *row["aliases"]]
            handler = handlers.get(row["handler"])
            if handler:
                conn.execute("INSERT INTO directive_handlers VALUES (?, ?, ?, ?)", (
                    line, handler.lineno, handler.end_lineno,
                    "\n".join(brick_lines[handler.lineno - 1:handler.end_lineno]),
                ))
            conn.execute("INSERT INTO excerpts VALUES (?, ?, ?, ?, ?)", (
                DIRECTIVES, line, line, " ".join(names),
                row["prompt"].split("RELEASE REFERENCE: ", 1)[1],
            ))
        conn.execute("INSERT INTO excerpts(excerpts) VALUES ('optimize')")
    os.replace(temporary, database)
    return {"revision": revision, "files": file_count, "chunks": chunk_count, "directives": len(directives)}


def question_words(question):
    return list(dict.fromkeys(
        word for word in re.findall(r"[a-z0-9_]+", question.lower())
        if len(word) > 1 and word not in STOP
    ))[:14]


def find(database, question, count=3):
    words = question_words(question)
    if not words:
        return []
    match = " OR ".join(f'"{word}"' for word in words)
    primary = " OR ".join("lower(path) LIKE ?" for _ in words)
    preferred = scoped_paths(question)
    preferred_clause = "WHEN lower(path) IN (" + ','.join('?' for _ in preferred) + ") THEN -14 " if preferred else ''
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        candidates = conn.execute(
            "SELECT path, first_line, last_line, name, body FROM excerpts WHERE excerpts MATCH ? "
            "ORDER BY bm25(excerpts, 0.45, 0, 0, 8, 1) + CASE "
            f"{preferred_clause}"
            f"WHEN {primary} THEN -12 "
            "WHEN path = 'README.md' THEN -4 "
            "WHEN path LIKE 'source/%.md' THEN -2.5 "
            "WHEN path LIKE 'scripts/tests/%' THEN 1.5 ELSE 0 END LIMIT 30",
            (match, *preferred, *(f"%/{word}.md" for word in words)),
        ).fetchall()
        handler = None
        if candidates and candidates[0][0] == DIRECTIVES and candidates[0][3]:
            handler = conn.execute(
                "SELECT first_line, last_line, body FROM directive_handlers WHERE definition_line = ?",
                (candidates[0][1],),
            ).fetchone()
    hits = []
    per_path = {}
    for path, first, last, name, body in candidates:
        if per_path.get(path, 0) >= 2:
            continue
        if any(hit["path"] == path and not (last < hit["first"] or first > hit["last"]) for hit in hits):
            continue
        hits.append({"path": path, "first": first, "last": last, "text": body, "name": name})
        per_path[path] = per_path.get(path, 0) + 1
        if len(hits) == count:
            break
    if handler and count > 1:
        first, last, body = handler
        target_words = set(words) - set(candidates[0][3].split()) - {"brick", "directive", "command"}
        focus = " ".join(sorted(target_words)) or question
        implementation = evidence(
            focus, {"path": DIRECTIVES, "first": first, "last": last, "text": body, "name": ""}, 850, max_lines=14,
        )
        implementation["kind"] = "directive handler"
        hits = [implementation, hits[0]]
    return hits


def evidence(question, hit, character_budget, max_lines=None):
    words = set(question_words(question))
    lines = hit["text"].splitlines()
    if len(hit["text"]) <= character_budget and (max_lines is None or len(lines) <= max_lines):
        return hit
    matches = [len(set(re.findall(r"[a-z0-9_]+", line.lower())) & words) for line in lines]
    best = max(range(len(lines)), key=matches.__getitem__) if lines else 0
    start = max(0, best - 2)
    selected = []
    used = 0
    end = start + max_lines if max_lines is not None else len(lines)
    for line in lines[start:end]:
        if used + len(line) + 1 > character_budget:
            break
        selected.append(line)
        used += len(line) + 1
    return {**hit, "first": hit["first"] + start, "last": hit["first"] + start + len(selected) - 1,
            "text": "\n".join(selected)}


def context(question, hits, character_budget=2800):
    if not hits:
        return f"{question}\n\nRELEASE REFERENCE: No matching project excerpt was found."
    parts = [question]
    if any(hit.get("kind") == "directive handler" for hit in hits):
        parts.append("Explain the exact form requested. Include the relevant implementation comments when they state exceptions.")
    parts.append("RELEASE REFERENCE (read-only excerpts):")
    share = character_budget // len(hits)
    for hit in hits:
        excerpt = evidence(question, hit, share)
        parts.append(f"{excerpt['path']}:{excerpt['first']}-{excerpt['last']}\n{excerpt['text']}")
    return "\n\n".join(parts)

if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DATABASE)
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--search")
    opts = parser.parse_args()
    if opts.build:
        print(json.dumps(build(opts.database, git("rev-parse", "HEAD").decode().strip()), indent=2))
    if opts.search:
        print(context(opts.search, find(opts.database, opts.search)))
