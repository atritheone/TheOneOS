"""Prepare new archive trees on fixed NTFS. Only Brick can commit the journal."""

import base64
import ctypes as c
import hashlib
import os
import re
import stat
from functools import lru_cache
from concurrent.futures import ThreadPoolExecutor

import windows_brick as brick

from .drives import k
from .files import pinned, translate


@lru_cache(maxsize=1)
def writers():
    return ThreadPoolExecutor(max_workers=4, thread_name_prefix="Lintel stage")


def prepare(volumes, target, scratch, entries):
    _, _, root = translate(volumes, target)
    _, _, temp = translate(volumes, scratch)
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
        total = 0
        for name, data, digest in entries:
            _, _, child = translate(volumes, name)
            if (
                not child.is_relative_to(temp)
                or child.parent not in directories
                or child in files
                or child in directories
            ):
                raise PermissionError()
            if data is None and digest == "tier":
                directories.add(child)
            else:
                raw = base64.b64decode(data, validate=True)
                total += len(raw)
                if len(raw) > brick.LIMITS["file"] or total > brick.LIMITS["total"]:
                    raise brick.Fault("limit_exceeded")
                if hashlib.sha256(raw).hexdigest() != digest:
                    raise brick.Fault("stale_revision")
                files[child] = raw
        manifest = {temp: (info.st_ino, None)}
        for folder in sorted(directories - {temp}, key=lambda p: len(p.parts)):
            with pinned(folder.parent, base=temp):
                folder.mkdir()
                manifest[folder] = (folder.lstat().st_ino, None)

        def stage(item):
            path, content = item
            with pinned(path.parent, base=temp), path.open("xb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
                current = os.fstat(stream.fileno())
                if current.st_nlink != 1:
                    raise brick.Fault("stale_revision")
                return path, (current.st_ino, hashlib.sha256(content).digest())

        pool = writers()
        items = list(files.items())
        for start in range(0, len(items), 8):
            futures = [pool.submit(stage, item) for item in items[start : start + 8]]
            try:
                manifest.update(f.result() for f in futures)
            finally:
                for f in futures:
                    f.exception()
        return (target, scratch, info.st_ino, manifest)


def verify_tree(root, manifest):
    children = {}
    for path, (_, digest) in manifest.items():
        if digest is None:
            children[path] = set()
        if path != root:
            children[path.parent].add(path.name)
    for path, (identity, digest) in manifest.items():
        with pinned(path, base=root):
            current = path.lstat()
            if current.st_ino != identity or current.st_file_attributes & 1024:
                raise brick.Fault("stale_revision")
            if digest is None:
                if not stat.S_ISDIR(current.st_mode) or set(os.listdir(path)) != children[path]:
                    raise brick.Fault("stale_revision")
            elif stat.S_ISREG(current.st_mode) and current.st_nlink == 1:
                with path.open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").digest() != digest:
                        raise brick.Fault("stale_revision")
            else:
                raise brick.Fault("stale_revision")


def publish(volumes, reservation):
    target, scratch, identity, manifest = reservation
    _, _, root = translate(volumes, target)
    _, _, temp = translate(volumes, scratch)
    with pinned(root.parent):
        # Hold DELETE on the exact source without sharing delete access.
        # FileRenameInfo with ReplaceIfExists false cannot clobber a late arrival.
        h = k.CreateFileW(str(temp), 0x10080, 3, None, 3, 0x02200000, None)
        if h == c.c_void_p(-1).value:
            raise c.WinError(c.get_last_error())
        try:
            info = temp.lstat()
            if info.st_ino != identity or info.st_file_attributes & 1024:
                raise brick.Fault("stale_revision")
            verify_tree(temp, manifest)
            encoded = str(root).encode("utf-16-le")

            class Rename(c.Structure):
                _fields_ = [
                    ("replace", c.c_uint),
                    ("parent", c.c_void_p),
                    ("size", c.c_uint),
                    ("name", c.c_char * (len(encoded) + 2)),
                ]

            value = Rename(0, None, len(encoded))
            c.memmove(c.addressof(value) + Rename.name.offset, encoded, len(encoded))
            if not k.SetFileInformationByHandle(c.c_void_p(h), 3, c.byref(value), c.sizeof(value)):
                raise c.WinError(c.get_last_error())
        finally:
            k.CloseHandle(h)
        if root.lstat().st_ino != identity:
            raise brick.Fault("stale_revision")
        return True


def fingerprint(path):
    with pinned(path):
        info = path.lstat()
        if not path.is_file() or info.st_nlink != 1 or info.st_size > brick.LIMITS["file"]:
            raise brick.Fault("stale_revision")
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        return info.st_ino, info.st_mtime_ns, digest


def stage_file(volumes, reservations, target, scratch, before, payload):
    from .files import stage

    _, _, path = translate(volumes, target)
    _, _, temp = translate(volumes, scratch)
    if path.parent != temp.parent or path == temp or len(reservations) >= brick.LIMITS["changes"]:
        raise PermissionError()
    with pinned(path.parent):
        original = fingerprint(path) if before is not None else None
        if original and original[-1] != before or not original and path.exists():
            raise brick.Fault("stale_revision")
        digest = stage(volumes, scratch, payload)
        staged = fingerprint(temp)
        if staged[-1] != digest:
            raise brick.Fault("stale_revision")
        reservations[scratch] = (target, original, staged)
        return digest


def commit_file(volumes, reservations, target, scratch):
    approved, original, staged = reservations.pop(scratch)
    if approved != target:
        raise PermissionError()
    _, _, path = translate(volumes, target)
    _, _, temp = translate(volumes, scratch)
    with pinned(path.parent):
        if fingerprint(temp) != staged:
            raise brick.Fault("stale_revision")
        if original is None:
            # Write-through, no overwrite. A competing create always wins.
            ok = k.MoveFileExW(c.c_wchar_p(str(temp)), c.c_wchar_p(str(path)), 8)
        else:
            if fingerprint(path) != original:
                raise brick.Fault("stale_revision")
            # ReplaceFile preserves the destination DACL. Never ignore merge errors.
            ok = k.ReplaceFileW(c.c_wchar_p(str(path)), c.c_wchar_p(str(temp)), None, 0, None, None)
        if not ok:
            raise c.WinError(c.get_last_error())
        new = fingerprint(path)
        if new[0] != staged[0] or new[-1] != staged[-1]:
            raise brick.Fault("stale_revision")
        return True
