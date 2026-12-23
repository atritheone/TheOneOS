"""Stable numbered volumes and a persistent local layer for protected USB media."""

import hashlib
import json
import os
import shutil
from pathlib import Path

from windows_brick import Fault, persist
from .drives import guid, usb
from .locks import exclusive

APP = Path(__file__).resolve().parents[1]
DATA = Path(os.environ["LOCALAPPDATA"]) / "Lintel" / "native"
PROTECTED = {".ephemeral", ".remainder", ".rubbish", "boot", "the one"}
INTERNAL = {"dev", "etc", ".ephemeral"}
SYSTEM = {"system volume information", "$recycle.bin"}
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
            dirs[:] = [d for d in dirs if d.casefold() not in PROTECTED | INTERNAL | SYSTEM]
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
