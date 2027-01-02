"""Discover and mount Windows volumes, coordinate access and import offline data."""

import ctypes as c
import hashlib
import json
import msvcrt
import os
import re
import shutil
import tempfile
from contextlib import contextmanager
from ctypes import wintypes as w
from pathlib import Path

from windows_brick import Fault, load_segment, persist

k = c.WinDLL("kernel32", use_last_error=True)
k.CreateFileW.restype = w.HANDLE
k.CreateFileW.argtypes = [
    w.LPCWSTR,
    w.DWORD,
    w.DWORD,
    c.c_void_p,
    w.DWORD,
    w.DWORD,
    w.HANDLE,
]
k.CloseHandle.argtypes = [w.HANDLE]
BAD = w.HANDLE(-1).value
k.SetErrorMode(1 | 0x8000)
buf = c.create_unicode_buffer(32768)
if not 0 < k.GetSystemDirectoryW(buf, len(buf)) < len(buf):
    raise c.WinError(c.get_last_error())
SYSTEM = Path(buf.value)


def guid(root):
    vol = c.create_unicode_buffer(128)
    if k.GetVolumeNameForVolumeMountPointW(str(root), vol, len(vol)):
        match = re.search(r"\{([a-f0-9A-F-]{36})\}", vol.value)
        if match:
            return match[1]


def same_volume(root, uid):
    """Check both live device names. Never cache a drive letter across I/O."""
    if not uid:
        return False
    if len(root.parts) == 1 and len(root.drive) == 2 and root.root:
        # QueryDosDevice returns the current mapping first. Resolve the letter
        # in this process's namespace and the mounted volume in the global
        # namespace. Leave aliases and non-disk devices to the mount manager.
        buf = c.create_unicode_buffer(256)
        if k.QueryDosDeviceW(root.drive, buf, len(buf)):
            device = buf.value
            if re.fullmatch(r"\\Device\\HarddiskVolume[0-9]+", device):
                if k.QueryDosDeviceW("Global\\Volume{" + uid + "}", buf, len(buf)):
                    return device == buf.value
    return guid(root) == uid


def usb(root, label):
    if not label.upper().startswith("T1OS"):
        return False
    try:
        for sub in (
            "the one",
            "the one/settings",
            "master",
            "software",
            "the one/settings/hardware-root.marker",
        ):
            p = root / sub
            if p.lstat().st_file_attributes & 1024 or p.is_dir() == sub.endswith(".marker"):
                return False
        with p.open("rb") as f:
            return f.read(65).rstrip(b"\r\n") == b"T1OS hardware root filesystem"
    except OSError:
        return False


def writable(path):
    handle = k.CreateFileW(str(path), 6, 7, None, 3, 0x02200000, None)
    if handle == BAD:
        return False
    k.CloseHandle(handle)
    return True


def discover(args):
    mode = args.pop(0) if args and args[0] in ("--local", "--usb") else "auto"
    target = None
    if mode == "--usb" and args and re.fullmatch("[a-zA-Z]:", args[0]):
        target = args.pop(0)[0].upper()
    system = SYSTEM.drive[0].upper()
    seen, volumes = set(), []
    mask = k.GetLogicalDrives()
    for letter in [system] + [chr(65 + i) for i in range(26) if mask & (1 << i) and chr(65 + i) != system]:
        root = Path(letter + ":\\")
        kind = k.GetDriveTypeW(str(root))
        if kind not in (2, 3, 5):
            continue
        label, fs, flags = (
            c.create_unicode_buffer(261),
            c.create_unicode_buffer(64),
            w.DWORD(),
        )
        uid = guid(root)
        if (
            not uid
            or uid in seen
            or not k.GetVolumeInformationW(
                str(root), label, len(label), None, None, c.byref(flags), fs, len(fs)
            )
        ):
            continue
        seen.add(uid)
        role = "W" if letter == system else "D"
        readonly = bool(flags.value & 0x80000)
        overlay = False
        if role == "D" and usb(root, label.value):
            if mode == "--local" or (target and target != letter):
                continue
            role = "T"
            overlay = readonly or not writable(root / "master")
        entry = letter + role + ("R" if kind == 2 else "F") + ("O" if overlay else "R" if readonly else "W")
        volumes.append((entry + uid, label.value, fs.value))
    if not volumes or volumes[0][0][1] != "W":
        raise ValueError("The Windows system volume is unavailable.")
    count = sum(v[0][1] == "T" for v in volumes)
    if count > 1:
        raise ValueError("Multiple drives contain The One OS. Choose --usb D: or --local.")
    if mode == "--usb" and not count:
        raise ValueError("No matching USB drive containing The One OS. Reconnect it or choose --local.")
    return volumes


