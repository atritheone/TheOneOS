"""Windows file access, staged writes and recoverable archive transactions."""

import contextlib
import ctypes as c
import hashlib
import itertools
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
from .storage import BAD, k, same_volume

FILES = (
    "list files",
    "list tiers",
    "search files",
    "search tiers",
    "search",
    "hash",
    "read",
)
INSPECTIONS = (
    "show outline of",
    "show dependencies of",
    "find references to",
    "find definition",
)
PIPELINE = FILES + ("verify", "list contents of", "check json") + INSPECTIONS
REDUCERS = sorted(brick.CONSUMERS - {"join with value", "combine with value", "show value"})


@lru_cache(maxsize=1)
def language():
    # The installed catalogue lives beside this module, like release.json.
    try:
        raw = Path(__file__).with_name("directives.json").read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        from importlib.resources import files

        raw = files(__package__).joinpath("directives.json").read_bytes()
    return brick.Language(json.loads(raw), windows=True)


BLOCKED = {"system volume information", "$recycle.bin"}
HIDDEN = BLOCKED | {"pagefile.sys", "swapfile.sys", "hiberfil.sys", "dumpstack.log.tmp"}


@lru_cache(maxsize=512)
def reserved_component(bit):
    # Only the Windows spelling rules are invariant, never filesystem state.
    return bit in (".", "..") or os.path.isreserved(bit)


def scope(path, root):
    # All native reader volumes have drive roots. Comparing the anchor avoids
    # constructing and case-normalising every ancestor of every member.
    if root.parts == (path.anchor,):
        bits = path.parts[1:]
    else:
        bits = path.relative_to(root).parts
    if (
        bits
        and bits[0].casefold() in BLOCKED
        or any(map(reserved_component, bits))
    ):
        raise brick.Fault("protected_target", status="denied")


def translate(volumes, name):
    number, sep, rest = name.partition("/")
    if not sep or not number.isdigit() or int(number) not in volumes or "\\" in rest or ":" in rest:
        raise brick.Fault("windows_tier_required", "Choose a Windows working tier such as 2/work.")
    number = int(number)
    root, uid = volumes[number]
    if not same_volume(root, uid):
        raise brick.Fault("drive_unavailable")
    if rest.startswith("/") or ".." in rest.split("/"):
        raise brick.Fault("outside_drive", status="denied")
    path = root / rest
    scope(path, root)
    return number, root, path


def handle(path, access, *, share=3, parent=None):
    if parent is not None and access == 0x81 and share == 3:
        h = relative_read(parent, path.name, directory=True)
        if h is not None:
            return h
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
        yield cache[str(path)]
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
        yield h if start < count else None
    finally:
        for h in reversed(held):
            k.CloseHandle(h)


def check_handle(h):
    info = (c.c_uint32 * 2)()
    if not k.GetFileInformationByHandleEx(c.c_void_p(h), 9, info, 8):
        raise c.WinError(c.get_last_error())
    if info[0] & 1024:
        raise brick.Fault("link_target_required", status="denied")


def exact_name(h, path):
    """Reject alias spellings on the checked object. Leave exceptions to the full resolver."""
    if h is None:
        return False
    name = "\\\\?\\" + str(path)
    units = len(name) if name.isascii() else len(name.encode("utf-16-le", "surrogatepass")) // 2
    text = c.create_unicode_buffer(units + 1)
    length = k.GetFinalPathNameByHandleW(c.c_void_p(h), text, len(text), 0)
    return 0 < length < len(text) and text.value == name


def exact_parent(path):
    """Check a retained parent by its live name, never by cached metadata."""
    pins = getattr(_pins, "active", None)
    if pins and (h := pins.get(str(path))) is not None:
        check_handle(h)
        return exact_name(h, path)
    return False


class _Name(c.Structure):
    _fields_ = [("length", c.c_ushort), ("capacity", c.c_ushort), ("text", c.c_wchar_p)]


class _Attributes(c.Structure):
    _fields_ = [
        ("size", c.c_ulong), ("root", c.c_void_p), ("name", c.POINTER(_Name)),
        ("flags", c.c_ulong), ("security", c.c_void_p), ("quality", c.c_void_p),
    ]


_nt = c.WinDLL("ntdll")
_open_file = getattr(_nt, "NtOpenFile", None)
_create_file = getattr(_nt, "NtCreateFile", None)


def relative_read(root, name, *, directory=False):
    """Open under an existing directory handle, refusing every reparse."""
    length = len(name.encode("utf-16-le", "surrogatepass"))
    if not _open_file or not length or length > 65532:
        return None
    text = _Name(length, length + 2, name)
    status = (c.c_size_t * 2)()
    result = c.c_void_p()
    # OBJ_DONT_REPARSE | OBJ_CASE_INSENSITIVE. Request only listing or
    # synchronous file read access, without delete sharing.
    args = _Attributes(c.sizeof(_Attributes), root, c.pointer(text), 0x1040)
    access, options = (0x100081, 0x21) if directory else (0x80100000, 0x60)
    if not _open_file(c.byref(result), access, c.byref(args), status, 3, options):
        return result.value


