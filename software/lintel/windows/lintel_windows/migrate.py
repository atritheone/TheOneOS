"""Import user data from a trusted, offline export. Never launch the old system."""

import hashlib
import json
import os
import re
import shutil
import tarfile
import tempfile
from pathlib import Path

from windows_brick import load_segment
from .drives import discover
from .roots import DATA, PROTECTED, INTERNAL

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
