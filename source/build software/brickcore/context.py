"""Explicit per-session state and target resolution, including test-only rooted filesystems."""

import hashlib
import json
import os
import re
import stat
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

from .language import Fault, Language

MIB = 1024 * 1024
LIMITS = {
    "frame": 16 * 1024,
    "event": 32 * 1024,
    "page": 64 * 1024,
    "page_rows": 200,
    "steps": 64,
    "rows": 100000,
    "file": 16 * MIB,
    "total": 64 * MIB,
    "output": 32 * MIB,
    "values": 8 * MIB,
    "selection": 4096,
    "changes": 1024,
    "seconds": 600,
    "input": 8 * MIB,
    "retention": 300,
    "arguments": 6,
    "argument_bytes": 256,
    "context": 100,
    "cursors": 16,
    "plans": 32,
    "plan_seconds": 120,
    "receipt_keys": 1024,
    "receipts": 128,
    "requests": 8192,
    "journal_bytes": 96 * MIB,
    "journal_changes": 128,
    "text_characters": 8192,
    "tokens_per_step": 256,
    "uploads": 4,
    "queue": 16,
}


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"), default=str).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def ident(prefix):
    return prefix + uuid.uuid4().hex[:16]


def inside(path, root):
    return (path if isinstance(path, Path) else Path(path)).is_relative_to(root)


def statkey(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns if os.name == "posix" else 0)


def stamp(path):
    try:
        return statkey(os.stat(path, follow_symlinks=False))
    except FileNotFoundError:
        return None


def revision(key):
    return "-".join(format(x, "x") for x in key) if key else None


def seconds(args, default=30):
    value = args.get("seconds", args.get("minutes", 0) * 60 or default)
    if value > LIMITS["seconds"]:
        raise Fault("limit_exceeded", "The maximum duration is 10 minutes.")
    return value


@dataclass
class Result:
    items: object = field(default_factory=list)
    code: str = "done"
    status: str = "ok"
    data: dict = field(default_factory=dict)
    predicate: bool = True
    schema: str = "record"
    versions: dict = field(default_factory=dict)


def result(items=(), code="done", *, status="ok", predicate=True, schema="record", **data):
    return Result(items, code, status, data, predicate, schema)


def failure(error):
    if isinstance(error, Fault):
        return result(code=error.code, status=error.status, message=str(error), **error.fields)
    if isinstance(error, PermissionError):
        return result(code="permission_denied", status="denied", message="Permission denied.")
    if isinstance(error, FileNotFoundError):
        code = "not_found"
    elif isinstance(error, FileExistsError):
        code = "already_exists"
    elif isinstance(error, NotADirectoryError):
        code = "not_a_tier"
    elif isinstance(error, IsADirectoryError):
        code = "not_a_file"
    elif isinstance(error, UnicodeError):
        code = "invalid_encoding"
    elif isinstance(error, OSError):
        code = "io_error"
    elif isinstance(error, (ValueError, ArithmeticError, RecursionError)):
        code = "invalid_data"
    else:
        code = "internal_error"
    if isinstance(error, OSError):
        message = error.strerror or code.replace("_", " ")
    else:
        message = str(error)[:256] or code.replace("_", " ")
    return result(code=code, status="failed", message=message)