def direct_read(path):
    """Keep a checked file open for the lifetime of a pure read."""
    if len(path.anchor) != 3:
        return None
    try:
        root = handle(path.anchor, 0x80)
    except OSError:
        return None
    try:
        h = relative_read(root, str(path)[3:])
        if h is None:
            return None
    finally:
        k.CloseHandle(root)
    try:
        check_handle(h)
        if not exact_name(h, path):
            return None
        fd = msvcrt.open_osfhandle(h, os.O_RDONLY | os.O_BINARY)
        h = None
        return fd
    finally:
        if h is not None:
            k.CloseHandle(h)


def open_leaf(path, *, share=3, parent=None):
    """Read from the exact non-reparse handle checked under a pinned parent."""
    h = relative_read(parent, path.name) if parent is not None and share == 3 else None
    if h is None:
        h = k.CreateFileW(str(path), 0x80000000, share, None, 3, 0x00200000, None)
    if h == BAD:
        raise c.WinError(c.get_last_error())
    try:
        check_handle(h)
        return msvcrt.open_osfhandle(h, os.O_BINARY | os.O_RDONLY)
    except BaseException:
        k.CloseHandle(h)
        raise


_DIRECTORY = object()


def directory_stamp(h):
    """Read a live NTFS directory revision from its non-deletable handle."""
    info = (c.c_uint32 * 13)()
    identity = (c.c_uint64 * 3)()
    native = c.c_void_p(h)
    if (not k.GetFileInformationByHandle(native, info)
            or not k.GetFileInformationByHandleEx(native, 18, identity, c.sizeof(identity))):
        return None
    if info[0] & 1024 or not info[0] & 16:
        raise brick.Fault("stale_revision")
    return (identity[0], identity[2] << 64 | identity[1], info[8] << 32 | info[9],
            ((info[6] << 32 | info[5]) - 116444736000000000) * 100, 0)


def directory_info(folder, device, *, retain=False, listing=None):
    """FILE_ID_EXTD_DIR_INFO on NTFS. The final check always uses live metadata."""
    kept = listing is not None
    h = listing if kept else handle(folder, 0x81)
    try:
        check_handle(h)
        # The caller has already pinned the ancestors. This enumeration
        # handle can protect the last component through the live recheck.
        cache = getattr(_pins, "active", None) if retain else None
        if cache is not None and len(cache) < 64 and str(folder) not in cache:
            cache[str(folder)] = h
            kept = True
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
                    info = _DIRECTORY if attrs & 16 and not attrs & 1024 else None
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
        if not kept:
            k.CloseHandle(h)


FILE_CODECS = {"cp1252": "cp1252", "windows1252": "cp1252", "ansi": "mbcs", "oem": "oem"}


class FileIndexes:
    """Bounded read indexes. No open handles, source text or unpacked content."""

    def __init__(self, volumes):
        self.roots = {root for root, _ in volumes.values()}
        self.lock = threading.Lock()
        self.entries = OrderedDict()
        self.searches = OrderedDict()
        self.archives = OrderedDict()

    def archive(self, key):
        with self.lock:
            rows = self.archives.get(key)
            if rows is not None:
                self.archives.move_to_end(key)
                return [row.copy() for row in rows]

    def save_archive(self, key, rows):
        if len(rows) <= 256 and sum(len(r["path"]) for r in rows) <= 32768:
            with self.lock:
                self.archives[key] = tuple(row.copy() for row in rows)
                self.archives.move_to_end(key)
                if len(self.archives) > 8:
                    self.archives.popitem(last=False)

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


def small_file(path, key, *, parent=None, keep=None):
    """The caller holds all parent pins until this worker has closed the file."""
    fd = open_leaf(path, parent=parent)
    try:
        if brick.statkey(os.fstat(fd)) != key:
            raise brick.Fault("stale_revision")
        data = read_small(fd, key)
        if keep is not None and len(keep) < 64 and path not in keep:
            keep[path] = fd
            fd = None
        return data
    finally:
        if fd is not None:
            os.close(fd)


def read_small(fd, key):
    raw = os.read(fd, key[2] + 1)
    if len(raw) != key[2] or brick.statkey(os.fstat(fd)) != key:
        raise brick.Fault("stale_revision")
    return raw


def bounded_file(volumes, name, *, keep=None):
    """Read a bounded, exact-name file. Leave other inputs to ordinary resolution."""
    _, _, path = translate(volumes, name)
    fd = direct_read(path)
    if fd is None:
        return None
    try:
        info = os.fstat(fd)
        editing = keep is None
        if (not stat.S_ISREG(info.st_mode) or info.st_size > (1024**2 if editing else 256 * 1024)
                or editing and info.st_nlink != 1):
            return None
        key = brick.statkey(info)
        raw = read_small(fd, key)
        if raw.startswith(b"T1OS link\n"):
            return None
        if editing:
            if not exact_name(msvcrt.get_osfhandle(fd), path) or brick.statkey(path.lstat()) != key:
                raise brick.Fault("stale_revision")
        else:
            keep[path] = fd
            fd = None
        return key, raw
    finally:
        if fd is not None:
            os.close(fd)


def check_comparison(path, fd, key, uid):
    if (not same_volume(Path(path.anchor), uid) or not exact_name(msvcrt.get_osfhandle(fd), path)
            or brick.statkey(os.fstat(fd)) != key or brick.statkey(path.lstat()) != key):
        raise brick.Fault("stale_revision")


