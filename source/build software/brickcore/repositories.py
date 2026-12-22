"""Local Git provider. Loose objects, symbolic HEAD and regular files in a v2 index.

No subprocesses, config evaluation, hooks, filters, credential helpers or remotes.
Unsupported storage is rejected before touching the index or working files.
"""

import difflib
import hashlib
import re
import struct
import time
import zlib

from .context import LIMITS, Fault, inside, result, stamp
from .files import walk
from .journal import DIRECTORY, Change

ENTRY = struct.Struct(">10I20sH")
HASH = re.compile(r"[a-f0-9]{40}\Z")
REGULAR, EXEC = 0o100644, 0o100755


def checksum(raw):
    return hashlib.sha1(raw, usedforsecurity=False).digest()


def object_data(kind, content):
    raw = f"{kind} {len(content)}\0".encode() + content
    return checksum(raw).hex(), raw


def safe_path(name):
    if (
        not name
        or "\\" in name
        or ":" in name
        or "\0" in name
        or any(
            w in ("", ".", "..") or w.casefold() == ".git" or w.endswith((".", " ")) for w in name.split("/")
        )
    ):
        raise Fault("invalid_repository_path")
    return name


def branch(value):
    if (
        not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,199}", value)
        or ".." in value
        or any(not v or v.startswith(".") or v.endswith((".", ".lock")) for v in value.split("/"))
    ):
        raise Fault("invalid_branch")
    return value


def index_bytes(entries):
    out = bytearray(struct.pack(">4sII", b"DIRC", 2, len(entries)))
    for name in sorted(entries, key=lambda s: s.encode()):
        mode, oid = entries[name]
        raw = safe_path(name).encode()
        entry = (
            ENTRY.pack(0, 0, 0, 0, 0, 0, mode, 0, 0, 0, bytes.fromhex(oid), min(4095, len(raw))) + raw + b"\0"
        )
        out.extend(entry)
        out.extend(b"\0" * ((-len(entry)) % 8))
    return bytes(out) + checksum(out)


