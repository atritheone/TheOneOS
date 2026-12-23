"""Read-only Windows backend using the same Brick implementation as the guest."""

import contextlib
import ctypes as c
import msvcrt
import os
import threading
from pathlib import Path

import windows_brick as brick

from .drives import BAD, guid, k

FILES = (
    "list files",
    "list tiers",
    "search files",
    "search tiers",
    "search",
    "hash",
    "read",
)
BLOCKED = {"system volume information", "$recycle.bin"}
HIDDEN = BLOCKED | {"pagefile.sys", "swapfile.sys", "hiberfil.sys", "dumpstack.log.tmp"}


def scope(path, root):
    bits = path.relative_to(root).parts
    if (
        bits
        and bits[0].casefold() in BLOCKED
        or any(bit in (".", "..") or os.path.isreserved(bit) for bit in bits)
    ):
        raise brick.Fault("protected_target", status="denied")


def translate(volumes, name):
    number, sep, rest = name.partition("/")
    if (
        not sep
        or not number.isdigit()
        or int(number) not in volumes
        or "\\" in rest
        or ":" in rest
    ):
        raise brick.Fault(
            "windows_tier_required", "Choose a Windows working tier such as 2/work."
        )
    number = int(number)
    root, uid = volumes[number]
    if guid(root) != uid:
        raise brick.Fault("drive_unavailable")
    if rest.startswith("/") or ".." in rest.split("/"):
        raise brick.Fault("outside_drive", status="denied")
    path = root / rest
    scope(path, root)
    return number, root, path


def handle(path, access):
    h = k.CreateFileW(str(path), access, 3, None, 3, 0x02200000, None)
    if h == BAD:
        raise c.WinError(c.get_last_error())
    return h


@contextlib.contextmanager
def pinned(path):
    # Open one component at a time without following a reparse point. Keep
    # ancestors open without FILE_SHARE_DELETE through the operation.
    with contextlib.ExitStack() as stack:
        for parent in (*reversed(path.parents), path):
            if parent == Path(parent.anchor):
                continue
            h = handle(parent, 0x80)
            stack.callback(k.CloseHandle, h)
            if parent.lstat().st_file_attributes & 1024:
                raise brick.Fault("link_target_required", status="denied")
        yield


class Reader(brick.Context):
    def __init__(self, number, root):
        self.root = self.cwd = self.state_parent = root
        self.drives = {number: root}
        self.drive_order = [number]
        self.host = None
        self.cancel, self.stop = threading.Event(), threading.Event()
        self.begin()

    def _scope(self, path, write=False):
        if write:
            raise PermissionError()
        scope(path, self.root)
        return self.drive(path)

    def omit_entry(self, root, entry):
        return (
            (root == self.root and entry.name.casefold() in HIDDEN)
            or entry.is_symlink()
            or entry.is_junction()
        )

    def metadata(self, path):
        if self.metrics is not None:
            self.metrics["metadata"] = self.metrics.get("metadata", 0) + 1
        self._scope(path)
        info = path.lstat()
        if info.st_file_attributes & 1024:
            raise brick.Fault("link_target_required", status="denied")
        return info

    def open_observed(self, path):
        self._scope(path)
        with self.pin(path.parent):
            h = handle(path, 0x80000000)
            try:
                if path.lstat().st_file_attributes & 1024:
                    raise brick.Fault("link_target_required", status="denied")
                return msvcrt.open_osfhandle(h, os.O_RDONLY | os.O_BINARY)
            except BaseException:
                k.CloseHandle(h)
                raise

    def open(self, path, *, observed=None):
        return super().open(
            path, observed=self.metadata(path) if observed is None else observed
        )

    @contextlib.contextmanager
    def pin(self, folder):
        if folder == self.anchor or self.anchor.is_relative_to(folder):
            yield
            return
        with pinned(folder):
            yield

    def scan(self, folder):
        with self.pin(folder), os.scandir(folder) as entries:
            yield from entries


def run(volumes, request):
    name = request["name"]
    if name not in FILES:
        raise PermissionError()
    number, root, path = translate(volumes, request["path"])
    reader = Reader(number, root)
    reader.metrics = {} if os.getenv("LINTEL_MEASURE_IO") == "1" else None
    reader.path_fields = request["fields"]
    reader.revealed = request["hidden"]
    args = dict(request["args"])
    if "path" in args:
        args["path"] = request["path"]
    else:
        reader.cwd = path
    reader.anchor = path
    with pinned(path):
        # Array links are a Brick file format. Preserve guest link resolution
        # and use the guest stream for sources too large to batch.
        if path.is_file():
            length = path.stat().st_size
            if name == "read" and length > 1024 * 1024:
                return {"guest_required": True}
            if 10 < length <= 16384:
                with path.open("rb") as stream:
                    if stream.read(10) == b"T1OS link\n":
                        return {"guest_required": True}
        result = brick.perform_files(reader, name, args, ())
        rows, size = [], 0
        for row in result.items:
            size += len(brick.encode(row))
            if size > brick.LIMITS["output"] or len(rows) >= brick.LIMITS["rows"]:
                raise brick.Fault("limit_exceeded")
            rows.append(row)
        reader.recheck(reader.versions)
    return dict(
        counters=reader.metrics,
        items=rows,
        code=result.code,
        status=result.status,
        data=result.data,
        schema=result.schema,
        predicate=result.predicate,
        bytes=reader.bytes,
        entries=reader.entries,
        observations={reader.display(p): key for p, key in reader.versions.items()},
    )


def verify(volumes, records):
    from itertools import groupby

    for prefix, group in groupby(records, lambda name: name.rpartition("/")[0]):
        first = next(group)
        number, root, path = translate(volumes, first)
        reader = Reader(number, root)
        with pinned(path.parent):
            for name in (first, *group):
                child = path.parent / name.rpartition("/")[2]
                if child.parent != path.parent or reader.display(child) != name:
                    raise brick.Fault("stale_revision")
                if brick.statkey(reader.metadata(child)) != tuple(records[name]):
                    raise brick.Fault("stale_revision", path=name)
    return True


def stage(volumes, target, payload):
    """Only create an exclusive journal-owned temporary. Brick publishes it."""
    import base64
    import hashlib
    import re

    number, root, path = translate(volumes, target)
    temporary = re.fullmatch(r"\.brick-C[0-9a-f]{16}-[0-9]{1,4}\.tmp", path.name)
    if not temporary:
        raise PermissionError()
    data = base64.b64decode(payload, validate=True)
    if len(data) > brick.LIMITS["file"]:
        raise brick.Fault("file_too_large")
    with pinned(path.parent):
        if guid(root) != volumes[number][1]:
            raise brick.Fault("drive_unavailable")
        with path.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            key = os.fstat(stream.fileno())
            if key.st_size != len(data) or key.st_nlink != 1:
                raise brick.Fault("stale_revision")
        if path.lstat().st_ino != key.st_ino:
            raise brick.Fault("stale_revision")
    return hashlib.sha256(data).hexdigest()