def read_small_group(keys, tick, *, parallel=None, keep=None):
    """Consume a bounded group under live parent pins. A warm scan stays serial."""
    result = {}
    parents = getattr(_pins, "active", None) or {}
    if keep is not None and len(keep) + len(keys) > 64:
        keep = None

    def load(path):
        parent = parents.get(str(path.parent))
        result[path] = small_file(path, keys[path], parent=parent, keep=keep if parent else None)

    paths = iter(keys)
    if parallel is None:
        start = time.perf_counter_ns()
        load(next(paths))
        parallel = time.perf_counter_ns() - start >= 180_000
    if parallel:
        work_window(load, paths, tick, width=12)
    else:
        for path in paths:
            tick()
            load(path)
    return result


class Reader(brick.Context):
    file_codecs = FILE_CODECS
    debit = None
    full_metadata = False
    held_files = None

    def tick(self, size=0, count=0):
        # Charge the shared request while the step still owns the result.
        # Its normal failure path can then retain every other branch receipt.
        if self.debit and (size or count):
            self.debit(size, count)
        super().tick(size, count)

    def __init__(self, number, root):
        from .storage import APP, DATA

        self.root = self.cwd = self.state_parent = root
        self.app_parent, self.data_parent = APP.parent, DATA.parent
        self.drives = {number: root}
        self.drive_order = [number]
        self.host = self.anchor = None
        self.gui = False
        self.scanned = {}
        self.folders = {}
        self.listings = {}
        self.source_info = {}
        self.checked = set()
        self.source = None
        self.source_name = None
        self.source_fd = None
        self.saved_source = None
        self.offsets = brick.OrderedDict()
        self.cancel, self.stop = threading.Event(), threading.Event()
        self.begin()

    def display(self, path=None):
        path = self.cwd if path is None else path
        if isinstance(path, Path) and path.anchor == self.root.anchor:
            return str(self.drive_order[0]) + "/" + str(path)[len(path.anchor):].replace("\\", "/")
        return super().display(path)

    def _scope(self, path, write=False, *, parent=None):
        if write:
            raise PermissionError()
        if path not in self.checked:
            if parent is None:
                parent = path.parent
            if parent != self.root and (parent == self.anchor or parent in self.checked):
                if reserved_component(path.name):
                    raise brick.Fault("protected_target", status="denied")
            else:
                scope(path, self.root)
            self.checked.add(path)
        return self.drive_order[0]

    def resolve(self, name, *, write=False, links=True):
        # The pipeline has already translated, scoped and opened this exact
        # source. Other arguments still use Brick's ordinary resolver.
        if not write and self.source_name is not None and name == self.source_name:
            return self.source
        return super().resolve(name, write=write, links=links)

    def record(self, path, key=None):
        if key is None and self.source_fd is not None and path == self.source:
            # Read the live descriptor during reductions. recheck() still
            # opens the visible name and the pipeline checks its spelling.
            if self.metrics is not None:
                self.metrics["observations"] = self.metrics.get("observations", 0) + 1
            key = brick.statkey(os.fstat(self.source_fd))
        return super().record(path, key)

    def omit_entry(self, root, entry):
        from .storage import APP, DATA

        return (
            (root == self.data_parent and entry.name.lower() == DATA.name.lower())
            or (root == self.app_parent and entry.name.lower() == APP.name.lower())
            or (root == self.root and entry.name.casefold() in HIDDEN)
            or (
                entry.tag in (0xA000000C, 0xA0000003)
                if hasattr(entry, "tag")
                else entry.is_symlink() or entry.is_junction()
            )
        )

    def directory(self, path, parent):
        # FILE_ID_EXTD_DIR_INFO reports zero for directory size, including
        # non-resident indexes. Read the real revision while opening the
        # directory for traversal. A listing denial must not prevent stat.
        cache = getattr(_pins, "active", None)
        if (cache is None or len(cache) >= 64 or str(path) in cache
                or parent != self.anchor and str(parent) not in cache):
            return None
        try:
            h = handle(path, 0x81, parent=cache.get(str(parent)))
        except OSError:
            return None
        try:
            key = directory_stamp(h)
            if key is None:
                return None
            self.folders[path] = key
            self.listings[str(path)] = h
            cache[str(path)] = h
            h = None
            return SimpleNamespace(st_dev=key[0], st_ino=key[1], st_size=key[2],
                                   st_mode=stat.S_IFDIR, st_mtime_ns=key[3], st_mtime=key[3] / 1e9)
        finally:
            if h is not None:
                k.CloseHandle(h)

    def metadata(self, path):
        if self.metrics is not None:
            self.metrics["metadata"] = self.metrics.get("metadata", 0) + 1
        if self.source_fd is not None and path == self.source:
            return os.fstat(self.source_fd)
        parent = path.parent
        self._scope(path, parent=parent)
        cached = self.scanned.pop((parent, path.name), None) if self.scanned else None
        if cached is _DIRECTORY:
            info = self.directory(path, parent)
            if info is not None:
                return info
        elif cached is not None:
            if self.held_files is not None and path.suffix.casefold() == ".py":
                self.source_info[path] = cached
            return cached
        if self.anchor is not None and (path == self.anchor or parent == self.anchor):
            info = path.lstat()
        else:
            with self.pin(parent):
                info = path.lstat()
        if info.st_file_attributes & 1024:
            raise brick.Fault("link_target_required", status="denied")
        if stat.S_ISDIR(info.st_mode):
            self.folders[path] = brick.statkey(info)
        return info

    def record_folder(self, path):
        # walk() already checked the live directory, including its real size.
        # Bind enumeration to that version. recheck() tests it again at exit.
        return self.record(path, self.folders.pop(path, None))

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
        self._scope(path)
        parent = (getattr(_pins, "active", None) or {}).get(str(path.parent))
        if parent is not None and self.held_files is not None:
            raw = small_file(path, key, parent=parent, keep=self.held_files)
        else:
            with self.pin(path.parent):
                raw = small_file(path, key)
        self.tick(len(raw))
        return raw

    def source_bytes(self, paths):
        rows = ((p, "file", 0, self.source_info.pop(p, None)) for p in paths)
        for path, _, _, raw in self.read_members(rows):
            yield path, raw

    def release_files(self):
        while self.held_files:
            os.close(self.held_files.popitem()[1])

    def read_members(self, entries, *, hashes=False):
        """Read in traversal order. Only overlap slow, complete small-file scans."""
        stream = iter(entries)
        parallel = None
        while batch := list(itertools.islice(stream, 12 if parallel else 1)):
            small = [(p, info) for p, kind, _, info in batch if kind == "file"
                     and info is not None and info.st_size <= 65536
                     and brick.stat.S_ISREG(info.st_mode)]
            ready = {}
            if (len(small) > 1 and self.saved_source is None
                    and len(small) == sum(kind != "tier" for _, kind, _, _ in batch)):
                # Debit on the owner thread. The parent pins outlive all
                # workers and any retained descriptors for this inspection.
                with contextlib.ExitStack() as pins:
                    keys = {}
                    for path, info in small:
                        self._scope(path)
                        keys[path] = self.record(path, brick.statkey(info))
                        self.tick(info.st_size)
                    for parent in dict.fromkeys(path.parent for path in keys):
                        pins.enter_context(self.pin(parent))
                    if self.metrics is not None:
                        self.metrics["content_opens"] = self.metrics.get("content_opens", 0) + len(keys)

                    ready = read_small_group(keys, self.tick, parallel=True, keep=self.held_files)
            for path, kind, _, info in batch:
                data = None
                if kind == "file":
                    if path in ready:
                        data = ready[path]
                    elif hashes and (info is None or info.st_size > 65536):
                        yield path, kind, info, brick.filehash(self, path, info)
                        continue
                    else:
                        start = time.perf_counter_ns() if parallel is None else 0
                        data = self.read(path, observed=info)
                        if parallel is None:
                            parallel = time.perf_counter_ns() - start >= 180_000
                    if hashes:
                        data = hashlib.sha256(data).hexdigest()
                yield path, kind, info, data

    def open(self, path, *, observed=None):
        if self.saved_source is not None and path == self.source:
            stream, key = self.saved_source
            self.saved_source = None
            self.record(path, key)
            return stream
        return super().open(path, observed=self.metadata(path) if observed is None else observed)

    @contextlib.contextmanager
    def pin(self, folder):
        if self.anchor is not None and (folder == self.anchor or brick.inside(self.anchor, folder)):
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
        if not self.full_metadata and folder in self.versions:
            with self.pin(folder.parent):
                started = False
                try:
                    listing = self.listings.get(str(folder))
                    if listing != (getattr(_pins, "active", None) or {}).get(str(folder)):
                        listing = None
                    for name, tag, info in directory_info(folder, self.versions[folder][0],
                                                          retain=True, listing=listing):
                        started = True
                        if info is not None:
                            self.scanned[folder, name] = info
                        yield SimpleNamespace(name=name, tag=tag)
                    return
                except OSError as exc:
                    if started or getattr(exc, "winerror", None) not in (1, 50, 87):
                        raise
        with self.pin(folder):
            with os.scandir(folder) as entries:
                yield from entries

    def recheck(self, versions, code="stale_revision"):
        # Directory enumeration can contain delayed NTFS attributes. Validate
        # every consumed file from storage under a pinned parent before return.
        self.scanned.clear()
        self.folders.clear()
        if self.metrics is not None:
            self.metrics["rechecks"] = self.metrics.get("rechecks", 0) + len(versions)
        groups = {}
        cache = getattr(_pins, "active", None)
        for path, key in versions.items():
            if self.held_files and path in self.held_files:
                # The directory and leaf have excluded renames from the
                # original read through this final live revision check.
                if brick.statkey(os.fstat(self.held_files[path])) != key:
                    raise brick.Fault(code, path=self.display(path))
                continue
            if cache and (h := self.listings.get(str(path))) and cache.get(str(path)) == h:
                current = directory_stamp(h)
                if current is not None:
                    if current != key:
                        raise brick.Fault(code, path=self.display(path))
                    continue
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