class Context:
    """A host adapter supplies authenticated T1OS services. Tests must supply a root."""

    def __init__(self, *, root=None, host=None, gui=False, language=None):
        if host is None and root is None:
            raise ValueError("Brick needs a service adapter or an explicit test root")
        self.host, self.gui = host, gui
        self.session = ident("S")
        self.root = Path(root or "/").resolve(strict=True)
        self.cwd = Path.cwd() if host else self.root
        self.language = language or Language(host.DIRECTIVESPECS if host else ())
        self.previous = None
        self.saved = {}
        self.environment = {}
        self.values = {}
        self.value_schemas = {}
        self.incoming_schema = None
        self.path_fields = None
        self.plans = OrderedDict()
        self.receipts = OrderedDict()
        self.cursors = OrderedDict()
        self.uploads = {}
        self.runs = {}
        self.jobs = {}
        self.deleted = []
        self.last = None
        self.variables = {}
        self.errors = []
        self.failures = []
        self.outputs = []
        self.cancel = threading.Event()
        self.stop = threading.Event()
        self.input = None
        self.id = None
        self.principal = self.identity()
        self.state_parent = Path(host.HISTFILE).parent if host else self.root
        self.state = self.state_parent / (".brick2-" + self.principal[0])
        self.drives = {}
        self.refresh()
        self.begin()

    def identity(self):
        if not self.host:
            return ("test", 0)
        try:
            api = self.host.rubbishapi
            return (api.getusername(), stamp(api.SESSIONIDENTITYFILE))
        except (OSError, RuntimeError):
            return ("signed-out", None)

    def verify(self):
        if self.identity() != self.principal or self.principal[1] is None:
            raise Fault("session_required", status="denied")

    def refresh(self):
        if self.host:
            self.host.loaddrives()
            self.drives = {i: Path(v["root"]) for i, v in self.host.DRIVES.items()}
        else:
            self.drives = {1: self.root}
        self.drive_order = sorted(self.drives, key=lambda i: len(self.drives[i].parts), reverse=True)

    def begin(self):
        self.bytes = self.entries = 0
        self.versions = {}
        self.links = {}
        self.started = time.monotonic()
        self.deadline = self.started + LIMITS["seconds"]

    def tick(self, size=0, count=0):
        if self.cancel.is_set() or self.stop.is_set():
            raise Fault("cancelled", status="cancelled")
        if time.monotonic() > self.deadline:
            raise Fault("timed_out", status="timed_out")
        self.bytes += size
        self.entries += count
        if self.bytes > LIMITS["total"] or self.entries > LIMITS["rows"]:
            raise Fault("limit_exceeded")

    def pause(self, delay):
        self.cancel.wait(max(0, delay))
        self.tick()

    def drive(self, path):
        for number in self.drive_order:
            if inside(path, self.drives[number]):
                return number
        raise Fault("outside_drive", status="denied")

    def display(self, path=None):
        target = self.cwd if path is None else path if isinstance(path, Path) else Path(path)
        number = self.drive(target)
        relative = target.relative_to(self.drives[number]).as_posix()
        return str(number) + "/" + (relative if relative != "." else "")

    def resolve(self, name, *, write=False, links=True):
        if not isinstance(name, str) or not name or "\0" in name:
            raise Fault("invalid_path")
        number = self.drive(self.cwd)
        match = re.match(r"^([0-9]+)/", name)
        if match:
            number = int(match[1])
            name = "/" + name[match.end() :]
        root = self.drives.get(number)
        if root is None:
            raise Fault("drive_unavailable", drive=number)
        target = root if name.startswith("/") else self.cwd
        for part in name.split("/"):
            if part in ("", "."):
                continue
            if part == "..":
                if target == root:
                    raise Fault("outside_drive", status="denied")
                target = target.parent
                continue
            if os.name == "nt" and ("\\" in part or ":" in part or os.path.isreserved(part)):
                raise Fault("invalid_path")
            target /= part
        self.authorize(target, write)
        if links and self.host and "\\" not in str(target) and str(target) == str(target).strip():
            effective, error = self.host.resolvearraylink(str(target))
            if error:
                raise Fault("invalid_link", str(error))
            if Path(effective) != target:
                if write:
                    raise Fault("link_target_required", "Name the effective target explicitly.")
                self.record(target)
                self.links[self.display(target)] = self.display(effective)
                target = Path(effective)
                self.authorize(target)
        return target

    def private(self, target):
        """A journal is never a normal shell target, including another login's state."""
        parent = self.state_parent
        if not inside(target, parent):
            return False
        parts = target.relative_to(parent).parts
        return bool(parts and parts[0].casefold().startswith(".brick2-"))

    def _scope(self, target, write=False):
        """Check the path and drive before looking up any final entry."""
        if ".." in target.parts or not target.is_absolute() or self.private(target):
            raise Fault("protected_target", status="denied")
        drive = self.drive(target)
        if hasattr(self, "workspace") and not inside(target, self.workspace):
            raise Fault("outside_workspace", status="denied")
        if not self.host:
            if target.resolve(strict=False) != target or not inside(target, self.root):
                raise Fault("outside_drive", status="denied")
        elif (write or hasattr(self, "workspace")) and target.resolve(strict=False) != target:
            raise Fault("link_target_required", status="denied")
        return drive

    def metadata(self, path):
        """Use one non-following lookup for both link policy and revision data."""
        self._scope(path)
        info = path.stat(follow_symlinks=False)
        if stat.S_ISLNK(info.st_mode):
            raise Fault("link_target_required", status="denied")
        return info

    def authorize(self, target, write=False):
        if not isinstance(target, Path):
            target = Path(target)
        drive = self._scope(target, write)
        if self.host and target.is_symlink():
            raise Fault("link_target_required", status="denied")
        if write:
            self.verify()
            if target in self.drives.values() or inside(self.state, target):
                raise Fault("protected_target", status="denied")
            if self.host:
                if self.host.DRIVES[drive].get("read_only"):
                    raise Fault("read_only_drive", status="denied")
                if not self.host.bricklsmmutationallowed(str(target)):
                    raise Fault("permission_denied", status="denied")
                # Recheck the exact spelling as the original resolver normalises
                # whitespace and backslashes.
                if not self.host.arch.check(str(target)):
                    raise Fault("permission_denied", status="denied")
        return target

    def record(self, path, key=None):
        if not isinstance(path, Path):
            path = Path(path)
        key = stamp(path) if key is None else key
        if self.versions.setdefault(path, key) != key:
            raise Fault("stale_revision", path=self.display(path))
        return key

    def recheck(self, versions, code="stale_revision"):
        for path, key in versions.items():
            try:
                current = statkey(self.metadata(path))
            except FileNotFoundError:
                current = None
            if current != key:
                raise Fault(code, path=self.display(path))

    def open(self, path):
        try:
            info = self.metadata(path)
        except FileNotFoundError:
            raise Fault("not_found", path=self.display(path)) from None
        if not stat.S_ISREG(info.st_mode):
            raise Fault("not_a_file", path=self.display(path))
        key = self.record(path, statkey(info))
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0))
        if statkey(os.fstat(fd)) != key:
            os.close(fd)
            raise Fault("stale_revision", path=self.display(path))
        return os.fdopen(fd, "rb")

    def read(self, path, maximum=LIMITS["file"]):
        data = bytearray()
        with self.open(path) as f:
            while chunk := f.read(65536):
                if len(data) + len(chunk) > maximum:
                    raise Fault("file_too_large", path=self.display(path))
                self.tick(len(chunk))
                data.extend(chunk)
        self.record(path)
        return bytes(data)

    def keep(self, name, rows):
        if name not in self.values and len(self.values) >= 128:
            raise Fault("limit_exceeded")
        size = sum(len(encode(v)) for k, v in self.values.items() if k != name)
        if size + len(encode(rows)) > LIMITS["values"]:
            raise Fault("limit_exceeded")
        self.values[name] = tuple(rows)
        self.value_schemas[name] = self.incoming_schema