# File locks


class Overlapped(c.Structure):
    _fields_ = [
        ("internal", c.c_size_t),
        ("high", c.c_size_t),
        ("offset", c.c_uint64),
        ("event", c.c_void_p),
    ]


@contextmanager
def writer_scope(ctx):
    """Queue on byte zero of the same writer lock used by older installs."""
    # One outstanding operation per private handle. Waiting on the handle
    # itself is sufficient and lets the kernel select the next waiter.
    h = k.CreateFileW(str(ctx.writer_lock), 0xC0000000, 3, None, 4, 0x40000080, None)
    if h == BAD:
        raise c.WinError(c.get_last_error())
    handle = c.c_void_p(h)
    op = Overlapped()
    size = c.c_uint()
    try:
        try:
            if not k.LockFileEx(handle, 2, 0, 1, 0, c.byref(op)):
                if c.get_last_error() != 997:  # ERROR_IO_PENDING
                    raise c.WinError(c.get_last_error())
                while not k.GetOverlappedResultEx(handle, c.byref(op), c.byref(size), 20, False):
                    if c.get_last_error() != 258:  # WAIT_TIMEOUT
                        raise c.WinError(c.get_last_error())
                    ctx.tick()
        except BaseException:
            # The kernel may still own op even after a cancel request.
            k.CancelIoEx(handle, c.byref(op))
            k.GetOverlappedResult(handle, c.byref(op), c.byref(size), True)
            raise
        ctx.tick()
        yield
    finally:
        k.CloseHandle(h)


def exclusive(file):
    file.seek(0)
    msvcrt.locking(file.fileno(), msvcrt.LK_LOCK, 1)
    file.seek(0, os.SEEK_END)


# Volume mapping and local overlays


APP = Path(__file__).resolve().parents[1]
DATA = Path(os.environ["LOCALAPPDATA"]) / "Lintel" / "native"
PROTECTED = {".ephemeral", ".remainder", ".rubbish", "boot", "the one"}
INTERNAL = {"dev", "etc", ".ephemeral"}
SYSTEM_FOLDERS = {"system volume information", "$recycle.bin"}
MOUNTED = {"boot", "the one"}


def checked_stat(path):
    info = path.lstat()
    if info.st_file_attributes & 1024:
        raise Fault("link_target_required", status="denied")
    return info


def inventory(source):
    found = {}
    for base, dirs, files in os.walk(source, onerror=lambda error: (_ for _ in ()).throw(error)):
        parent = Path(base)
        if parent == source:
            dirs[:] = [d for d in dirs if d.casefold() not in PROTECTED | INTERNAL | SYSTEM_FOLDERS]
        for name in dirs + files:
            path = parent / name
            info = checked_stat(path)
            found[path.relative_to(source).as_posix()] = (
                None if name in dirs else [info.st_size, info.st_mtime_ns]
            )
    return found


