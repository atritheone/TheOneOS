"""Windows file access, staged writes and recoverable archive transactions."""

import contextlib
import ctypes as c
import hashlib
import json
import msvcrt
import os
import re
import stat
import struct
import threading
import time
from collections import OrderedDict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

import windows_brick as brick
from .storage import BAD, guid, k

FILES = (
    "list files",
    "list tiers",
    "search files",
    "search tiers",
    "search",
    "hash",
    "read",
)
PIPELINE = FILES + (
    "verify",
    "list contents of",
    "check json",
    "show outline of",
    "show dependencies of",
    "find references to",
    "find definition",
)
REDUCERS = sorted(brick.CONSUMERS - {"join with value", "combine with value", "show value"})


@lru_cache(maxsize=1)
def language():
    from importlib.resources import files

    return brick.Language(
        json.loads(files(__package__).joinpath("directives.json").read_bytes()), windows=True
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
    if not sep or not number.isdigit() or int(number) not in volumes or "\\" in rest or ":" in rest:
        raise brick.Fault("windows_tier_required", "Choose a Windows working tier such as 2/work.")
    number = int(number)
    root, uid = volumes[number]
    if guid(root) != uid:
        raise brick.Fault("drive_unavailable")
    if rest.startswith("/") or ".." in rest.split("/"):
        raise brick.Fault("outside_drive", status="denied")
    path = root / rest
    scope(path, root)
    return number, root, path


def handle(path, access, *, share=3):
    h = k.CreateFileW(str(path), access, share, None, 3, 0x02200000, None)
    if h == BAD:
        raise c.WinError(c.get_last_error())
    return h


_pins = threading.local()


@contextlib.contextmanager
def hold_parents(*, reuse=False):
    previous = getattr(_pins, "active", None)
    if reuse and previous is not None:
        yield
        return
    cache = _pins.active = {}
    try:
        yield
    finally:
        _pins.active = previous
        for h in reversed(cache.values()):
            k.CloseHandle(h)


@contextlib.contextmanager
def pinned(path, *, base=None, parent_only=False):
    # Open one component at a time without following a reparse point. Keep
    # ancestors open without FILE_SHARE_DELETE through the operation.
    if base is not None and not brick.inside(path, base):
        raise PermissionError()
    # Relative publication paths must be released before the tree is
    # renamed. Only the reader asks to retain relative parent handles.
    cache = getattr(_pins, "active", None) if base is None or parent_only else None
    if cache is not None and str(path) in cache:
        yield
        return
    held = []
    try:
        start = len(base.parts) if base is not None else 1
        parts = path.parts
        count = len(parts)
        for index in range(start, count):
            if index + 1 == count:
                key = str(path)
            elif path.anchor:
                key = path.anchor + "\\".join(parts[1:index + 1])
            else:
                key = str(path.parents[count - index - 2])
            if cache is not None and key in cache:
                continue
            h = handle(key, 0x80)
            held.append(h)
            check_handle(h)
            if (
                cache is not None
                and (parent_only or index + 1 < count)
                and len(cache) < 64
            ):
                cache[key] = held.pop()
        yield
    finally:
        for h in reversed(held):
            k.CloseHandle(h)


def check_handle(h):
    info = (c.c_uint32 * 2)()
    if not k.GetFileInformationByHandleEx(c.c_void_p(h), 9, info, 8):
        raise c.WinError(c.get_last_error())
    if info[0] & 1024:
        raise brick.Fault("link_target_required", status="denied")


def open_leaf(path, *, share=3):
    """Read from the exact non-reparse handle checked under a pinned parent."""
    h = k.CreateFileW(str(path), 0x80000000, share, None, 3, 0x00200000, None)
    if h == BAD:
        raise c.WinError(c.get_last_error())
    try:
        check_handle(h)
        return msvcrt.open_osfhandle(h, os.O_BINARY | os.O_RDONLY)
    except BaseException:
        k.CloseHandle(h)
        raise


def directory_info(folder, device):
    """FILE_ID_EXTD_DIR_INFO on NTFS. The final check always uses live metadata."""
    h = handle(folder, 0x81)
    try:
        check_handle(h)
        buf = c.create_string_buffer(65536)
        first = True
        while k.GetFileInformationByHandleEx(c.c_void_p(h), 20 if first else 19, buf, len(buf)):
            first = False
            pos = 0
            while True:
                offset, _, _, _, write, _, size, _, attrs, length, _, tag = struct.unpack_from(
                    "<II6q4I", buf, pos
                )
                end = pos + 88 + length
                if (
                    end > len(buf)
                    or length % 2
                    or not length
                    or offset
                    and (offset < 88 + length or offset % 8 or pos + offset + 88 > len(buf))
                ):
                    raise OSError("Invalid directory record")
                name = buf[pos + 88 : end].decode("utf-16-le", "surrogatepass")
                if name not in (".", ".."):
                    if "/" in name or "\\" in name or "\0" in name:
                        raise PermissionError()
                    identity = int.from_bytes(buf[pos + 72 : pos + 88], "little")
                    info = None
                    if identity and not attrs & (16 | 1024):
                        info = SimpleNamespace(
                            st_mode=brick.stat.S_IFREG,
                            st_dev=device,
                            st_ino=identity,
                            st_size=size,
                            st_mtime_ns=(write - 116444736000000000) * 100,
                            st_mtime=(write - 116444736000000000) / 10000000,
                        )
                    yield name, tag, info
                if not offset:
                    break
                pos += offset
        error = c.get_last_error()
        if error != 18:
            raise c.WinError(error)
    finally:
        k.CloseHandle(h)


FILE_CODECS = {"cp1252": "cp1252", "windows1252": "cp1252", "ansi": "mbcs", "oem": "oem"}


class FileIndexes:
    """Bounded NTFS line positions and literal counts. No open handles or source text."""

    def __init__(self, volumes):
        self.roots = {root for root, _ in volumes.values()}
        self.lock = threading.Lock()
        self.entries = OrderedDict()
        self.searches = OrderedDict()

    def change(self, path, source, version):
        # On Windows st_ctime is creation time. Read NTFS ChangeTime on the
        # authorised descriptor, including for a same-size edit with restored mtime.
        if (not version[1] or version[2] > brick.LIMITS["total"]
                or Path(path.anchor) not in self.roots):
            return None
        fd = source.fileno()
        basic = (c.c_longlong * 5)()
        if not k.GetFileInformationByHandleEx(c.c_void_p(msvcrt.get_osfhandle(fd)), 0, basic, c.sizeof(basic)):
            return None
        if brick.statkey(os.fstat(fd)) != version:
            raise brick.Fault("stale_revision")
        return basic[3] or None

    def lookup(self, ctx, path, source, version):
        index = brick.LineOffsets(version)
        index.change = self.change(path, source, version)
        if index.change is not None:
            with self.lock:
                old = self.entries.get(str(path))
                if old and (old.version, old.change) == (version, index.change):
                    # Work on a private copy. A cancelled scan never publishes
                    # an unfinished block or mutates a concurrent reader's copy.
                    index.counts = old.counts.copy()
                    index.unterminated = old.unterminated
                    index.exact = old.exact.copy()
                    if ctx.metrics is not None:
                        ctx.metrics["line_index_hits"] = ctx.metrics.get("line_index_hits", 0) + 1
        return index

    def publish(self, path, source, index):
        if index.change is None:
            return
        if index.change != self.change(path, source, index.version):
            raise brick.Fault("stale_revision")
        with self.lock:
            # Concurrent ranges can complete out of order. Keep the longest
            # verified prefix and merge the most recent exact positions.
            old = self.entries.get(str(path))
            if old and (old.version, old.change) == (index.version, index.change):
                if len(old.counts) > len(index.counts):
                    index.counts, index.unterminated = old.counts, old.unterminated
                merged = {**old.exact, **index.exact}
                index.exact = dict(list(merged.items())[-32:])
            self.entries[str(path)] = index
            self.entries.move_to_end(str(path))
            if len(self.entries) > 32:
                self.entries.popitem(last=False)

    def count_key(self, path, source, version, expression):
        change = self.change(path, source, version)
        if change is None:
            return None
        # The flags and escaped expression distinguish case and word boundaries.
        query = brick.digest(brick.encode((expression.pattern, expression.flags)))
        return str(path), version, change, query

    def count(self, key):
        with self.lock:
            if key in self.searches:
                self.searches.move_to_end(key)
                return self.searches[key]

    def save_count(self, key, lines, matches):
        with self.lock:
            self.searches[key] = lines, matches
            self.searches.move_to_end(key)
            if len(self.searches) > 128:
                self.searches.popitem(last=False)


class Reader(brick.Context):
    file_codecs = FILE_CODECS
    debit = None

    def tick(self, size=0, count=0):
        # Charge the shared request while the step still owns the result.
        # Its normal failure path can then retain every other branch receipt.
        if self.debit and (size or count):
            self.debit(size, count)
        super().tick(size, count)

    def __init__(self, number, root):
        self.root = self.cwd = self.state_parent = root
        self.drives = {number: root}
        self.drive_order = [number]
        self.host = self.anchor = None
        self.gui = False
        self.scanned = {}
        self.checked = set()
        self.source = None
        self.saved_source = None
        self.offsets = brick.OrderedDict()
        self.cancel, self.stop = threading.Event(), threading.Event()
        self.begin()

    def display(self, path=None):
        path = self.cwd if path is None else path
        if isinstance(path, Path) and path.anchor == self.root.anchor:
            return str(self.drive_order[0]) + "/" + "/".join(path.parts[1:])
        return super().display(path)

    def _scope(self, path, write=False):
        if write:
            raise PermissionError()
        if path not in self.checked:
            if self.anchor is not None and self.anchor != self.root and path.parent == self.anchor:
                if os.path.isreserved(path.name):
                    raise brick.Fault("protected_target", status="denied")
            else:
                scope(path, self.root)
            self.checked.add(path)
        return self.drive_order[0]

    def omit_entry(self, root, entry):
        from .storage import APP, DATA

        return (
            (root == DATA.parent and entry.name.lower() == DATA.name.lower())
            or (root == APP.parent and entry.name.lower() == APP.name.lower())
            or (root == self.root and entry.name.casefold() in HIDDEN)
            or (
                entry.tag in (0xA000000C, 0xA0000003)
                if hasattr(entry, "tag")
                else entry.is_symlink() or entry.is_junction()
            )
        )

    def metadata(self, path):
        if self.metrics is not None:
            self.metrics["metadata"] = self.metrics.get("metadata", 0) + 1
        self._scope(path)
        cached = self.scanned.pop((path.parent, path.name), None) if self.scanned else None
        if cached is not None:
            return cached
        if self.anchor is not None and (path == self.anchor or path.parent == self.anchor):
            info = path.lstat()
        else:
            with self.pin(path.parent):
                info = path.lstat()
        if info.st_file_attributes & 1024:
            raise brick.Fault("link_target_required", status="denied")
        return info

    def open_observed(self, path):
        self._scope(path)
        with self.pin(path.parent):
            return open_leaf(path)

    def read(self, path, maximum=brick.LIMITS["file"], *, observed=None):
        # Enumeration gives us a bounded size. Check it on the open object
        # and after reading. recheck() still checks the live name before return.
        if (
            observed is None
            or observed.st_size > min(65536, maximum)
            or self.saved_source is not None
            or not brick.stat.S_ISREG(observed.st_mode)
        ):
            return super().read(path, maximum, observed=observed)
        key = self.record(path, brick.statkey(observed))
        if self.metrics is not None:
            self.metrics["content_opens"] = self.metrics.get("content_opens", 0) + 1
        fd = self.open_observed(path)
        try:
            if brick.statkey(os.fstat(fd)) != key:
                raise brick.Fault("stale_revision")
            raw = os.read(fd, observed.st_size + 1)
            if len(raw) != observed.st_size or brick.statkey(os.fstat(fd)) != key:
                raise brick.Fault("stale_revision")
            self.tick(len(raw))
            return raw
        finally:
            os.close(fd)

    def open(self, path, *, observed=None):
        if self.saved_source is not None and path == self.source:
            stream, key = self.saved_source
            self.saved_source = None
            self.record(path, key)
            return stream
        return super().open(path, observed=self.metadata(path) if observed is None else observed)

    @contextlib.contextmanager
    def pin(self, folder):
        if self.anchor is not None and (folder == self.anchor or self.anchor.is_relative_to(folder)):
            yield
            return
        if self.anchor is None:
            with pinned(folder):
                yield
            return
        # Hold the checked suffix through the final recheck. A sibling read
        # reuses live handles, never cached file data or a prior request's path.
        with pinned(folder, base=self.anchor, parent_only=True):
            yield

    def scan(self, folder):
        with self.pin(folder):
            if folder in self.versions:
                started = False
                try:
                    for name, tag, info in directory_info(folder, self.versions[folder][0]):
                        started = True
                        if info is not None:
                            self.scanned[folder, name] = info
                        yield SimpleNamespace(name=name, tag=tag)
                    return
                except OSError as exc:
                    if started or getattr(exc, "winerror", None) not in (1, 50, 87):
                        raise
            with os.scandir(folder) as entries:
                yield from entries

    def recheck(self, versions, code="stale_revision"):
        # Directory enumeration can contain delayed NTFS attributes. Validate
        # every consumed file from storage under a pinned parent before return.
        self.scanned.clear()
        if self.metrics is not None:
            self.metrics["rechecks"] = self.metrics.get("rechecks", 0) + len(versions)
        groups = {}
        for path, key in versions.items():
            groups.setdefault(path.parent, []).append((path, key))
        for parent, items in groups.items():
            with self.pin(parent):
                for path, key in items:
                    try:
                        live = path.lstat()
                    except FileNotFoundError:
                        raise brick.Fault(code, path=self.display(path)) from None
                    if live.st_file_attributes & 1024 or brick.statkey(live) != key:
                        raise brick.Fault(code, path=self.display(path))


def edit_source(volumes, path):
    """An immutable before-image. Publication must still recheck the live revision."""

    number, root, target = translate(volumes, path)
    reader = Reader(number, root)
    reader.anchor = target
    with pinned(target):
        info = reader.metadata(target)
        if not brick.stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 1024**2:
            return None
        data = reader.read(target, observed=info)
        if data.startswith(b"T1OS link\n"):
            return None
        reader.recheck(reader.versions)
        return dict(data=data, key=reader.versions[target])


def copy_files(volumes, path, pattern, wildcard):
    number, root, folder = translate(volumes, path)
    reader = Reader(number, root)
    reader.anchor = reader.cwd = folder
    with pinned(folder):
        if not folder.is_dir() or not pattern or "/" in pattern or "\\" in pattern or pattern in (".", ".."):
            return None
        if not wildcard:
            if os.path.isreserved(pattern):
                return None
            source = folder / pattern
            info = source.lstat()
            if info.st_file_attributes & 1024 or not brick.stat.S_ISREG(info.st_mode):
                return None
            # A literal source needs no wildcard enumeration. Bind the read
            # and its mode to this observation and recheck the live name.
            selected = [source]
        else:
            selected = brick.selection(reader, pattern, True, False)
        items = []
        for source in selected:
            if source.parent != folder:
                raise PermissionError()
            if wildcard:
                info = reader.metadata(source)
            data = reader.read(source, observed=info)
            if reader.bytes > brick.LIMITS["output"]:
                raise brick.Fault("change_too_large")
            items.append((source.name, data, brick.stat.S_IMODE(info.st_mode) & 0o777))
        reader.recheck(reader.versions)
        return dict(
            bytes=reader.bytes,
            entries=reader.entries,
            items=items,
            observations={reader.display(p): key for p, key in reader.versions.items()},
        )


def pack(volumes, path, target, options):
    number, root, source = translate(volumes, path)
    drive, _, destination = translate(volumes, target)
    if number != drive:
        raise PermissionError()
    reader = Reader(number, root)
    reader.anchor = source
    with pinned(source), hold_parents():
        if not source.is_dir():
            raise brick.Fault("stale_revision")
        payload = brick.pack(reader, source, destination, options)
        reader.recheck(reader.versions)
        return dict(
            bytes=reader.bytes,
            entries=reader.entries,
            data=payload,
            observations={reader.display(p): key for p, key in reader.versions.items()},
        )


def pipeline(volumes, path, steps, seconds, cancel=None, *, indexes=None, source=None, pool=None, debit=None):
    """Execute a complete effect-free request under a single authorized anchor."""
    name = steps[0][0]
    if name not in PIPELINE or any(s[0] not in REDUCERS for s in steps[1:]):
        raise PermissionError()
    number, root, target = translate(volumes, path)
    lang = language()
    plan = []
    for i, (op, args, span) in enumerate(steps):
        spec = lang.by_name[op]
        if spec.effect != "read" or "reference" in args or args.get("each"):
            raise PermissionError()
        if i == 0:
            args = dict(args)
            for field in ("source", "path"):
                if field in args:
                    args[field] = path
        plan.append(brick.Step(spec, args, "then" if i else "start", tuple(span), op))
    ctx = Reader(number, root)
    ctx.language = lang
    ctx.file_indexes = indexes
    ctx.batch_source = source
    ctx.source_pool = pool
    ctx.debit = debit
    if cancel is not None:
        ctx.cancel = cancel
    ctx.metrics = {} if os.getenv("LINTEL_MEASURE_IO") == "1" else None
    ctx.anchor = ctx.source = ctx.cwd = target
    ctx.deadline = min(ctx.deadline, time.monotonic() + seconds)
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(pinned(target))
            stack.enter_context(hold_parents())
        except (FileNotFoundError, NotADirectoryError):
            return None
        info = ctx.metadata(target)
        if brick.stat.S_ISREG(info.st_mode) and 10 < info.st_size <= 16384:
            stream = stack.enter_context(ctx.open(target, observed=info))
            if stream.read(10) == b"T1OS link\n":
                return None
            stream.seek(0)
            ctx.saved_source = contextlib.nullcontext(stream), brick.statkey(info)
        brick.validate(ctx, plan)
        reply = brick.chain(ctx, plan)
        # The owner needs the same stamps for later pages and reuse as it
        # does for the final cross-branch revision check in an 'also' batch.
        reply["observations"] = ctx.versions
        if guid(root) != volumes[number][1]:
            raise brick.Fault("drive_unavailable")
        reply.update(counters=ctx.metrics, large_stream=ctx.large_stream)
        return reply


def run(volumes, request):
    name = request["name"]
    if name not in FILES:
        raise PermissionError()
    number, root, path = translate(volumes, request["path"])
    reader = Reader(number, root)
    reader.metrics = {} if os.getenv("LINTEL_MEASURE_IO") == "1" else None
    if name == "search":
        reader.input_limit = brick.LIMITS["search_bytes"]
    reader.path_fields = request["fields"]
    reader.revealed = request["hidden"]
    args = dict(request["args"])
    if "path" in args:
        args["path"] = request["path"]
    else:
        reader.cwd = path
    reader.anchor = path
    with pinned(path), hold_parents():
        # Array links are a Brick file format. Preserve Brick link resolution
        # and use the shared stream for sources too large to batch.
        if path.is_file():
            length = path.stat().st_size
            if name == "read" and length > 1024 * 1024:
                return {"shared_required": True}
            if 10 < length <= 16384:
                with path.open("rb") as stream:
                    if stream.read(10) == b"T1OS link\n":
                        return {"shared_required": True}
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


@hold_parents(reuse=True)
def verify(volumes, records):
    from itertools import groupby

    for _, names in groupby(records, lambda name: name.rpartition("/")[0]):
        first = next(names)
        number, _, path = translate(volumes, first)
        parent = path.parent
        with pinned(parent, parent_only=True):
            for name in (first, *names):
                child = path if name == first else parent / name.rpartition("/")[2]
                if (
                    child.parent != parent
                    or os.path.isreserved(child.name)
                    or name != str(number) + "/" + "/".join(child.parts[1:])
                ):
                    raise brick.Fault("stale_revision")
                current = child.lstat()
                if current.st_file_attributes & 1024 or brick.statkey(current) != tuple(records[name]):
                    raise brick.Fault("stale_revision", path=name)
    return True


def durable_stream(path, *, rename=False, journal=False):
    # CREATE_NEW inside a pinned directory. NTFS write-through
    # flushes each write before it returns. Share reads only, never deletion.
    access = (0x40000000 if journal else 0xC0000000) | (0x10000 if rename else 0)
    h = k.CreateFileW(str(path), access, 1, None, 1, 0x80200080, None)
    if h == BAD:
        raise c.WinError(c.get_last_error())
    try:
        check_handle(h)
        fd = msvcrt.open_osfhandle(h, (os.O_WRONLY if journal else os.O_RDWR) | os.O_BINARY)
    except BaseException:
        k.CloseHandle(h)
        raise
    return os.fdopen(fd, "wb" if journal else "r+b", buffering=0)


def write_all(stream, data):
    view = memoryview(data)
    while view:
        size = stream.write(view)
        if not size:
            raise OSError("short write")
        view = view[size:]


def write_staged(stream, payload):
    """Remove an incomplete private file while its creating handle is exclusive."""
    try:
        write_all(stream, payload)
    except BaseException:
        # FileDispositionInfo targets only the object we created. If deletion
        # is denied, leave the evidence for normal recovery. Never reopen a
        # name after losing the guard to clean up a failed write.
        h = c.c_void_p(msvcrt.get_osfhandle(stream.fileno()))
        delete = c.c_ubyte(1)
        k.SetFileInformationByHandle(h, 4, c.byref(delete), c.sizeof(delete))
        raise


def stage(path, payload):
    """The caller has translated the destination and pinned its parent."""
    import re

    if not re.fullmatch(r"\.brick-C[0-9a-f]{16}-[0-9]{1,4}\.tmp", path.name):
        raise PermissionError()
    if not isinstance(payload, bytes):
        raise PermissionError()
    if len(payload) > brick.LIMITS["file"]:
        raise brick.Fault("file_too_large")
    stream = durable_stream(path, rename=True)
    try:
        write_staged(stream, payload)
        key = os.fstat(stream.fileno())
        if key.st_size != len(payload) or key.st_nlink != 1:
            raise brick.Fault("stale_revision")
        stream.seek(0)
        return stream, key
    except BaseException:
        stream.close()
        raise


# Staging and journal operations


@lru_cache(maxsize=1)
def writers():
    return ThreadPoolExecutor(max_workers=4, thread_name_prefix="Lintel stage")


def work_window(fn, items, tick=None):
    """Keep four workers busy without a barrier after every small group."""
    source = iter(items)
    pending = set()
    try:
        while True:
            while len(pending) < 8 and (item := next(source, None)) is not None:
                if tick:
                    tick()
                pending.add(writers().submit(fn, item))
            if not pending:
                return
            done, pending = wait(pending, return_when=FIRST_COMPLETED)
            for future in done:
                future.result()
    finally:
        # Drain running writers before releasing pins or starting recovery.
        for future in pending:
            future.cancel()
        if pending:
            wait(pending)


def prepare(volumes, target, scratch, entries, held):
    _, _, root = translate(volumes, target)
    _, volume_root, temp = translate(volumes, scratch)
    if (
        temp.parent != root.parent
        or not re.fullmatch(r"\.brick-C[0-9a-f]{16}\.tree", temp.name)
        or not 1 <= len(entries) <= brick.LIMITS["changes"]
    ):
        raise PermissionError()
    with pinned(temp), hold_parents():
        info = temp.lstat()
        if not stat.S_ISDIR(info.st_mode) or os.listdir(temp) or root.exists():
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
        # Reuse only live, non-deletable directory handles. This nested
        # scope releases them all before publication renames the tree.
        guarded = {str(temp)}
        for folder in sorted(directories - {temp}, key=lambda p: len(p.parts)):
            with pinned(folder.parent, base=temp, parent_only=True):
                folder.mkdir()
                manifest[folder] = (folder.lstat().st_ino, None)
            if len(guarded) <= 64:
                with pinned(folder, base=temp, parent_only=True):
                    if str(folder) in _pins.active:
                        guarded.add(str(folder))

        observed = {}

        def stage(item):
            path, (content, digest) = item
            parent = path.parent
            with contextlib.nullcontext() if str(parent) in guarded else pinned(parent, base=temp):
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
                    manifest[path] = current.st_ino, digest
                finally:
                    if stream is not None:
                        stream.close()

        if len(files) == 1:
            stage(next(iter(files.items())))
        else:
            work_window(stage, files.items())
        return (target, scratch, info.st_ino, manifest, children), observed


def verify_tree(root, manifest, held, children):
    def verify(item):
        path, (identity, digest) = item
        if digest is None:
            with pinned(path, base=root, parent_only=True):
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

    if held or len(manifest) < 4:
        with hold_parents():
            for item in manifest.items():
                verify(item)
        close_held(held)
        return
    work_window(verify, manifest.items())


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
    fd = open_leaf(path, share=1)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > brick.LIMITS["file"]:
            raise brick.Fault("stale_revision")
        return info, read_digest(fd, info.st_size)
    finally:
        os.close(fd)


def read_digest(fd, left):
    sha = None
    while left:
        data = os.read(fd, min(131072, left))
        if not data:
            raise brick.Fault("stale_revision")
        if sha is None:
            sha = hashlib.sha256(data)
        else:
            sha.update(data)
        left -= len(data)
    return (sha or hashlib.sha256()).digest()


def fingerprint(path):
    info, sha = checked_content(path)
    return info.st_ino, info.st_mtime_ns, sha.hex()


def siblings(volumes, target, scratch):
    """Resolve a private sibling under the exact validated target parent."""
    _, _, path = translate(volumes, target)
    parent, sep, name = scratch.rpartition("/")
    if not sep or parent != target.rpartition("/")[0] or not re.fullmatch(
            r"\.brick-C[0-9a-f]{16}-[0-9]{1,4}\.tmp", name):
        raise PermissionError()
    temp = path.parent / name
    if path == temp:
        raise PermissionError()
    return path, temp


def reserve(reservations, held, path, temp, target, scratch, before, payload):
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


def stage_file(volumes, reservations, held, target, scratch, before, payload):
    if len(reservations) >= brick.LIMITS["changes"]:
        raise PermissionError()
    path, temp = siblings(volumes, target, scratch)
    with pinned(path.parent, parent_only=True):
        return reserve(reservations, held, path, temp, target, scratch, before, payload)


def stage_group(volumes, reservations, held, entries, tick):
    if reservations or held or not 2 <= len(entries) <= min(64, brick.LIMITS["changes"]):
        raise PermissionError()
    pairs = [siblings(volumes, target, scratch) for target, scratch, _, _ in entries]
    parent = pairs[0][0].parent
    if (any(str(path.parent) != str(parent) for path, _ in pairs)
            or len({p for pair in pairs for p in pair}) != 2 * len(pairs)):
        raise PermissionError()

    def write(i):
        reserve(reservations, held, *pairs[i], *entries[i])

    with pinned(parent, parent_only=True):
        work_window(write, range(len(entries)), tick)
    return [reservations[scratch][2][-1] for _, scratch, _, _ in entries]


def commit_file(volumes, reservations, held, target, scratch):
    approved, original, staged = reservations.pop(scratch)
    if approved != target:
        raise PermissionError()
    path, temp = siblings(volumes, target, scratch)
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
