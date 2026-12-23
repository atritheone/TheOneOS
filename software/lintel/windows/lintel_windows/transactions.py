"""Prepare new archive trees on fixed NTFS. Only Brick can commit the journal."""

import ctypes as c
import hashlib
import msvcrt
import os
import re
import stat
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import windows_brick as brick

from .drives import k
from .files import check_handle, durable_stream, pinned, scope, translate, write_all, write_staged


@lru_cache(maxsize=1)
def writers():
    return ThreadPoolExecutor(max_workers=4, thread_name_prefix="Lintel stage")


def prepare(volumes, target, scratch, entries, held):
    _, _, root = translate(volumes, target)
    _, volume_root, temp = translate(volumes, scratch)
    if (
        temp.parent != root.parent
        or not re.fullmatch(r"\.brick-C[0-9a-f]{16}\.tree", temp.name)
        or not 1 <= len(entries) <= brick.LIMITS["changes"]
    ):
        raise PermissionError()
    with pinned(temp):
        info = temp.lstat()
        if not temp.is_dir() or any(temp.iterdir()) or root.exists():
            raise brick.Fault("stale_revision")
        directories = {temp}
        files = {}
        children = {temp: set()}
        total = 0
        for name, data, digest in entries:
            if not name.startswith(scratch + "/") or "\\" in name or ":" in name:
                raise PermissionError()
            child = temp / name[len(scratch) + 1 :]
            scope(child, volume_root)
            if (
                not child.is_relative_to(temp)
                or child.parent not in directories
                or child in files
                or child in directories
            ):
                raise PermissionError()
            if data is None and digest == "tier":
                directories.add(child)
                children[child] = set()
            else:
                if not isinstance(data, bytes):
                    raise PermissionError()
                raw = data
                total += len(raw)
                if len(raw) > brick.LIMITS["file"] or total > brick.LIMITS["total"]:
                    raise brick.Fault("limit_exceeded")
                if hashlib.sha256(raw).hexdigest() != digest:
                    raise brick.Fault("stale_revision")
                files[child] = raw, bytes.fromhex(digest)
            children[child.parent].add(child.name)
        manifest = {temp: (info.st_ino, None)}
        for folder in sorted(directories - {temp}, key=lambda p: len(p.parts)):
            with pinned(folder.parent, base=temp):
                folder.mkdir()
                manifest[folder] = (folder.lstat().st_ino, None)

        observed = {}

        def stage(item):
            path, (content, digest) = item
            with pinned(path.parent, base=temp):
                stream = durable_stream(path, rename=True)
                try:
                    write_staged(stream, content)
                    current = os.fstat(stream.fileno())
                    if current.st_nlink != 1 or current.st_size != len(content):
                        raise brick.Fault("stale_revision")
                    if len(files) <= 64:
                        # Read the actual staged bytes, then exclude new writers
                        # and renames through final manifest validation.
                        stream.seek(0)
                        if read_digest(stream.fileno(), current.st_size) != digest:
                            raise brick.Fault("stale_revision")
                        observed[path] = current
                        held[path] = stream
                        stream = None
                    return path, (current.st_ino, digest)
                finally:
                    if stream is not None:
                        stream.close()

        pool = writers()
        items = list(files.items())
        for start in range(0, len(items), 8):
            futures = []
            try:
                for item in items[start : start + 8]:
                    futures.append(pool.submit(stage, item))
            finally:
                brick.join_workers(futures)
            manifest.update(f.result() for f in futures)
        return (target, scratch, info.st_ino, manifest, children), observed


