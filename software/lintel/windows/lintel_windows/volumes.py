"""Project Windows volumes into the numbered tiers used by Brick."""

import os
import re
import stat
import time
from nt import _getfinalpathname
from pathlib import Path, PureWindowsPath

from windows_brick import Context, Fault, LIMITS, inside

from .files import FILE_CODECS, hold_parents, open_leaf, pinned
from . import storage
from .inspection import Inspections
from .storage import APP, DATA, INTERNAL, MOUNTED, PROTECTED, checked_stat, guid


def translate(drives, name):
    """Map local Windows paths to the session mounts before normal Brick checks."""
    name = name.replace("\\", "/")
    if name.startswith("//"):
        raise Fault("drive_unavailable", "Use a local drive or a numbered tier.")
    if re.match(r"^[A-Za-z]:[\\/]", name):
        path = PureWindowsPath(name)
        letter = path.drive[0].upper()
        for number, volume in drives.items():
            if volume["letter"] == letter:
                return f"{number}/" + "/".join(path.parts[1:])
        raise Fault("drive_unavailable", f"{letter}: is not mounted in this session")
    return name


class LintelContext(Context):
    file_codecs = FILE_CODECS
    batch_scope = staticmethod(hold_parents)

    # The Windows mounts and the private rubbish tier use different filesystems.
    # Both the destination copy and source removal go in one change journal.
    cross_drive_moves = True
    writer_scope = storage.writer_scope

    def check_other_journals(self, volumes):
        # Called inside the common writer lock. Never race a different
        # root's interrupted publication on the same physical drive.
        import windows_brick as brick

        ids = {value[2] for value in volumes}
        # The current journal is checked by Brick. Skip it before scanning
        # its history, even when it contains many retained changes.
        with os.scandir(DATA) as roots:
            others = [
                DATA / root.name / ".brick2-lintel"
                for root in roots
                if root.is_dir() and DATA / root.name != self.state.parent
            ]
        for marker in (m for folder in others for m in folder.glob("C*.active")):
            record = marker.with_suffix(".json")
            if record.is_file():
                doc, _ = brick.load_segment(record.read_bytes(), record.stem, True)
                if doc["state"] in ("pending", "recovery_required") and any(
                    row["drive"][2] in ids for row in doc["entries"]
                ):
                    raise Fault(
                        "recovery_required", "Recover pending changes on root " + marker.parents[1].name
                    )

    def program_allowed(self, path):
        self.authorize(path)
        return self.drive(path) != 1 or (path.relative_to(self.drives[1]).parts or [""])[0].casefold() in (
            "master",
            "software",
        )

    def release_prepared(self):
        from .files import close_held

        channel = self.host.windows
        channel.reservations.clear()
        channel.reserved = None
        close_held(channel.held)

    def publication_scope(self, tx):
        # Keep ancestor names stable for the complete transaction. Never
        # pin a directory which the transaction itself needs to remove.
        if getattr(tx, "private_tree", False) or all(isinstance(c["new"], bytes) for c in tx.changes.values()):
            return hold_parents()
        from contextlib import nullcontext

        return nullcontext()

    def refresh(self):
        if not self.drives:
            super().refresh()
            self.numbers = {root.anchor.lower(): n for n, root in self.drives.items() if n != 1}

    def physical_system(self, path):
        media = self.host.DRIVES[1]
        if media.get("overlay") and path.is_relative_to(media["base"]):
            parts = path.relative_to(media["base"]).parts
            return bool(parts and parts[0].casefold() in MOUNTED)
        return False

    def lexical_path(self, name):
        if isinstance(name, str) and ("\\" in name or ":" in name or name.startswith("//")):
            name = translate(self.host.DRIVES, name)
        if self.physical_system(self.cwd) and not re.match(r"^\d+/", name):
            name = self.display() + "/" + name if not name.startswith("/") else "1" + name
        path = super().lexical_path(name)
        if (match := re.match(r"^(\d+)/", name)) and int(match[1]) != 1 and path.is_relative_to(DATA):
            raise Fault("protected_target", status="denied")
        media = self.host.DRIVES[1]
        if media.get("overlay") and path.is_relative_to(media["root"]):
            rel = path.relative_to(media["root"])
            if rel.parts and rel.parts[0].casefold() in MOUNTED:
                return media["base"] / rel
        return path

    def __init__(self, *, host, language, root=None, gui=False):
        self.rubbish_root = Path(host.data) / ".rubbish"
        self.measure_io = bool(getattr(host, "windows", None) and host.windows.features.get("measure"))
        self.adapter = host
        self.network = host
        super().__init__(root=host.data, host=host, language=language, gui=gui)
        self.inspections = Inspections()
        self.file_indexes = getattr(host.windows, "file_indexes", None)
        self.cwd = self.drives[1]
        self.writer_lock = DATA / "writer.lock"
        if host.windows and any(
            root.anchor.lower() == self.state.anchor.lower() for root, _ in host.windows.host.volumes.values()
        ):
            from .files import WindowsSegment

            self.segment_writer = WindowsSegment
        self.legacy = lambda name, args: host.service(self, name, args)

    def identity(self):
        return "lintel", os.getpid()

    def drive(self, path):
        if not isinstance(path, Path):
            path = Path(path)
        known = self.drive_cache.get(path)
        if known is not None:
            return known
        number = self.find_drive(path)
        if len(self.drive_cache) < 256:
            self.drive_cache[path] = number
        return number

    def find_drive(self, path):
        if inside(path, self.drives[1]) or inside(path, self.rubbish_root) or self.physical_system(path):
            return 1
        number = self.numbers.get(path.anchor.lower())
        if number is not None and inside(path, self.drives[number]):
            return number
        return super().drive(path)

    def check_components(self, target):
        try:
            checked_stat(target)
            actual = target
        except FileNotFoundError:
            actual = target.parent
        # An exact final name already proves the canonical spelling. Use the
        # normal resolver for missing parents, aliases and alternate casing.
        name = str(actual)
        try:
            if _getfinalpathname(name) == "\\\\?\\" + name:
                return
        except OSError:
            pass
        if actual.resolve(strict=False) != actual:
            raise Fault("link_target_required", status="denied")

    def version_identity(self, key):
        # The native verification marker selects a backend. It is not part
        # of the stat key used by the shared reader of the same file.
        return key[1:] if key and key[0] == "win" else key

    def recheck(self, versions, code="stale_revision"):
        native = {self.display(p): key[1:] for p, key in versions.items() if key and key[0] == "win"}
        if native:
            try:
                self.host.windows.call("verify", records=native)
            except (Fault, OSError) as exc:
                raise Fault(code) from exc
            versions = {p: key for p, key in versions.items() if not key or key[0] != "win"}
        return super().recheck(versions, code)

    def open_observed(self, path):
        # The caller compares the open file's stat with the traversal stamp.
        self._scope(path, metadata=True)
        return self.open_checked_file(path)

    def manifest_reader(self, root):
        return self.open_checked_file

    @staticmethod
    def open_checked_file(path):
        with pinned(path.parent, parent_only=True):
            return open_leaf(path)

    def journal_device(self, path):
        # st_dev is assigned per mount namespace. Windows volume GUIDs survive
        # a fresh launch. Including the storage mode keeps a local edit from
        # being replayed against the underlying USB after its ACLs change.
        if inside(path, self.rubbish_root):
            return "rubbish/" + self.host.DRIVES[1]["uuid"]
        info = self.host.DRIVES[self.drive(path)]
        return ("overlay/" if info.get("overlay") else "volume/") + info["uuid"]

    def display(self, path=None):
        target = self.cwd if path is None else path if isinstance(path, Path) else Path(path)
        if inside(target, self.rubbish_root):
            return "1/" + target.relative_to(self.root).as_posix()
        if self.physical_system(target):
            return "1/" + target.relative_to(self.host.DRIVES[1]["base"]).as_posix()
        number = self.drive(target)
        return str(number) + "/" + "/".join(target.parts[len(self.drives[number].parts) :])

    def resolve(self, name, *, write=False, links=True):
        # Only the trusted undo/recovery path resolves internal recycle entries.
        if not links and isinstance(name, str) and name.startswith("1/.rubbish/"):
            target = self.root / name[2:]
            return self.authorize(target, write=write)
        path = super().resolve(name, write=write, links=links)
        if links and self.host.isarraylink(path):
            effective, error = self.host.resolvearraylink(path)
            if error or write:
                raise Fault("invalid_link" if error else "link_target_required")
            self.record(path)
            self.links[self.display(path)] = self.display(effective)
            path = self.authorize(Path(effective))
        return path

    def omit_entry(self, root, entry):
        name = entry.name
        # DirEntry already has the Windows reparse tag. Avoid a separate
        # filesystem lookup per name. metadata() still checks the live path.
        if entry.is_symlink() or entry.is_junction() or (root / name) in (DATA, APP):
            return True
        if root == self.drives[1]:
            return name.casefold() in INTERNAL | {".rubbish", "system volume information", "$recycle.bin"}
        if root == Path("/the one/drivers"):
            return name in ("processes", "state", "nodes")
        if root in self.drives.values():
            return name.casefold() in (
                "system volume information",
                "$recycle.bin",
                "pagefile.sys",
                "swapfile.sys",
                "hiberfil.sys",
                "dumpstack.log.tmp",
            )
        return False

    def _scope(self, target, write=False, *, metadata=False):
        if not isinstance(target, Path):
            target = Path(target)
        if hasattr(self, "workspace") and not inside(target, self.workspace):
            raise Fault("outside_workspace", status="denied")
        if inside(target, self.rubbish_root):
            if ".." in target.parts or target.resolve(strict=False) != target:
                raise Fault("protected_target", status="denied")
            return 1
        number = super()._scope(target, write)
        drive = self.host.DRIVES[number]
        if drive.get("letter") and guid(drive["base"]) != drive["uuid"]:
            raise Fault("drive_unavailable")
        root = drive["base"] if self.physical_system(target) else self.drives[number]
        parts = target.parts[len(root.parts) :]
        first = parts[0].casefold() if parts else ""
        if number == 1:
            if first in INTERNAL | {".rubbish"} or write and first in PROTECTED:
                raise Fault("protected_target", status="denied")
        elif (
            inside(target, DATA)
            or inside(target, APP)
            or write
            and (inside(DATA, target) or inside(APP, target))
        ):
            raise Fault("protected_target", status="denied")
        if first in ("system volume information", "$recycle.bin"):
            raise Fault("protected_target", status="denied")
        if not write and not hasattr(self, "workspace"):
            # Context._scope already checks workspace paths and writes.
            self.check_components(target)
        return number

    def authorize(self, target, write=False):
        if self.metrics is not None:
            self.metrics["authorizations"] = self.metrics.get("authorizations", 0) + 1
        if not isinstance(target, Path):
            target = Path(target)
        if self.drive(target) == 1:
            return super().authorize(target, write)
        number = self._scope(target, write)
        if write:
            self.verify()
            if target == self.drives[number]:
                raise Fault("protected_target", status="denied")
            if self.host.DRIVES[number]["read_only"]:
                raise Fault("read_only_drive", status="denied")
            if not self.host.bricklsmmutationallowed(str(target)):
                raise Fault("permission_denied", status="denied")
        return target

    def begin(self):
        super().begin()
        self.drive_cache = {}
        if self.metrics is not None:
            self.host.windows.metrics = self.metrics["windows_calls"] = {}
            self.metrics.update(getattr(self, "queue_metrics", {}))

    def keep(self, name, rows):
        super().keep(name, rows)
        self.inspections.sources.pop(name, None)
        self.inspections.failed.discard(name)

    def read(self, path, maximum=LIMITS["file"], *, observed=None):
        pool = getattr(self, "source_pool", None)
        if pool is None:
            return super().read(path, maximum, observed=observed)
        if path in pool.entries:
            # Reopen even on a hit to enforce current access and descriptor identity.
            with self.open(path, observed=observed):
                raw = pool.get(self, path)
                if raw is not None:  # Another scan can evict this entry while we reopen it.
                    if len(raw) > maximum:
                        raise Fault("file_too_large", path=self.display(path))
                    return raw
        raw = super().read(path, maximum, observed=observed)
        pool.put(self, path, raw)
        return raw

    def read_branch(self, steps):
        # Every branch still passes its own volume, path and provider checks.
        # Ineligible or unresolvable sources need normal per-step diagnostics.
        if hasattr(self, "workspace"):
            return NotImplemented
        return self.read_pipeline(steps, batch=True)

    def read_pipeline(self, steps, *, batch=False):
        channel = getattr(self.host, "windows", None)
        if (
            not steps
            or not channel
            or not channel.features.get("pipeline")
            or self.bytes
            or self.entries
            or steps[0].name not in channel.features["pipeline"]
            or steps[0].link not in (("start", "also") if batch else ("start",))
            or steps[0].args.get("each")
            or steps[0].args.keys() & {"implementations", "signatures", "sites", "trace", "delta", "updates",
                                        "complete_lines"}
            or any(step.spec.effect != "read" or "reference" in step.args for step in steps)
            or any(step.link != "then" or step.name not in channel.features["reducers"] for step in steps[1:])
        ):
            return NotImplemented
        source = steps[0].args
        path = self.lexical_path(source.get("path", source.get("source", ".")))
        # Keep overlapping project scans on the shared source pool. A source
        # inspection elsewhere need not disable the native pipeline.
        if batch and any(root is None or inside(path, root) or inside(root, path) for root in self.project_batch):
            return NotImplemented
        if self.drive(path) not in channel.features["drives"]:
            return NotImplemented
        self._scope(path, metadata=True)
        self.tick()
        before = channel.transferred
        started = time.monotonic()
        data = channel.call(
            "pipeline",
            path=self.display(path),
            source=getattr(self, "batch_source", None),
            pool=getattr(self, "source_pool", None) if steps[0].spec.family == "projects" else None,
            debit=self.tick if batch else None,
            steps=[[s.name, s.args, s.span] for s in steps],
            seconds=max(0, self.deadline - started),
        )
        if data is None:
            return NotImplemented
        counters = data.pop("counters", None)
        if self.metrics is not None:
            for key, value in (counters or {}).items():
                self.metrics[key] = self.metrics.get(key, 0) + value
            self.metrics.update(
                route="windows",
                pipeline=True,
                provider_batches=self.metrics.get("provider_batches", 0) + 1,
                provider_bytes=self.metrics.get("provider_bytes", 0) + channel.transferred - before,
                provider_ms=round(self.metrics.get("provider_ms", 0) + (time.monotonic() - started) * 1000, 3),
            )
        self.large_stream = data.pop("large_stream")
        for target, stamp in data.pop("observations").items():
            self.record(target, ("win", *stamp))
        if not batch:
            self.tick(data["bytes_read"], data["entries"])
        data["cwd"] = self.display()
        return data

    def read_for_edit(self, path):
        channel = getattr(self.host, "windows", None)
        if (
            not channel
            or not channel.features.get("edit_source")
            or self.versions
            or not self.can_stage(path)
            or hasattr(self, "workspace")
        ):
            return self.read(path)
        reply = channel.call("edit_source", path=self.display(path))
        if reply is None:
            return self.read(path)
        data = reply["data"]
        self.tick(len(data))
        self.record(path, ("win", *reply["key"]))
        return data

    def copy_files(self, tx, source, destination, wildcard):
        source = source.replace("\\", "/")
        folder, sep, pattern = source.rpartition("/")
        channel = getattr(self.host, "windows", None)
        if (
            not channel
            or not channel.features.get("copy_files")
            or self.versions
            or hasattr(self, "workspace")
            or not pattern
            or any(ch in folder for ch in "*?[")
        ):
            return False
        path = self.lexical_path(folder + "/" if sep else ".")
        target = self.lexical_path(destination)
        if (
            not self.can_stage(target)
            or self.drive(path) != self.drive(target)
            or pattern in (".", "..")
            or wildcard
            and path == target
        ):
            return False
        if wildcard:
            path = self.resolve(folder + "/" if sep else ".")
        else:
            self._scope(path / pattern, metadata=True)
        target = self.resolve(destination, write=True)
        directory = target.is_dir()
        if self.drive(path) != self.drive(target) or wildcard and (not directory or path == target):
            return False
        reply = channel.call("copy_files", path=self.display(path), pattern=pattern, wildcard=bool(wildcard))
        if reply is None:
            return False
        self.tick(reply["bytes"], reply["entries"])
        for name, key in reply["observations"].items():
            self.record(self.lexical_path(name), ("win", *key))
        for name, raw, mode in reply["items"]:
            self.tick()
            src = path / name
            if src not in self.versions or src.parent != path:
                raise Fault("stale_revision")
            dest = target / name if directory else target
            if dest == src or inside(dest, src):
                raise Fault("invalid_destination")
            tx.put(
                dest,
                raw,
                source=src,
                mode=mode,
            )
        return True

    def pack_windows(self, source, dest, args):
        channel = getattr(self.host, "windows", None)
        if (
            not channel
            or not channel.features.get("pack")
            or self.drive(source) != self.drive(dest)
            or self.drive(source) not in channel.features["drives"]
            or hasattr(self, "workspace")
            or not source.is_dir()
            or self.versions
        ):
            return NotImplemented
        reply = channel.call("pack", path=self.display(source), target=self.display(dest), options=args)
        self.tick(reply["bytes"], reply["entries"])
        for name, key in reply["observations"].items():
            self.record(self.lexical_path(name), ("win", *key))
        return reply["data"]

    def tree_child(self, path):
        # Only valid below an absent tree root. The parent is checked at
        # publication and Windows exclusively creates every private member.
        # The absent parent and destination were authorized by Change.put.
        # Check each new leaf. The provider rechecks containment and spelling.
        if os.path.isreserved(path.name) or path.name in (".", ".."):
            raise Fault("protected_target", status="denied")
        return self.display(path)

    def can_stage(self, path):
        channel = getattr(self.host, "windows", None)
        return bool(
            channel and channel.features["staging"] and self.drive(path) in channel.features["drives"]
        )

    def prepare_windows_tree(self, root, temp, changes):
        rows = []
        for path, change in changes.items():
            if path == root:
                self.authorize(path, write=True)
                self.authorize(temp, write=True)
                continue
            scratch = temp / path.relative_to(root)
            # The final path was checked by put_tree_member. This sibling
            # is private and must pass the provider's rooted manifest checks.
            data = change["new"]
            rows.append(
                [
                    self.display(scratch),
                    data if isinstance(data, bytes) else None,
                    change["after"],
                ]
            )
        return self.host.windows.call(
            "prepare_tree", target=self.display(root), scratch=self.display(temp), entries=rows
        )

    def publish_windows_tree(self, root, temp):
        self.host.windows.call("publish_tree", target=self.display(root), scratch=self.display(temp))

    def windows_publish(self, path, temp):
        self.host.windows.call("commit_file", target=self.display(path), scratch=self.display(temp))

    def windows_stage_group(self, changes, temps):
        entries = []
        for path, change in changes.items():
            self.tick()
            self.authorize(temps[path], write=True)
            entries.append((self.display(path), self.display(temps[path]), change["before"], change["new"]))
        digests = self.host.windows.call("stage_group", entries=entries)
        for change, digest in zip(changes.values(), digests, strict=True):
            if digest != change["after"]:
                raise Fault("stale_revision")

    def windows_stage(self, path, temp, change):
        data = change["new"]

        channel = getattr(self.host, "windows", None)
        if not self.can_stage(temp):
            return False
        self.authorize(temp, write=True)
        expected = change["after"]
        actual = channel.call(
            "stage",
            target=self.display(path),
            scratch=self.display(temp),
            before=change["before"],
            payload=data,
        )
        if actual != expected:
            raise Fault("stale_revision")
        return True

    def metadata(self, path):
        if self.metrics is not None:
            self.metrics["metadata"] = self.metrics.get("metadata", 0) + 1
        self._scope(path, metadata=True)
        info = checked_stat(path)
        if stat.S_ISLNK(info.st_mode):
            raise Fault("link_target_required", status="denied")
        return info