def overlay(source, folder):
    # Mirror only user content. System tiers are read directly from the media.
    # Remember the base inventory separately so removed names stay removed.
    tree = folder / "tree"
    tree.mkdir(exist_ok=True, mode=0o700)
    with (folder / "overlay.lock").open("a+b") as lock:
        exclusive(lock)
        record = folder / "base.json"
        base = json.loads(record.read_bytes()) if record.exists() else {}
        original = base.get("entries", base)
        fingerprints = base.get("hashes", {})
        removed = folder / "removed.json"
        omitted = set(json.loads(removed.read_bytes())) if removed.exists() else set()
        current = inventory(source)
        if record.exists() and original == current:
            return tree

        def checksum(path):
            with path.open("rb") as file:
                return hashlib.file_digest(file, "sha256").hexdigest()

        # Only refresh untouched files. A local deletion or edit takes
        # priority and a competing media edit is recorded for inspection.
        conflicts = []
        for name, prior in sorted(original.items(), reverse=True):
            if name in current and prior == current[name]:
                continue
            dest = tree / name
            if not dest.exists():
                continue
            checked_stat(dest)
            if prior is None:
                if name not in current:
                    try:
                        dest.rmdir()
                    except OSError:
                        conflicts.append(name)
                continue
            if name not in fingerprints or checksum(dest) != fingerprints[name]:
                conflicts.append(name)
            elif name not in current:
                dest.unlink()
                fingerprints.pop(name, None)

        for name, signature in current.items():
            if (name in original and (signature == original[name] or name in conflicts)) or any(
                name == key or name.startswith(key + "/") for key in omitted
            ):
                continue
            dest = tree / name
            if name in original and not dest.exists():
                continue
            if dest.parent.resolve() != dest.parent:
                raise Fault("unsafe_storage")
            if signature is None:
                dest.mkdir(exist_ok=True)
            elif not dest.exists() or name in fingerprints:
                tmp = folder / "importing"
                src = source / name
                checked_stat(src)
                if src.resolve() != src:
                    raise Fault("protected_target")
                shutil.copyfile(src, tmp)
                if [tmp.stat().st_size, src.stat().st_mtime_ns] != signature:
                    raise Fault("usb_base_changed")
                fingerprints[name] = checksum(tmp)
                tmp.replace(dest)
        for name in MOUNTED:
            (tree / name).mkdir(exist_ok=True)
        persist(record, dict(entries=current, hashes=fingerprints, conflicts=conflicts))
    return tree


def mount(descriptors):
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    if DATA.resolve() != DATA:
        raise Fault("unsafe_storage")
    drives = {}
    extra = 3
    for desc, label, fs in descriptors:
        letter, kind, removable, access = desc[:4]
        uid = desc[4:]
        number = {"W": 2, "T": 1, "D": extra}[kind]
        extra += kind == "D"
        base = root = Path(letter + ":/")
        if guid(base) != uid or kind == "T" and not usb(base, label):
            raise Fault("drive_unavailable")
        if access == "O":
            folder = DATA / uid
            folder.mkdir(exist_ok=True, mode=0o700)
            with (DATA / "writer.lock").open("a+b") as lock:
                exclusive(lock)
                root = overlay(base, folder)
        drives[number] = dict(
            root=root,
            base=base,
            uuid=uid,
            label=label or letter + ":",
            letter=letter,
            read_only=access == "R",
            overlay=access == "O",
            conflicts=json.loads((folder / "base.json").read_bytes()).get("conflicts", [])
            if access == "O"
            else [],
            removable=removable == "R",
            filesystem=fs,
        )
    if 1 not in drives:
        root = DATA / "local" / "tree"
        for name in ("master/development", "software", "boot", "the one/settings", "the one/build/brick"):
            (root / name).mkdir(parents=True, exist_ok=True, mode=0o700)
        # Expose the shipped sources as read-only data through Brick.
        for dest, source in (
            (root / "the one/build/brick/brick.py", APP / "windows_brick.py"),
            (root / "the one/settings/t1osversion.txt", APP / "version.txt"),
        ):
            if source.is_file() and not dest.exists():
                try:
                    with dest.open("xb") as out, source.open("rb") as inp:
                        shutil.copyfileobj(inp, out)
                except FileExistsError:
                    pass
        drives[1] = dict(
            root=root,
            label="The One OS (local)",
            uuid="local",
            letter=None,
            read_only=False,
            overlay=False,
            removable=False,
            filesystem="NTFS",
        )
    return dict(sorted(drives.items()))


# Offline data migration


ID = re.compile(r"local|[0-9a-fA-F-]{36}")


def select(name):
    path = name.removeprefix("./").rstrip("/")
    if not path or path in (".", "os"):
        return
    parts = path.split("/")
    if any(not v or v in (".", "..") or "\\" in v or ":" in v or os.path.isreserved(v) for v in parts):
        raise ValueError("Unsafe archive path")
    if parts[:3] == ["os", ".ephemeral", "lintel"] and len(parts) >= 5:
        root = parts[3]
        if root == "python":
            return Path("legacy-packages", *parts[4:])
        if not ID.fullmatch(root):
            raise ValueError("Bad storage identity")
        if parts[-1].endswith((".turn", ".lock", ".ready")):
            return
        if parts[4] in (
            "history",
            "settings.json",
            "brick.log",
            ".brick2-lintel",
            ".rubbish",
            "jobs",
            "startup.json",
        ):
            return Path(root, *parts[4:])
        raise ValueError("Unmapped legacy state " + parts[4])
    if len(parts) > 3 and parts[0] == "lintel-data" and ID.fullmatch(parts[1]) and parts[2] == "upper":
        return Path(parts[1], "tree", *parts[3:])
    if parts[0] == "os" and len(parts) > 1 and parts[1] not in PROTECTED | INTERNAL:
        return Path("local", "tree", *parts[1:])