def verify_tree(root, manifest, held, children):
    def verify(item):
        path, (identity, digest) = item
        if digest is None:
            with pinned(path, base=root):
                current = path.lstat()
                if (
                    current.st_ino != identity
                    or current.st_file_attributes & 1024
                    or not stat.S_ISDIR(current.st_mode)
                    or set(os.listdir(path)) != children[path]
                ):
                    raise brick.Fault("stale_revision")
        elif path in held:
            info = path.lstat()
            if info.st_ino != identity or info.st_nlink != 1 or info.st_file_attributes & 1024:
                raise brick.Fault("stale_revision")
        else:
            with pinned(path.parent, base=root):
                info, sha = checked_content(path)
                if info.st_ino != identity or sha != digest:
                    raise brick.Fault("stale_revision")

    if held:
        for item in manifest.items():
            verify(item)
        close_held(held)
        return
    items = list(manifest.items())
    for start in range(0, len(items), 16):
        futures = []
        try:
            for item in items[start : start + 16]:
                futures.append(writers().submit(verify, item))
        finally:
            brick.join_workers(futures)


@lru_cache(maxsize=64)
def rename_layout(length):
    class Rename(c.Structure):
        _fields_ = [
            ("replace", c.c_uint),
            ("parent", c.c_void_p),
            ("size", c.c_uint),
            ("name", c.c_char * (length + 2)),
        ]

    return Rename


def rename_new(h, root):
    encoded = str(root).encode("utf-16-le")
    Rename = rename_layout(len(encoded))
    value = Rename(0, None, len(encoded))
    c.memmove(c.addressof(value) + Rename.name.offset, encoded, len(encoded))
    if not k.SetFileInformationByHandle(c.c_void_p(h), 3, c.byref(value), c.sizeof(value)):
        raise c.WinError(c.get_last_error())


def close_held(held):
    while held:
        held.popitem()[1].close()


def publish(volumes, reservation, held):
    target, scratch, identity, manifest, children = reservation
    _, _, root = translate(volumes, target)
    _, _, temp = translate(volumes, scratch)
    with pinned(root.parent, parent_only=True):
        # Hold DELETE on the exact source without sharing delete access.
        # FileRenameInfo with ReplaceIfExists false cannot clobber a late arrival.
        h = k.CreateFileW(str(temp), 0x10080, 3, None, 3, 0x02200000, None)
        if h == c.c_void_p(-1).value:
            raise c.WinError(c.get_last_error())
        try:
            info = temp.lstat()
            if info.st_ino != identity or info.st_file_attributes & 1024:
                raise brick.Fault("stale_revision")
            verify_tree(temp, manifest, held, children)
            rename_new(h, root)
            # Closing members before rename opens a gap for late additions.
            # Check the installed names while still holding the renamed root.
            for folder, expected in children.items():
                installed = root if folder == temp else root / folder.relative_to(temp)
                with pinned(installed, base=root):
                    if set(os.listdir(installed)) != expected:
                        raise brick.Fault("stale_revision")
        finally:
            k.CloseHandle(h)
        if root.lstat().st_ino != identity:
            raise brick.Fault("stale_revision")
        return True


def checked_content(path):
    # Parent is pinned. One handle binds the digest to the object's identity,
    # excluding writers and renames for the entire read.
    h = k.CreateFileW(str(path), 0x80000000, 1, None, 3, 0x00200000, None)
    if h == c.c_void_p(-1).value:
        raise c.WinError(c.get_last_error())
    try:
        check_handle(h)
        fd = msvcrt.open_osfhandle(h, os.O_BINARY | os.O_RDONLY)
    except BaseException:
        k.CloseHandle(h)
        raise
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > brick.LIMITS["file"]:
            raise brick.Fault("stale_revision")
        return info, read_digest(fd, info.st_size)
    finally:
        os.close(fd)


def read_digest(fd, left):
    sha = hashlib.sha256()
    while left:
        data = os.read(fd, min(131072, left))
        if not data:
            raise brick.Fault("stale_revision")
        sha.update(data)
        left -= len(data)
    return sha.digest()


def fingerprint(path):
    info, sha = checked_content(path)
    return info.st_ino, info.st_mtime_ns, sha.hex()