def index_contents(raw):
    if len(raw) < 32 or raw[:8] != b"DIRC\0\0\0\2" or checksum(raw[:-20]) != raw[-20:]:
        raise Fault("unsupported_index")
    entries, conflicts = {}, []
    offset, length = 12, len(raw) - 20
    count = int.from_bytes(raw[8:12], "big")
    if count > LIMITS["selection"]:
        raise Fault("selection_too_large")
    for _ in range(count):
        if offset + ENTRY.size > length:
            raise Fault("invalid_index")
        fields = ENTRY.unpack_from(raw, offset)
        mode, oid, flags = fields[6], fields[10].hex(), fields[11]
        end = raw.find(b"\0", offset + ENTRY.size, length)
        if end < 0 or flags & 0xC000 or mode not in (REGULAR, EXEC):
            raise Fault("unsupported_index")
        key = safe_path(raw[offset + ENTRY.size : end].decode())
        if flags & 0x3000:
            conflicts.append({"path": key, "stage": (flags >> 12) & 3, "object": oid})
        elif key in entries:
            raise Fault("duplicate_entry")
        else:
            entries[key] = (mode, oid)
        offset += ((end - offset) // 8 + 1) * 8
    while offset + 8 <= length:
        if raw[offset : offset + 4] not in (b"TREE", b"EOIE", b"IEOT", b"UNTR"):
            raise Fault("unsupported_index_extension")
        offset += 8 + int.from_bytes(raw[offset + 4 : offset + 8], "big")
    if offset != length:
        raise Fault("invalid_index")
    return entries, conflicts


class Repository:
    def __init__(self, ctx, path, command):
        self.ctx = ctx
        self.tx = Change(ctx, command)
        self.root = path
        while not (self.root / ".git").is_dir():
            if self.root == ctx.cwd or self.root in ctx.drives.values():
                raise Fault("repository_not_found")
            self.root = self.root.parent
        self.base = self.root / ".git"
        ctx.authorize(self.base)
        if any(
            (self.base / key).exists()
            for key in ("commondir", "packed-refs", "objects/info/alternates", "shallow")
        ):
            raise Fault("unsupported_repository")
        if (self.base / "config").exists():
            config = ctx.read(self.base / "config", 65536).decode().casefold()
            if re.search(
                r"(?m)^\s*(?:objectformat|worktree|refstorage|sparsecheckout|repositoryformatversion\s*=\s*[^0\s])",
                config,
            ):
                raise Fault("unsupported_repository")
        head = ctx.read(self.base / "HEAD", 1024).decode().strip()
        if not head.startswith("ref: refs/heads/"):
            raise Fault("unsupported_head")
        self.current = branch(head[len("ref: refs/heads/") :])
        self.head = self.ref(self.current)
        self.index = self.base / "index"
        self.entries, self.conflicts = (
            index_contents(ctx.read(self.index)) if ctx.record(self.index) else ({}, [])
        )
        if self.conflicts and command != "show conflicts in":
            raise Fault("unresolved_conflicts")
        self.cache = {}

    def ref(self, name):
        ref = self.base / "refs/heads" / branch(name)
        if not self.ctx.record(ref):
            return None
        value = self.ctx.read(ref, 128).decode().strip()
        if not HASH.fullmatch(value):
            raise Fault("invalid_reference")
        return value

    def mkdir(self, path):
        if not path.exists() and path not in self.tx.changes:
            if not inside(path, self.root):
                raise Fault("invalid_repository_path")
            self.mkdir(path.parent)
            self.tx.put(path, DIRECTORY)

    def object_path(self, oid):
        if not HASH.fullmatch(oid):
            raise Fault("invalid_object_id")
        return self.base / "objects" / oid[:2] / oid[2:]

    def load(self, oid, kind):
        if (oid, kind) not in self.cache:
            path = self.object_path(oid)
            if not path.is_file():
                raise Fault("object_unavailable")
            packed = self.ctx.read(path)
            decoder = zlib.decompressobj()
            try:
                raw = decoder.decompress(packed, LIMITS["file"] + 64)
            except zlib.error:
                raise Fault("invalid_object") from None
            if not decoder.eof or decoder.unused_data or checksum(raw).hex() != oid:
                raise Fault("invalid_object")
            self.ctx.tick(len(raw))
            header, _, data = raw.partition(b"\0")
            if header != f"{kind} {len(data)}".encode():
                raise Fault("invalid_object")
            self.cache[oid, kind] = data
        return self.cache[oid, kind]

    def store(self, kind, content):
        oid, raw = object_data(kind, content)
        path = self.object_path(oid)
        if path.is_file():
            if self.load(oid, kind) != content:
                raise Fault("invalid_object")
        elif path not in self.tx.changes:
            self.mkdir(path.parent)
            self.tx.put(path, zlib.compress(raw))
        return oid

    def commit_info(self, oid):
        head, _, message = self.load(oid, "commit").partition(b"\n\n")
        lines = head.decode().splitlines()
        if not lines or not lines[0].startswith("tree "):
            raise Fault("invalid_commit")
        parents = [line[7:] for line in lines if line.startswith("parent ")]
        return lines[0][5:], parents, message.decode(errors="replace").rstrip()

    def snapshot(self, commit):
        if not commit:
            return {}
        entries = {}

        def descend(prefix, oid, depth=0):
            if depth > 64:
                raise Fault("limit_exceeded")
            raw, pos = self.load(oid, "tree"), 0
            while pos < len(raw):
                self.ctx.tick(count=1)
                end = raw.index(b"\0", pos)
                mode, name = raw[pos:end].split(b" ", 1)
                item = raw[end + 1 : end + 21].hex()
                if b"/" in name or len(item) != 40:
                    raise Fault("invalid_tree")
                path = prefix + safe_path(name.decode())
                if mode == b"40000":
                    descend(path + "/", item, depth + 1)
                elif mode in (b"100644", b"100755") and path not in entries:
                    entries[path] = (int(mode, 8), item)
                else:
                    raise Fault("unsupported_tree_entry")
                pos = end + 21

        descend("", self.commit_info(commit)[0])
        return entries

    def tree(self):
        root = {}
        for name, value in self.entries.items():
            folder = root
            bits = name.split("/")
            for part in bits[:-1]:
                folder = folder.setdefault(part, {})
                if not isinstance(folder, dict):
                    raise Fault("name_collision")
            if bits[-1] in folder:
                raise Fault("name_collision")
            folder[bits[-1]] = value

        def save(folder):
            data = bytearray()
            for label in sorted(
                folder, key=lambda k: (k + ("/" if isinstance(folder[k], dict) else "")).encode()
            ):
                value = folder[label]
                mode, oid = (0o40000, save(value)) if isinstance(value, dict) else value
                data.extend(f"{mode:o} {label}\0".encode() + bytes.fromhex(oid))
            return self.store("tree", data)

        return save(root)

    def working(self):
        files = {}
        for path, kind, _, info in walk(
            self.ctx, self.root, {"hidden": True, "except": ".git/*"}, recursive=True
        ):
            if kind == "tier":
                continue
            key = safe_path(path.relative_to(self.root).as_posix())
            if kind != "file":
                raise Fault("unsupported_file")
            data = self.ctx.read(path)
            files[key] = (EXEC if info.st_mode & 0o111 else REGULAR, object_data("blob", data)[0])
        return files

    def status(self, staged_only=False, diff=False, target=None):
        head = self.snapshot(self.head)
        working = self.entries if staged_only else self.working()
        rows = []
        for name in sorted(head.keys() | self.entries.keys() | working.keys()):
            if target and name != safe_path(target):
                continue
            old, staged, current = head.get(name), self.entries.get(name), working.get(name)
            if old == staged == current:
                continue
            change = (
                "untracked"
                if old is staged is None
                else "deleted"
                if current is None
                else "added"
                if old is None
                else "modified"
            )
            row = {"path": name, "state": change, "staged": old != staged, "unstaged": staged != current}
            if diff:
                left = staged if staged != current else old
                right = current if staged != current else staged
                before = self.load(left[1], "blob") if left else b""
                after = (
                    self.ctx.read(self.root / name)
                    if right and staged != current
                    else self.load(right[1], "blob")
                    if right
                    else b""
                )
                if len(before) + len(after) > 262144:
                    raise Fault("diff_limit")
                try:
                    row["diff"] = "".join(
                        difflib.unified_diff(
                            before.decode().splitlines(True),
                            after.decode().splitlines(True),
                            "a/" + name,
                            "b/" + name,
                        )
                    )
                except UnicodeError:
                    row["binary"] = True
            rows.append(row)
        return result(rows, "changes")

    def publish(self, **details):
        if any(
            (self.base / lock).exists() for lock in ("index.lock", "HEAD.lock", "MERGE_HEAD", "rebase-merge")
        ):
            raise Fault("repository_busy")
        receipt = self.tx.finish()
        receipt.data.update(details)
        return receipt

    def switch(self, name):
        oid = self.ref(name)
        if not oid:
            raise Fault("unknown_branch")
        before, after = self.snapshot(self.head), self.snapshot(oid)
        working = self.working()
        if before != self.entries or any(working.get(k) != v for k, v in before.items()):
            raise Fault("dirty_worktree")
        for path in sorted(before.keys() | after.keys()):
            if before.get(path) == after.get(path):
                continue
            file = self.root / path
            if path not in before and path in working:
                raise Fault("untracked_collision", path=path)
            self.mkdir(file.parent)
            if path in after:
                self.tx.put(
                    file,
                    self.load(after[path][1], "blob"),
                    replace=path in before,
                    mode=after[path][0] & 0o777,
                )
            else:
                self.tx.put(file, None, replace=True)
        self.tx.put(self.index, index_bytes(after), replace=True)
        self.tx.put(self.base / "HEAD", f"ref: refs/heads/{name}\n".encode(), replace=True)
        return self.publish(branch=name)


def perform(ctx, name, a, incoming):
    if name in ("fetch updates for", "publish branch"):
        raise Fault(
            "provider_unavailable", "No approved remote repository transport is installed.", provider="remote"
        )
    path = ctx.resolve(a["path"], links=False)
    if not inside(path, ctx.cwd):
        raise Fault("outside_workspace", status="denied")
    if name == "start repository in":
        ctx.authorize(path, write=True)
        tx = Change(ctx, name)
        if not stamp(path):
            tx.put(path, DIRECTORY)
        base = path / ".git"
        for relative in ("", "objects", "refs", "refs/heads", "refs/tags"):
            tx.put(base / relative, DIRECTORY)
        tx.put(base / "HEAD", b"ref: refs/heads/main\n")
        tx.put(base / "config", b"[core]\n\trepositoryformatversion = 0\n\tbare = false\n")
        return tx.finish()
    repo = Repository(ctx, path, name)
    if name in ("stage", "unstage"):
        rel = safe_path(path.relative_to(repo.root).as_posix())
        if name == "stage" and path.is_file():
            mode = EXEC if path.stat().st_mode & 0o111 else REGULAR
            repo.entries[rel] = (mode, repo.store("blob", ctx.read(path)))
        elif name == "unstage":
            original = repo.snapshot(repo.head)
            if rel in original:
                repo.entries[rel] = original[rel]
            else:
                repo.entries.pop(rel, None)
        elif rel in repo.entries and not stamp(path):
            del repo.entries[rel]
        else:
            raise Fault("not_a_file")
        repo.tx.put(repo.index, index_bytes(repo.entries), replace=True)
        return repo.publish(path=rel, staged=name == "stage")
    if name == "show conflicts in":
        return result(repo.conflicts)
    if name in ("show changes in", "show staged changes in", "show difference in"):
        return repo.status(name == "show staged changes in", name == "show difference in", a.get("file"))
    if name == "show branches in":
        heads = repo.base / "refs/heads"
        names = {
            p.relative_to(heads).as_posix() for p, *_ in walk(ctx, heads, {}, recursive=True, kind="file")
        }
        return result(
            [
                {"name": b, "current": b == repo.current, "commit": repo.ref(b)}
                for b in sorted(names | {repo.current})
            ]
        )
    if name == "show history of":
        oid, rows = repo.head, []
        rel = None if path == repo.root else safe_path(path.relative_to(repo.root).as_posix())
        while oid:
            ctx.tick(count=1)
            _, parents, message = repo.commit_info(oid)
            previous = parents[0] if parents else None
            if rel is None or repo.snapshot(oid).get(rel) != repo.snapshot(previous).get(rel):
                rows.append({"commit": oid, "parents": parents, "message": message})
            oid = previous
        return result(rows, "history", traversal="first_parent")
    if name == "create branch":
        key = branch(a["branch"])
        if not repo.head:
            raise Fault("no_commit")
        ref = repo.base / "refs/heads" / key
        repo.mkdir(ref.parent)
        repo.tx.put(ref, (repo.head + "\n").encode())
        return repo.publish(branch=key)
    if name == "switch to branch":
        return repo.switch(branch(a["branch"]))
    if name == "commit staged changes in":
        if not a["message"].strip() or repo.entries == repo.snapshot(repo.head):
            raise Fault("nothing_to_commit")
        for _, oid in repo.entries.values():
            repo.load(oid, "blob")
        user = ctx.principal[0]
        author = f"{user} <{user}@the-one.local> {int(time.time())} +0000"
        parent = f"parent {repo.head}\n" if repo.head else ""
        data = f"tree {repo.tree()}\n{parent}author {author}\ncommitter {author}\n\n{a['message']}\n"
        commit = repo.store("commit", data.encode())
        repo.tx.put(repo.base / "refs/heads" / repo.current, (commit + "\n").encode(), replace=True)
        return repo.publish(commit=commit)
    raise Fault("provider_unavailable")