def convert(path, relative, volumes):
    if path.name == "startup.json":
        path.rename(path.with_name("startup.pending.json"))
    elif path.name == "status" and relative.parts[1] == "jobs":
        row = json.loads(path.read_bytes())
        if row.get("state") == "running":
            row.update(state="lost", exit=None)
        row.pop("worker_identity", None)
        path.write_text(json.dumps(row), encoding="utf8")
    elif relative.parts[1] == ".brick2-lintel":
        if path.suffix == ".active":
            raise ValueError("Recover unfinished legacy changes before importing.")
        if not re.fullmatch(r"C[a-f0-9]{16}\.json", path.name):
            return
        doc, _ = load_segment(path.read_bytes(), path.stem, False)
        if doc["state"] not in ("committed", "rolled_back") or doc["v"] not in (1, 2, 3):
            raise ValueError("Resolve legacy changes before import")
        for entry in doc["entries"]:
            number, _, uid, device = entry["drive"]
            if number == 1 and (uid == "local" or device.startswith(("overlay/", "rubbish/"))):
                entry["drive"][1] = str(DATA / uid / "tree")
            elif uid in volumes:
                entry["drive"][1] = volumes[uid]
            # Keep original revision evidence. A new inode must never authorize
            # undo against a different file simply because the names match.
        path.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf8")


def restore(archive, expected):
    import tarfile

    if DATA.exists():
        raise ValueError("Use an empty native store for import. Existing data will not be merged.")
    DATA.parent.mkdir(exist_ok=True, parents=True)
    volumes = {desc[4:]: str(Path(desc[0] + ":/")) for desc, _, _ in discover([])}
    indexed = {}
    hidden = {}
    seen = set()
    total = 0
    with tempfile.TemporaryDirectory(dir=DATA.parent) as tmp, Path(archive).open("rb") as raw:
        digest = hashlib.file_digest(raw, "sha256").hexdigest()
        if digest != expected.lower():
            raise ValueError("Export digest mismatch")
        raw.seek(0)
        stage = Path(tmp) / "native"
        stage.mkdir(mode=0o700)
        with tarfile.open(fileobj=raw, mode="r:") as src:
            for f in src:
                rel = select(f.name)
                if not rel:
                    continue
                if rel in seen or len(seen) >= 250000:
                    raise ValueError("Archive collision or entry limit")
                seen.add(rel)
                dest = stage / rel
                if f.ischr() and f.devmajor == f.devminor == 0 and rel.parts[1] == "tree":
                    hidden.setdefault(rel.parts[0], []).append(Path(*rel.parts[2:]).as_posix())
                    continue
                if any("overlay.opaque" in k for k in f.pax_headers):
                    raise ValueError("Reconcile opaque USB folders before import")
                if f.isdir():
                    dest.mkdir(exist_ok=True, parents=True)
                    continue
                if not f.isfile() or f.size > shutil.disk_usage(tmp).free - 1024**2:
                    raise ValueError("Unsupported member or insufficient space")
                dest.parent.mkdir(parents=True, exist_ok=True)
                with src.extractfile(f) as data, dest.open("xb") as out:
                    shutil.copyfileobj(data, out)
                if dest.stat().st_size != f.size:
                    raise ValueError("Short import")
                total += f.size
                convert(dest, rel, volumes)
                if dest.exists():
                    with dest.open("rb") as check:
                        indexed[rel.as_posix()] = hashlib.file_digest(check, "sha256").hexdigest()
        if not seen:
            raise ValueError("No Lintel data found")
        for uid, names in hidden.items():
            (stage / uid).mkdir(exist_ok=True)
            (stage / uid / "removed.json").write_text(json.dumps(names), encoding="utf8")
        report = dict(archive=digest, files=len(indexed), bytes=total, sha256=indexed)
        (stage / "migration.json").write_text(json.dumps(report), encoding="utf8")
        stage.rename(DATA)
        print("Restored", len(indexed), "files from", digest)