def tree_entries(ctx, number, root, source):
    """Walk a pinned native source. Tree publication needs exact modes and link counts."""
    reader = Reader(number, root)
    reader.anchor = reader.cwd = source
    reader.full_metadata = True
    reader.debit = ctx.tick
    reader.cancel, reader.stop, reader.deadline = ctx.cancel, ctx.stop, ctx.deadline
    reader.metrics = ctx.metrics
    with pinned(source), hold_parents(reuse=True):
        entries = list(brick.walk(reader, source, {"hidden": True, "strict": True}, recursive=True))
        for path, key in reader.versions.items():
            ctx.record(path, key)
    return entries


def edit_source(volumes, path):
    """An immutable before-image. Publication must still recheck the live revision."""

    observed = bounded_file(volumes, path)
    if observed is not None:
        key, data = observed
        return dict(data=data, key=key)


def copy_files(volumes, path, pattern, wildcard, target=None):
    number, root, folder = translate(volumes, path)
    if not pattern or "/" in pattern or "\\" in pattern or pattern in (".", ".."):
        return None
    if not wildcard:
        if os.path.isreserved(pattern):
            return None
        source = folder / pattern
        if source.parent != folder:
            raise PermissionError()
        # The ordinary provider checks a directory anchor for wildcards.
        # A single, small literal can bind its bytes and mode to one file.
        fd = direct_read(source)
        if fd is None:
            # The native reader must prove the exact spelling and exclude
            # reparse points. Let the full resolver handle other names.
            return None
        try:
            info = os.fstat(fd)
            if stat.S_ISREG(info.st_mode) and info.st_size <= 65536:
                key = brick.statkey(info)
                data = read_small(fd, key)
                if (not exact_name(msvcrt.get_osfhandle(fd), source)
                        or brick.statkey(source.lstat()) != key):
                    raise brick.Fault("stale_revision")
                name = path.rstrip("/") + "/" + pattern
                return dict(bytes=len(data), entries=0, observations={name: key},
                            items=[(pattern, data, stat.S_IMODE(info.st_mode) & 0o777)])
        finally:
            os.close(fd)
    reader = Reader(number, root)
    reader.anchor = reader.cwd = folder
    with pinned(folder), hold_parents(reuse=True):
        if not folder.is_dir():
            return None
        if not wildcard:
            info = source.lstat()
            if info.st_file_attributes & 1024 or not brick.stat.S_ISREG(info.st_mode):
                return None
            # A literal source needs no wildcard enumeration. Bind the read
            # and its mode to this observation and recheck the live name.
            entries = [(source, "file", 0, info)]
        else:
            # Keep the selected metadata for the checked reads. On NTFS a
            # listing already gives file identities, sizes and timestamps.
            entries = []
            for child in brick.matching_children(reader, folder, pattern):
                info = reader.metadata(child)
                if stat.S_ISDIR(info.st_mode):
                    continue
                if not stat.S_ISREG(info.st_mode):
                    raise brick.Fault("not_a_file")
                entries.append((child, "file", 0, info))
                if len(entries) > brick.LIMITS["selection"]:
                    raise brick.Fault("selection_too_large")
            if not entries:
                raise brick.Fault("no_matches")
            if target:
                drive, _, destination = translate(volumes, target)
                if drive != number or destination == folder:
                    raise PermissionError()
                # An existing sibling can reject a whole copy without
                # reading any bodies. Never infer permission to overwrite
                # from this scan. Change.put and rename_new still check.
                with pinned(destination):
                    taken = brick.folded_names(destination)
                if taken:
                    for child, _, _, info in entries:
                        if child.name.casefold() in taken:
                            reader.record(child, brick.statkey(info))
                            reader.recheck(reader.versions)
                            return {"conflict": child.name}
        items = []
        for source, _, info, data in reader.read_members(entries):
            if source.parent != folder:
                raise PermissionError()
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
        # Keep a single checked file open through the final revision check.
        # Multi-source requests and directory scans retain ancestor handles.
        single = (source is None and pool is None and (
            name in ("read", "verify", "list contents of", "check json")
            or name == "hash" and not plan[0].args.get("recursive")
            or name == "search" and "path" in plan[0].args
        ))
        if (source is None and name in INSPECTIONS and target.suffix.casefold() == ".py"
                and (pool is None or not pool.batch)):
            single = True
        fd = direct_read(target) if single else None
        if fd is not None:
            stream = stack.enter_context(os.fdopen(fd, "rb"))
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                return None
            ctx.source_name, ctx.source_fd = path, fd
            if ctx.metrics is not None:
                ctx.metrics["content_opens"] = 1
        else:
            try:
                current = stack.enter_context(pinned(target))
                if target != root and not exact_name(current, target):
                    return None
                stack.enter_context(hold_parents())
                if name in INSPECTIONS:
                    ctx.held_files = {}
                    stack.callback(ctx.release_files)
            except (FileNotFoundError, NotADirectoryError):
                return None
            info = ctx.metadata(target)
        if stat.S_ISREG(info.st_mode) and 10 < info.st_size <= 16384:
            if fd is None:
                stream = stack.enter_context(ctx.open(target, observed=info))
            if stream.read(10) == b"T1OS link\n":
                return None
            stream.seek(0)
        if fd is not None or stat.S_ISREG(info.st_mode) and 10 < info.st_size <= 16384:
            ctx.saved_source = contextlib.nullcontext(stream), brick.statkey(info)
        brick.validate(ctx, plan)
        reply = brick.chain(ctx, plan)
        if fd is not None and not exact_name(msvcrt.get_osfhandle(fd), target):
            raise brick.Fault("stale_revision", path=path)
        # The owner needs the same stamps for later pages and reuse as it
        # does for the final cross-branch revision check in an 'also' batch.
        reply["observations"] = ctx.versions
        if not same_volume(root, volumes[number][1]):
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
    groups = {}
    for name in records:
        groups.setdefault(name.rpartition("/")[0], []).append(name)
    for names in groups.values():
        first = names[0]
        number, _, path = translate(volumes, first)
        parent = path.parent
        with pinned(parent, parent_only=True):
            for name in names:
                child = path if name == first else parent / name.rpartition("/")[2]
                if (
                    child.parent != parent
                    or reserved_component(child.name)
                    or name != str(number) + "/" + "/".join(child.parts[1:])
                ):
                    raise brick.Fault("stale_revision")
                expected = records[name]
                try:
                    current = child.lstat()
                except FileNotFoundError:
                    if expected is None:
                        continue
                    raise
                if expected is None or current.st_file_attributes & 1024 or brick.statkey(current) != tuple(expected):
                    raise brick.Fault("stale_revision", path=name)
    return True


