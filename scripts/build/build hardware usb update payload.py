#!/usr/bin/env python3
"""Build the root-filesystem delta for a version-gated T1OS USB update.

This helper is run as root inside WSL.  It compares the canonical storage.img
filesystem with a freshly installed USB and emits a content-addressed plan plus
a tar containing only changed and newly added managed system files.  Old
hashes are retained for comparison reporting, not used as an installation
gate: a user may legitimately modify T1OS system files.  User accounts,
expanse contents, logs, caches, and runtime-owned settings are never part of
the managed path set.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import tempfile
from typing import Any, Iterator


MANAGED_TREES = (
    "boot",
    "the one/build",
    "the one/drivers/settings",
    "the one/drivers/tools",
    "the one/catalogue/graphics",
    "the one/catalogue/virtualbox",
    "the one/catalogue/audio",
    "the one/catalogue/network",
    "the one/catalogue/image",
    "the one/catalogue/python",
    "the one/software/virtualbox",
    "the one/software/audio",
    "the one/software/network",
    "the one/software/chromium",
    "the one/software/python",
    "the one/software/system",
    "the one/settings/virtualbox",
    "the one/resources/logos",
    "the one/resources/cursors",
)

MANAGED_FILES = (
    "the one/settings/network/cacerts.pem",
    "the one/settings/media/video decode service.json",
    "the one/settings/runtime paths.json",
    "the one/resources/fonts/atkinsonhyperlegiblenext.ttf",
    "the one/resources/fonts/cambria.ttf",
    "the one/resources/fonts/firacode.ttf",
    "the one/resources/fonts/firacodebold.ttf",
    "the one/resources/fonts/firacodesemibold.ttf",
    "the one/resources/system/red_screen_of_death.png",
)

VERSION_PATH = "the one/settings/t1osversion.txt"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--latest-root", required=True, type=Path)
    parser.add_argument("--baseline-root", required=True, type=Path)
    parser.add_argument("--stage", required=True, type=Path)
    parser.add_argument("--from-version", required=True)
    parser.add_argument("--to-version", required=True)
    return parser.parse_args()


def safe_relative(value: str) -> str:
    value = value.replace("\\", "/").strip("/")
    path = PurePosixPath(value)
    if not value or path.is_absolute() or ".." in path.parts:
        raise ValueError(f"unsafe managed path: {value!r}")
    return path.as_posix()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def path_state(path: Path) -> dict[str, Any]:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return {"state": "absent"}
    if stat.S_ISREG(info.st_mode):
        return {
            "state": "present",
            "type": "file",
            "bytes": info.st_size,
            "sha256": sha256_file(path),
        }
    if stat.S_ISLNK(info.st_mode):
        target = os.readlink(path)
        return {
            "state": "present",
            "type": "symlink",
            "target": target,
            "sha256": hashlib.sha256(target.encode("utf-8")).hexdigest(),
        }
    raise RuntimeError(f"managed path is not a regular file or symlink: {path}")


def states_match(left: dict[str, Any], right: dict[str, Any]) -> bool:
    if left.get("state") != right.get("state"):
        return False
    if left.get("state") == "absent":
        return True
    return (
        left.get("type") == right.get("type")
        and left.get("sha256") == right.get("sha256")
    )


def iter_tree(root: Path, relative: str) -> Iterator[str]:
    base = root / relative
    if not base.exists() and not base.is_symlink():
        return
    if not base.is_dir() or base.is_symlink():
        yield relative
        return
    for current_root, directory_names, file_names in os.walk(
        base, topdown=True, followlinks=False
    ):
        current = Path(current_root)
        directory_names[:] = sorted(
            name
            for name in directory_names
            if name != "__pycache__" and not (current / name).is_symlink()
        )
        for name in sorted(file_names):
            if name.endswith((".pyc", ".pyo")):
                continue
            yield (current / name).relative_to(root).as_posix()
        for name in sorted(os.listdir(current)):
            candidate = current / name
            if candidate.is_symlink():
                yield candidate.relative_to(root).as_posix()


def managed_inventory(root: Path) -> set[str]:
    result: set[str] = set()
    for relative in MANAGED_TREES:
        result.update(iter_tree(root, safe_relative(relative)))
    for relative in MANAGED_FILES:
        relative = safe_relative(relative)
        candidate = root / relative
        if candidate.exists() or candidate.is_symlink():
            result.add(relative)
    return result


def copy_managed(source: Path, destination: Path, relative: str) -> None:
    target = destination / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    state = path_state(source)
    if state["type"] == "symlink":
        target.symlink_to(state["target"])
        return
    shutil.copy2(source, target, follow_symlinks=False)


def main() -> int:
    args = parse_args()
    latest_root = args.latest_root.resolve()
    baseline_root = args.baseline_root.resolve()
    stage = args.stage.resolve()
    if not latest_root.is_dir() or not baseline_root.is_dir():
        raise SystemExit("latest and baseline roots must both be mounted directories")
    baseline_version_path = baseline_root / VERSION_PATH
    baseline_version = baseline_version_path.read_text(encoding="utf-8").strip()
    if baseline_version != args.from_version:
        raise SystemExit(
            f"baseline version is {baseline_version!r}, expected {args.from_version!r}"
        )

    latest = managed_inventory(latest_root)
    baseline = managed_inventory(baseline_root)
    # The version file is generated from the requested release number rather
    # than inherited from machine-local current_version.txt or storage.img.
    all_paths = sorted(latest | baseline | {VERSION_PATH})

    stage.mkdir(parents=True, exist_ok=False)
    payload_root = stage / "root-payload"
    payload_root.mkdir()
    records: list[dict[str, Any]] = []
    deletions: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="t1os-version-") as version_temp:
        version_source = Path(version_temp) / "t1osversion.txt"
        version_source.write_text(f"{args.to_version}\n", encoding="utf-8")
        for relative in all_paths:
            old = path_state(baseline_root / relative)
            if relative == VERSION_PATH:
                source = version_source
                new = path_state(source)
            else:
                source = latest_root / relative
                new = path_state(source)
            if states_match(old, new):
                continue
            if new["state"] == "absent":
                if old["state"] == "present":
                    deletions.append({"path": relative, "old": old})
                continue
            copy_managed(source, payload_root, relative)
            records.append(
                {
                    "path": relative,
                    "type": new["type"],
                    **({"bytes": new["bytes"]} if new["type"] == "file" else {}),
                    **({"target": new["target"]} if new["type"] == "symlink" else {}),
                    "sha256": new["sha256"],
                    "old": old,
                    "commit_marker": relative == VERSION_PATH,
                }
            )

    payload_path = stage / "root-payload.tar"
    subprocess.run(
        [
            "tar",
            "--numeric-owner",
            "--format=posix",
            "-C",
            str(payload_root),
            "-cf",
            str(payload_path),
            ".",
        ],
        check=True,
    )
    shutil.rmtree(payload_root)
    plan = {
        "format": "t1os-usb-update-root-plan",
        "format_version": 1,
        "from_version": args.from_version,
        "to_version": args.to_version,
        "version_path": VERSION_PATH,
        "files": records,
        "deletions": deletions,
        "payload": {
            "entry": "root-payload.tar",
            "bytes": payload_path.stat().st_size,
            "sha256": sha256_file(payload_path),
        },
    }
    (stage / "root-plan.json").write_text(
        json.dumps(plan, indent=2, sort_keys=False) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "changed_files": len(records),
                "deleted_files": len(deletions),
                "payload_bytes": payload_path.stat().st_size,
            },
            separators=(",", ":"),
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