def stage_file(volumes, reservations, held, target, scratch, before, payload):
    from .files import stage

    _, _, path = translate(volumes, target)
    _, _, temp = translate(volumes, scratch)
    if path.parent != temp.parent or path == temp or len(reservations) >= brick.LIMITS["changes"]:
        raise PermissionError()
    with pinned(path.parent, parent_only=True):
        original = fingerprint(path) if before is not None else None
        if original and original[-1] != before or not original and path.exists():
            raise brick.Fault("stale_revision")
        stream, info = stage(temp, payload)
        try:
            digest = read_digest(stream.fileno(), info.st_size).hex()
            staged = (info.st_ino, info.st_mtime_ns, digest)
            reservations[scratch] = (target, original, staged)
            if len(held) < 64:
                held[temp] = stream
                stream = None
            return digest
        finally:
            if stream is not None:
                stream.close()


def commit_file(volumes, reservations, held, target, scratch):
    approved, original, staged = reservations.pop(scratch)
    if approved != target:
        raise PermissionError()
    _, _, path = translate(volumes, target)
    _, _, temp = translate(volumes, scratch)
    with pinned(path.parent, parent_only=True):
        guard = held.pop(temp, None)
        try:
            if guard is None:
                if fingerprint(temp) != staged:
                    raise brick.Fault("stale_revision")
            else:
                info = os.fstat(guard.fileno())
                if info.st_nlink != 1 or info.st_ino != staged[0] or temp.lstat().st_ino != info.st_ino:
                    raise brick.Fault("stale_revision")
            if original is None and guard is not None:
                # Exclusive write-through handle. A late arrival cannot be clobbered.
                rename_new(msvcrt.get_osfhandle(guard.fileno()), path)
                # Read the installed bytes through the same exclusive handle.
                # Bind the visible name to that handle before releasing it.
                guard.seek(0)
                digest = read_digest(guard.fileno(), info.st_size).hex()
                live = path.lstat()
                if (
                    live.st_file_attributes & 1024
                    or live.st_nlink != 1
                    or live.st_ino != info.st_ino
                    or live.st_size != info.st_size
                    or digest != staged[-1]
                ):
                    raise brick.Fault("stale_revision")
                return True
            elif original is None:
                ok = k.MoveFileExW(c.c_wchar_p(str(temp)), c.c_wchar_p(str(path)), 8)
            else:
                if fingerprint(path) != original:
                    raise brick.Fault("stale_revision")
                if guard is not None:
                    guard.close()
                    if fingerprint(temp) != staged:
                        raise brick.Fault("stale_revision")
                # ReplaceFile preserves the destination DACL. Never ignore merge errors.
                ok = k.ReplaceFileW(c.c_wchar_p(str(path)), c.c_wchar_p(str(temp)), None, 0, None, None)
            if not ok:
                raise c.WinError(c.get_last_error())
        finally:
            if guard is not None:
                guard.close()
        new = fingerprint(path)
        if new[0] != staged[0] or new[-1] != staged[-1]:
            raise brick.Fault("stale_revision")
        return True


class WindowsSegment(brick.Segment):
    """One NTFS append stream per change, readable by Brick's BRICK3 reader."""

    def __init__(self, path, doc, raw, checksum):
        self.path = path
        self.cid = doc["id"]
        self.position = len(raw)
        self.last = checksum
        self.number = 1
        self.uncertain = False
        tmp = path.with_suffix(".intent")
        with pinned(path.parent, parent_only=True):
            self.output = durable_stream(tmp, rename=True, journal=True)
            try:
                write_all(self.output, raw)
                self.inode = os.fstat(self.output.fileno()).st_ino
                self.check()
                rename_new(msvcrt.get_osfhandle(self.output.fileno()), path)
            except BaseException:
                self.output.close()
                tmp.unlink(missing_ok=True)
                raise

    def check(self):
        info = os.fstat(self.output.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_ino != self.inode
            or info.st_size != self.position
        ):
            brick.invalid_segment()

    def commit(self, doc):
        # A terminal frame must be readable by the existing replay parser.
        if any(e["revision"][:4] != e["staged"][:4] for e in doc["entries"]):
            raise brick.Fault("stale_revision")
        super().commit(doc)

    def write_frame(self, phase, raw):
        self.check()
        self.uncertain = phase == "committed"
        write_all(self.output, raw)