def relative_create(parent, name, access, allocation=None, *, directory=False):
    """Exclusively create one child below a live, non-deletable directory."""
    if not parent or not _create_file or reserved_component(name):
        return None
    size = len(name.encode("utf-16-le", "surrogatepass"))
    if not size or size > 65532:
        return None
    text = _Name(size, size + 2, name)
    args = _Attributes(c.sizeof(_Attributes), parent, c.pointer(text), 0x1040)
    status = (c.c_size_t * 2)()
    result = c.c_void_p()
    # FILE_CREATE without reparses. Directories allow shared reads and
    # writes. Files are write-through, share reads and start at zero EOF.
    share, options = (3, 0x200021) if directory else (1, 0x200062)
    # NtCreateFile needs explicit SYNCHRONIZE and FILE_READ_ATTRIBUTES
    # for the synchronous, handle-checked journal writer.
    code = _create_file(c.byref(result), access | 0x100080, c.byref(args), status,
                        c.byref(allocation) if allocation else None,
                        0x80, share, 2, options, None, 0)
    if code >= 0:
        return result.value


def allocation_allowed(path):
    # Small resident NTFS writes can serialize on the metadata log. Check
    # cluster size and free space once per group of private siblings.
    sectors, size, free, total = (c.c_uint32() for _ in range(4))
    if k.GetDiskFreeSpaceW(path.anchor, c.byref(sectors), c.byref(size),
                           c.byref(free), c.byref(total)):
        cluster = sectors.value * size.value
        return cluster <= 4096 and cluster * free.value >= 256 << 20
    return False


def durable_stream(path, *, rename=False, journal=False, length=0, parent=None, allocate=None):
    # CREATE_NEW inside a pinned directory. NTFS write-through
    # flushes each write before it returns. Share reads only, never deletion.
    access = (0x40000000 if journal else 0xC0000000) | (0x10000 if rename else 0)
    allocation = None
    if 0 < length <= 65536 and (allocation_allowed(path) if allocate is None else allocate):
        allocation = c.c_int64(length)
    h = relative_create(parent, path.name, access, allocation)
    fallback = h is None
    if fallback:
        h = k.CreateFileW(str(path), access, 1, None, 1, 0x80200080, None)
        if h == BAD:
            raise c.WinError(c.get_last_error())
    try:
        check_handle(h)
        if fallback and allocation and length < 768:
            k.SetFileInformationByHandle(c.c_void_p(h), 5, c.byref(allocation), c.sizeof(allocation))
        fd = msvcrt.open_osfhandle(h, (os.O_WRONLY if journal else os.O_RDWR) | os.O_BINARY)
    except BaseException:
        if rename:
            discard_handle(h)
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


def discard_handle(handle):
    # FileDispositionInfo targets only the object we created. If deletion
    # is denied, leave evidence rather than reopening the name after close.
    delete = c.c_ubyte(1)
    return bool(k.SetFileInformationByHandle(c.c_void_p(handle), 4, c.byref(delete), c.sizeof(delete)))


def discard_private(stream):
    discard_handle(msvcrt.get_osfhandle(stream.fileno()))


def write_staged(stream, payload):
    """Remove an incomplete private file while its creating handle is exclusive."""
    try:
        write_all(stream, payload)
    except BaseException:
        discard_private(stream)
        raise


def stage(path, payload, parent=None, *, replacement=False):
    """The caller has translated the destination and pinned its parent."""
    import re

    if not re.fullmatch(r"\.brick-C[0-9a-f]{16}-[0-9]{1,4}\.tmp", path.name):
        raise PermissionError()
    if not isinstance(payload, bytes):
        raise PermissionError()
    if len(payload) > brick.LIMITS["file"]:
        raise brick.Fault("file_too_large")
    stream = durable_stream(path, rename=True, length=len(payload), parent=parent)
    try:
        # Check the staged name under the exclusive guard while writing.
        # This checks identity only. The digest is read after the write
        # and independently verified again after the writer closes.
        if (replacement and len(payload) <= 65536
                and str(path.parent) in (getattr(_pins, "active", None) or ())):
            with contextlib.suppress(RuntimeError, OSError):
                stream.name_check = writers().submit(staged_name, path)
        write_staged(stream, payload)
        key = os.fstat(stream.fileno())
        if key.st_size != len(payload) or key.st_nlink != 1:
            raise brick.Fault("stale_revision")
        stream.seek(0)
        return stream, key
    except BaseException:
        finish_check(stream)
        stream.close()
        raise


# Staging and journal operations


@lru_cache(maxsize=1)
def writers():
    return ThreadPoolExecutor(max_workers=12, thread_name_prefix="Lintel stage")


def work_window(fn, items, tick=None, *, width=8):
    """Bound concurrent I/O. Small write-through files can share more flushes."""
    source = iter(items)
    pending = set()
    try:
        while True:
            while len(pending) < width:
                item = next(source, None)
                if item is None:
                    # Nothing left to schedule. Drain the final window once
                    # instead of rebuilding waiters for every completion.
                    for future in pending:
                        future.result()
                    pending.clear()
                    return
                if tick:
                    tick()
                pending.add(writers().submit(fn, item))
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
    _, _, temp = translate(volumes, scratch)
    if (
        temp.parent != root.parent
        or not re.fullmatch(r"\.brick-C[0-9a-f]{16}\.tree", temp.name)
        or not 1 <= len(entries) <= brick.LIMITS["changes"]
    ):
        raise PermissionError()
    with pinned(temp) as root_handle, hold_parents():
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
            # Every accepted parent is already scoped. Still reject absolute
            # or escaping paths and invalid or reserved member components.
            if (
                not brick.inside(child, temp)
                or reserved_component(child.name)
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
        guarded = {str(temp): root_handle}
        # Siblings are independent. Drain each level and check every parent
        # before its children can run. The owner keeps all the handles, even
        # when a worker fails, and releases them before the root rename.
        pins = _pins.active
        levels = {}
        for folder in children:
            if folder != temp:
                levels.setdefault(len(folder.parts), []).append(folder)

        def create_folder(folder):
            parent = guarded.get(str(folder.parent))
            if parent and len(pins) < 64:
                h = relative_create(parent, folder.name, 0x80, directory=True)
                if h is not None:
                    pins[str(folder)] = h
                    check_handle(h)
                    key = directory_stamp(h)
                    manifest[folder] = (key[1] if key else folder.lstat().st_ino, None)

        for depth in sorted(levels):
            level = levels[depth]
            if len(level) >= 3 and len(pins) + len(level) <= 64:
                work_window(create_folder, level, width=6)
            else:
                for folder in level:
                    create_folder(folder)
            for folder in level:
                if folder in manifest:
                    guarded[str(folder)] = pins[str(folder)]
                    continue
                with pinned(folder.parent, base=temp, parent_only=True):
                    folder.mkdir()
                    manifest[folder] = (folder.lstat().st_ino, None)
                if len(pins) < 64:
                    with pinned(folder, base=temp, parent_only=True):
                        if str(folder) in pins:
                            guarded[str(folder)] = pins[str(folder)]

        observed = {}
        allocate = allocation_allowed(temp) if files else False

        def stage(item):
            path, (content, digest) = item
            parent = path.parent
            with contextlib.nullcontext() if str(parent) in guarded else pinned(parent, base=temp):
                stream = durable_stream(path, rename=True, length=len(content),
                                        parent=guarded.get(str(parent)), allocate=allocate)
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
            work_window(stage, files.items(), width=12 if total <= 65536 * len(files) else 4)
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
        if len(held) >= 3:
            # All identities and names have been checked. Close independent
            # write-through handles together and drain before the root rename.
            work_window(lambda stream: stream.close(), held.values(), width=8)
            held.clear()
        else:
            close_held(held)
        return
    work_window(verify, manifest.items(), width=4)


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
        guard = held.popitem()[1]
        finish_check(guard)
        guard.close()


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
            with hold_parents():
                for folder, expected in children.items():
                    installed = root if folder == temp else root / folder.relative_to(temp)
                    with pinned(installed, base=root, parent_only=True):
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


def reserve(reservations, held, path, temp, target, scratch, before, payload, *, parent):
    original = fingerprint(path) if before is not None else None
    if original and original[-1] != before or not original and path.exists():
        raise brick.Fault("stale_revision")
    stream, info = stage(temp, payload, parent, replacement=before is not None)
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
            finish_check(stream)
            stream.close()


def stage_file(volumes, reservations, held, target, scratch, before, payload):
    if len(reservations) >= brick.LIMITS["changes"]:
        raise PermissionError()
    path, temp = siblings(volumes, target, scratch)
    with pinned(path.parent, parent_only=True) as parent:
        return reserve(reservations, held, path, temp, target, scratch, before, payload, parent=parent)


def staged_name(temp):
    try:
        fd = open_leaf(temp, share=7)
    except OSError:
        # Some filters require the writer to close first.
        return None
    try:
        return os.fstat(fd).st_ino
    finally:
        os.close(fd)


def finish_check(guard):
    check = getattr(guard, "name_check", None)
    if check is not None:
        if not check.done():
            wait([check])
        del guard.name_check
    return check


def group_siblings(volumes, entries):
    if not 2 <= len(entries) <= min(64, brick.LIMITS["changes"]):
        raise PermissionError()
    pairs = [siblings(volumes, row[0], row[1]) for row in entries]
    parent = pairs[0][0].parent
    if (any(str(path.parent) != str(parent) for path, _ in pairs)
            or len({p for pair in pairs for p in pair}) != 2 * len(pairs)):
        raise PermissionError()
    return parent, pairs


def stage_group(volumes, reservations, held, entries, tick):
    if reservations or held:
        raise PermissionError()
    parent, pairs = group_siblings(volumes, entries)

    def write(i):
        reserve(reservations, held, *pairs[i], *entries[i], parent=handle)

    with pinned(parent, parent_only=True) as handle:
        small = all(len(row[3]) <= 65536 for row in entries)
        work_window(write, range(len(entries)), tick, width=12 if small else 4)
    return [reservations[scratch][2][-1] for _, scratch, _, _ in entries]


def commit_group(volumes, reservations, held, entries, tick):
    parent, pairs = group_siblings(volumes, entries)
    for (target, scratch), (_, temp) in zip(entries, pairs):
        if reservations[scratch][:2] != (target, None) or temp not in held:
            raise PermissionError()

    def install(i):
        install_file(reservations, held, *pairs[i], *entries[i])

    with pinned(parent, parent_only=True):
        work_window(install, range(len(entries)), tick, width=6)
    return True


def commit_file(volumes, reservations, held, target, scratch):
    path, temp = siblings(volumes, target, scratch)
    with pinned(path.parent, parent_only=True):
        return install_file(reservations, held, path, temp, target, scratch)


def install_file(reservations, held, path, temp, target, scratch):
    approved, original, staged = reservations.pop(scratch)
    if approved != target:
        raise PermissionError()
    guard = held.pop(temp, None)
    try:
        if guard is None:
            if fingerprint(temp) != staged:
                raise brick.Fault("stale_revision")
        else:
            info = os.fstat(guard.fileno())
            check = finish_check(guard)
            if check and check.result() not in (None, info.st_ino):
                raise brick.Fault("stale_revision")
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
            finish_check(guard)
            guard.close()
    new = fingerprint(path)
    if new[0] != staged[0] or new[-1] != staged[-1]:
        raise brick.Fault("stale_revision")
    return True


_retention_reads = threading.BoundedSemaphore(1)
_undo_reads = threading.BoundedSemaphore(1)


def warm_record(path, inode, slot):
    """Read ahead one small journal record. Never retain or trust its contents."""
    try:
        with pinned(path.parent, parent_only=True):
            fd = open_leaf(path, share=7)
            try:
                info = os.fstat(fd)
                if ((inode is None or info.st_ino == inode) and stat.S_ISREG(info.st_mode)
                        and info.st_nlink == 1 and info.st_size <= 65536):
                    os.read(fd, info.st_size)
            finally:
                os.close(fd)
    except (OSError, brick.Fault):
        pass
    finally:
        slot.release()


class WindowsSegment(brick.Segment):
    """One NTFS append stream per change, readable by Brick's BRICK3 reader."""

    @staticmethod
    def marker(path):
        # Hold the exact marker without delete sharing until the terminal
        # record is durable. A crash must leave the marker available.
        h = k.CreateFileW(str(path), 0x40010000, 3, None, 1, 0x00200080, None)
        if h == BAD:
            if c.get_last_error() == 5:
                # A journal may allow creation without DELETE access.
                return path.open("xb")
            raise c.WinError(c.get_last_error())
        try:
            fd = msvcrt.open_osfhandle(h, os.O_WRONLY | os.O_BINARY)
        except BaseException:
            discard_handle(h)
            k.CloseHandle(h)
            raise
        return os.fdopen(fd, "wb", buffering=0)

    @staticmethod
    def read_ahead(path, inode=None):
        # A retention hint must not displace the current change's undo
        # hint. Never enqueue more than one of either type.
        slot = _retention_reads if inode is None else _undo_reads
        if slot.acquire(False):
            try:
                writers().submit(warm_record, path, inode, slot)
            except (OSError, RuntimeError, MemoryError):
                slot.release()

    @staticmethod
    @contextlib.contextmanager
    def opening(path, raw):
        tmp = path.with_suffix(".intent")

        def prepare():
            output = durable_stream(tmp, rename=True, journal=True, length=len(raw), parent=parent)
            try:
                write_all(output, raw)
                return output
            except BaseException:
                discard_private(output)
                output.close()
                raise

        with pinned(path.parent, parent_only=True) as parent:
            job = writers().submit(prepare)
            try:
                yield job
            finally:
                # A failed marker creation must never strand a pending
                # writer or publish this change. Only remove our own intent.
                if not job.done():
                    wait([job])
                if not job.exception():
                    stream = job.result()
                    if not stream.closed:
                        if not getattr(stream, "installing", False):
                            discard_private(stream)
                        stream.close()

    def __init__(self, path, doc, raw, checksum, prepared):
        self.path = path
        self.cid = doc["id"]
        self.position = len(raw)
        self.last = checksum
        self.number = 1
        self.uncertain = False
        self.output = prepared.result()
        info = os.fstat(self.output.fileno())
        self.inode = info.st_ino
        self.check(info)
        self.output.installing = True
        try:
            rename_new(msvcrt.get_osfhandle(self.output.fileno()), path)
        except OSError:
            self.output.installing = False
            raise

    def check(self, info):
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

    def retire(self, marker, doc):
        # Undo still authorises, opens and checks the entire on-disk record.
        # Skip new files, trees and large before-images. Never queue a backlog.
        if (self.position <= 65536 and len(doc["entries"]) == 1
                and doc["entries"][0]["original"] is not None
                and doc["directive"] != "undo change"):
            self.read_ahead(self.path, self.inode)
        return discard_handle(msvcrt.get_osfhandle(marker.fileno()))

    def write_frame(self, phase, raw):
        self.check(os.fstat(self.output.fileno()))
        self.uncertain = phase == "committed"
        write_all(self.output, raw)
