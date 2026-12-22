"""Revision-bound plans, same-tier publication and compensating change sets."""

import base64
import contextlib
import difflib
import errno
import json
import os
import re
import shutil
import stat
import threading
import time
import uuid

from .context import (
    LIMITS,
    Fault,
    digest,
    encode,
    ident,
    inside,
    result,
    revision,
    stamp,
)

LOCK = threading.RLock()
DIRECTORY = object()
CHANGES = LIMITS["journal_changes"]
QUOTA = LIMITS["journal_bytes"]


def syncdir(path):
    if os.name == "nt":
        return
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            os.fsync(fd)
        except OSError as error:
            if error.errno not in (errno.EINVAL, errno.ENOTSUP):
                raise
    finally:
        os.close(fd)


def state_dir(ctx):
    ctx.verify()
    if ctx.host and not ctx.host.bricklsmmutationallowed(str(ctx.state)):
        raise Fault("permission_denied", status="denied")
    ctx.state.mkdir(mode=0o700, exist_ok=True)
    info = ctx.state.lstat()
    if not stat.S_ISDIR(info.st_mode) or (
        os.name != "nt" and (info.st_mode & 0o077 or info.st_uid != os.geteuid())
    ):
        raise Fault("unsafe_journal", status="denied")
    return ctx.state


@contextlib.contextmanager
def locked(ctx):
    with LOCK:
        folder = state_dir(ctx)
        fd = os.open(folder / "writer.lock", os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            if os.name == "posix":
                import fcntl

                while True:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        ctx.pause(0.025)
            elif os.name == "nt":
                import msvcrt

                while True:
                    try:
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                        break
                    except OSError as error:
                        if error.errno not in (errno.EACCES, errno.EDEADLK):
                            raise
                        ctx.pause(0.025)
            yield
        finally:
            os.close(fd)


def stage(path, data, mode, *, temporary=None):
    temporary = temporary or path.with_name(".brick-" + ident("T"))
    with open(temporary, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as stream:
        try:
            stream.write(data)
            stream.flush()
            if hasattr(os, "fchmod"):
                os.fchmod(stream.fileno(), mode & 0o777)
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    return temporary


def persist(path, record):
    tmp = stage(path, encode(record), 0o600)
    try:
        os.replace(tmp, path)
        syncdir(path.parent)
    finally:
        tmp.unlink(missing_ok=True)


def publish_new(temp, path):
    if os.name == "nt":
        os.rename(temp, path)
        return
    # Linux provides an atomic no-clobber rename even on filesystems where
    # hard links are unavailable. Fall back only to an exclusive hard link.
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    if hasattr(libc, "renameat2"):
        if libc.renameat2(-100, os.fsencode(temp), -100, os.fsencode(path), 1) == 0:
            return
        error = ctypes.get_errno()
        if error not in (errno.ENOSYS, errno.EINVAL, errno.ENOTSUP):
            raise OSError(error, os.strerror(error), str(path))
    os.link(temp, path, follow_symlinks=False)
    temp.unlink()


def fingerprint(value):
    return None if value is None else "tier" if value is DIRECTORY else digest(value)


def snapshot(ctx, path):
    key = stamp(path)
    if key is None:
        return None
    if path.is_dir():
        return DIRECTORY
    return ctx.read(path)


def step_log(ctx, change):
    return ctx.state / (change + ".active")


def prepared_path(path, change, number):
    return path.with_name(f".brick-{change}-{number}.tmp")


def progress(log, number, entry):
    """Append one short state transition rather than rewriting every before-image."""
    row = [number, entry["state"], entry.get("staged"), entry.get("revision"), entry.get("attributes")]
    log.write(encode(row) + b"\n")
    log.flush()
    os.fsync(log.fileno())


def replay_log(ctx, doc):
    path = step_log(ctx, doc["id"])
    if doc["state"] != "pending" or not path.exists():
        return
    if path.is_symlink() or path.stat().st_size > 1024 * 1024:
        raise Fault("invalid_journal")
    for line in path.read_bytes().splitlines(keepends=True):
        if not line.endswith(b"\n"):
            break  # a torn trailing record never authorises another publish
        index, state, temp, published, *attributes = json.loads(line)
        if (
            type(index) is not int
            or not 0 <= index < len(doc["entries"])
            or state not in ("publishing", "committed")
        ):
            raise Fault("invalid_journal")
        doc["entries"][index].update(
            state=state, staged=temp, revision=published, attributes=attributes[0] if attributes else None
        )


def pending(ctx):
    """Detect interrupted changes without letting a read request modify user files."""
    if not ctx.state.is_dir():
        return []
    keys = [path.stem for path in ctx.state.glob("C*.active")]
    if not keys:
        return []
    found = []
    with locked(ctx):
        for key in keys[:CHANGES]:
            path = step_log(ctx, key)
            if path.exists() and path.with_suffix(".json").is_file():
                doc = read_record(ctx, key)
                if doc["state"] in ("pending", "recovery_required"):
                    found.append(key)
    return found


def read_record(ctx, change):
    ctx.verify()
    if not re.fullmatch("C[0-9a-f]{16}", change):
        raise Fault("invalid_change")
    path = state_dir(ctx) / (change + ".json")
    if path.is_symlink() or path.stat().st_size > QUOTA:
        raise Fault("invalid_journal")
    doc = json.loads(path.read_bytes())
    if (
        not isinstance(doc, dict)
        or doc.get("user") != ctx.principal[0]
        or doc.get("id") != change
        or doc.get("v") != 1
        or doc.get("state") not in ("pending", "recovery_required", "committed", "rolled_back")
        or not isinstance(doc.get("entries"), list)
        or len(doc["entries"]) > LIMITS["changes"]
        or not isinstance(doc.get("paths"), list)
        or len(doc["paths"]) != len(doc["entries"])
    ):
        raise Fault("invalid_journal")
    for entry, row in zip(doc["entries"], doc["paths"]):
        if (
            not isinstance(entry, dict)
            or not isinstance(row, dict)
            or not isinstance(entry.get("path"), str)
            or not re.match(r"^[0-9]+/", entry["path"])
            or any(k not in entry or entry[k] != row.get(k) for k in ("path", "before", "after"))
            or entry.get("state")
            not in ("unchanged", "publishing", "committed", "rolled_back", "recovery_required")
            or type(entry.get("mode")) is not int
            or not 0 <= entry["mode"] <= 0o7777
        ):
            raise Fault("invalid_journal")
    replay_log(ctx, doc)
    return doc


def public(doc):
    row = {k: doc[k] for k in ("id", "time", "state", "directive", "paths")}
    if doc["state"] == "recovery_required":
        row["conflicts"] = [
            {"path": e["path"], "code": e["conflict"]} for e in doc["entries"] if "conflict" in e
        ]
    return row


def list_records(ctx):
    if ctx.state.exists():
        for key in sorted(state_dir(ctx).glob("C*.json"), key=lambda p: p.stat().st_mtime_ns, reverse=True):
            yield read_record(ctx, key.stem)


def space(ctx, required):
    records = sorted(ctx.state.glob("C*.json"), key=lambda p: p.stat().st_mtime_ns)
    total = sum(f.stat().st_size for f in records)
    count = len(records)
    for path in records:
        if total + required <= QUOTA and count < CHANGES:
            return
        doc = read_record(ctx, path.stem)
        if doc["state"] in ("pending", "recovery_required"):
            continue
        total -= path.stat().st_size
        path.unlink()
        count -= 1
    if required + total > QUOTA or count >= CHANGES:
        raise Fault("journal_full")


def boot_id(ctx):
    if ctx.host:
        try:
            with open("/the one/drivers/processes/sys/kernel/random/boot_id", encoding="ascii") as stream:
                return str(uuid.UUID(stream.read(128).strip()))
        except (OSError, ValueError):
            pass
    return None


def attributes(path):
    info = path.stat(follow_symlinks=False)
    return [info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode), info.st_nlink]


def journal_stamp(ctx, path):
    """Keep every revision field but allow a stable volume ID for private mounts."""
    value = stamp(path)
    device = getattr(ctx, "journal_device", None)
    if value and device:
        return (device(path), *value[1:])
    return value


def revision_matches(path, entry, live, after_boot):
    # T1OS touches ctime when restoring the user's file ownership at login.
    # Only a *verified* new boot may ignore ctime, and only for an unchanged
    # post-image, inode, length, mtime, owner, group, mode and link count.
    post = tuple(entry.get("revision") or ())
    return live == post or bool(
        after_boot and post and live[:4] == post[:4] and entry.get("attributes") == attributes(path)
    )


def restore_one(ctx, path, entry, after_boot=False):
    """Compensate only a verified post-image. Do not overwrite a newer edit."""
    ctx.authorize(path, write=True)
    ctx.versions.pop(path, None)
    current = snapshot(ctx, path)
    actual = fingerprint(current)
    if actual == entry["before"]:
        return "unchanged"
    if actual != entry["after"]:
        raise Fault("recovery_required", path=ctx.display(path))
    live = journal_stamp(ctx, path) or ()
    post = tuple(entry.get("revision") or ())
    if post and (
        live[:2] != post[:2] if current is DIRECTORY else not revision_matches(path, entry, live, after_boot)
    ):
        raise Fault("stale_revision", path=ctx.display(path))
    if (
        not post
        and entry.get("staged")
        and (
            live[:4] != tuple(entry["staged"])[:4]
            or entry.get("attributes")
            and entry["attributes"] != attributes(path)
        )
    ):
        raise Fault("stale_revision", path=ctx.display(path))
    if entry["before"] is None:
        path.rmdir() if current is DIRECTORY else path.unlink()
    elif entry["before"] == "tier":
        path.mkdir(mode=entry["mode"])
    else:
        data = base64.b64decode(entry["original"], validate=True)
        if digest(data) != entry["before"]:
            raise Fault("invalid_journal")
        tmp = stage(path, data, entry["mode"])
        try:
            if current is None:
                publish_new(tmp, path)
            else:
                ctx.recheck({path: ctx.versions[path]})
                os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    syncdir(path.parent)
    ctx.versions.pop(path, None)
    return "rolled_back"


def recover(ctx, doc):
    failed = False
    boot = boot_id(ctx)
    after_boot = boot and doc.get("boot") and boot != doc["boot"]
    saved = ctx.cancel, ctx.stop, ctx.deadline, ctx.bytes
    # Cancellation must not strand a partially applied plan.
    ctx.cancel, ctx.stop = threading.Event(), threading.Event()
    ctx.deadline, ctx.bytes = time.monotonic() + 60, 0
    try:
        for index in reversed(range(len(doc["entries"]))):
            entry = doc["entries"][index]
            entry.pop("conflict", None)
            try:
                path = ctx.resolve(entry["path"], write=True, links=False)
                if entry.get("drive") != drive_id(ctx, path):
                    raise Fault("drive_changed")
                temporary = prepared_path(path, doc["id"], index)
                if temporary.exists():
                    if (
                        entry["after"] in (None, "tier")
                        or not temporary.is_file()
                        or fingerprint(ctx.read(temporary)) != entry["after"]
                    ):
                        raise Fault("temporary_changed")
                    temporary.unlink()
                    ctx.versions.pop(temporary, None)
                if entry["state"] in ("publishing", "committed", "recovery_required"):
                    entry["state"] = restore_one(ctx, path, entry, after_boot)
            except (OSError, ValueError, Fault) as error:
                entry["conflict"] = error.code if isinstance(error, Fault) else "recovery_error"
                failed = True
        doc["state"] = "recovery_required" if failed else "rolled_back"
        persist(ctx.state / (doc["id"] + ".json"), doc)
        if not failed:
            step_log(ctx, doc["id"]).unlink(missing_ok=True)
            syncdir(ctx.state)
    finally:
        ctx.cancel, ctx.stop, ctx.deadline, ctx.bytes = saved
    return not failed


def drive_id(ctx, path):
    number = ctx.drive(path)
    volume = ctx.host.DRIVES[number] if ctx.host else {}
    device = getattr(ctx, "journal_device", None)
    return [
        number,
        str(ctx.drives[number]),
        volume.get("uuid", ""),
        device(path) if device else ctx.drives[number].stat().st_dev,
    ]


def journal_siblings(ctx):
    """Identify the journal parent and every entry except our own private directory."""
    folder = ctx.state.parent
    ctx.authorize(folder)
    info = folder.stat(follow_symlinks=False)
    siblings = {}
    with os.scandir(folder) as scan:
        for entry in scan:
            if entry.name != ctx.state.name:
                ctx.tick(count=1)
                siblings[entry.name] = entry.inode()
    return info.st_dev, info.st_ino, info.st_uid, info.st_gid, info.st_mode, siblings


class Change:
    def __init__(self, ctx, directive):
        self.ctx, self.name = ctx, directive
        self.changes = {}
        self.keys = set()
        self.sources = {}
        self.volumes = {}
        self.guards = {}
        self.size = 0
        self.unchanged = []
        self.id = ident("P")
        self.created = time.monotonic()
        self.owner = ctx.principal, ctx.session, ctx.cwd

    def put(self, path, data, *, replace=False, mode=None, source=None, matches=None):
        ctx = self.ctx
        ctx.tick()
        path = ctx.authorize(path, write=True)
        if ctx.host and ctx.host.isarraylink(str(path)):
            raise Fault("link_target_required", path=ctx.display(path))
        key = ctx.display(path).casefold()
        if key in self.keys:
            raise Fault("duplicate_destination", path=ctx.display(path))
        self.keys.add(key)
        self.volumes[path] = drive_id(ctx, path)
        if len(self.changes) >= LIMITS["changes"]:
            raise Fault("selection_too_large")
        if not path.parent.is_dir() and self.changes.get(path.parent, {}).get("new") is not DIRECTORY:
            raise Fault("missing_parent", path=ctx.display(path.parent))
        if path.parent.is_dir():
            if not os.access(path.parent, os.W_OK):
                raise PermissionError()
            if not path.exists() and any(
                n.casefold() == path.name.casefold() for n in os.listdir(path.parent)
            ):
                raise Fault("name_collision", path=ctx.display(path))
        before = ctx.record(path)
        if before and not replace:
            raise Fault("already_exists", path=ctx.display(path))
        if before and data is not None and path.is_dir() != (data is DIRECTORY):
            raise Fault("type_mismatch", path=ctx.display(path))
        if before and not path.is_dir() and path.stat().st_nlink != 1:
            raise Fault("multiple_links", path=ctx.display(path))
        original = snapshot(ctx, path) if before else None
        if data == original:
            self.unchanged.append(ctx.display(path))
            return
        if data is None and inside(ctx.cwd, path):
            raise Fault("active_tier")
        if isinstance(data, bytes) and len(data) > LIMITS["file"]:
            raise Fault("file_too_large")
        self.size += sum(len(x) for x in (data, original) if isinstance(x, bytes))
        if self.size > LIMITS["output"]:
            raise Fault("change_too_large")
        previous_mode = stat.S_IMODE(path.stat().st_mode) if before else 0o700 if data is DIRECTORY else 0o600
        self.changes[path] = {
            "new": data,
            "old": original,
            "mode": mode if mode is not None else previous_mode,
            "original_mode": previous_mode,
            "matches": matches,
        }
        if source is not None:
            self.sources[path] = ctx.display(source)

    def describe(self, diff=False):
        for path, change in self.changes.items():
            old, new = change["old"], change["new"]
            action = "create" if old is None else "remove" if new is None else "replace"
            row = {
                "path": self.ctx.display(path),
                "action": action,
                "before": fingerprint(old),
                "after": fingerprint(new),
            }
            if path in self.sources:
                row["source"] = self.sources[path]
            if change["matches"] is not None:
                row["matches"] = change["matches"]
            if diff and isinstance(old, bytes) and isinstance(new, bytes):
                if len(old) + len(new) <= 262144:
                    try:
                        row["diff"] = "".join(
                            difflib.unified_diff(
                                old.decode().splitlines(True),
                                new.decode().splitlines(True),
                                row["path"],
                                row["path"],
                            )
                        )
                    except UnicodeError:
                        row["binary"] = True
                else:
                    row["diff_omitted"] = "over_256_kib"
            yield row

    def finish(self, preview=False):
        ctx = self.ctx
        self.guards = dict(ctx.versions)
        if not self.changes:
            return result(
                [{"path": p, "action": "unchanged"} for p in self.unchanged], "unchanged", changed=0
            )
        for path in self.changes:
            parent = path.parent
            while not parent.exists():
                parent = parent.parent
            if shutil.disk_usage(parent).free < self.size:
                raise Fault("insufficient_space")
        ctx.recheck(self.guards)
        if preview:
            used = sum(plan.size for plan in ctx.plans.values())
            if len(ctx.plans) >= LIMITS["plans"] or used + self.size > LIMITS["total"]:
                raise Fault("plan_limit")
            self.digest = digest(
                encode([self.name, list(self.describe()), [(str(k), v) for k, v in self.guards.items()]])
            )
            ctx.plans[self.id] = self
            return result(
                list(self.describe(True)),
                "preview",
                plan=self.id,
                digest=self.digest,
                changed=0,
                targets=len(self.changes),
                expires_in=LIMITS["plan_seconds"],
                reversible=True,
            )
        return self.apply()

    def apply(self):
        ctx = self.ctx
        if (
            self.owner != (ctx.principal, ctx.session, ctx.cwd)
            or time.monotonic() - self.created > LIMITS["plan_seconds"]
        ):
            raise Fault("expired_plan", status="denied")
        if any(drive_id(ctx, path) != key for path, key in self.volumes.items()):
            raise Fault("drive_changed", status="denied")
        # The first lock can create the private journal in a tier that was
        # itself scanned. Compare the complete sibling set across this one
        # transition. A preview never has to create its journal in advance.
        parent = ctx.state.parent
        before = journal_siblings(ctx) if parent in self.guards and not ctx.state.exists() else None
        ctx.recheck(self.guards)
        # The global lock serialises Brick writers. Unrelated editors are checked
        # once more at each publish boundary.
        with locked(ctx):
            if self.name in ("create", "create tier") and getattr(self, "missing", False):
                target = next(reversed(self.changes))
                if stamp(target) and (target.is_dir() if self.name == "create tier" else target.is_file()):
                    return result([{"path": ctx.display(target)}], "unchanged", changed=0)
            guards = self.guards
            if before is not None:
                key = stamp(parent)
                if before != journal_siblings(ctx):
                    raise Fault("stale_revision", path=ctx.display(parent))
                guards = {**guards, parent: key}
            ctx.recheck(guards)
            return self._commit()

    def _commit(self):
        ctx, cid = self.ctx, ident("C")
        record_path = ctx.state / (cid + ".json")
        doc = {
            "v": 1,
            "id": cid,
            "directive": self.name,
            "user": ctx.principal[0],
            "time": time.time(),
            "state": "pending",
            "paths": list(self.describe()),
            "entries": [],
            "boot": boot_id(ctx),
        }
        temps = {}
        for path, change in self.changes.items():
            old, new = change["old"], change["new"]
            doc["entries"].append(
                {
                    "path": ctx.display(path),
                    "state": "unchanged",
                    "before": fingerprint(old),
                    "after": fingerprint(new),
                    "drive": self.volumes[path],
                    "mode": change["original_mode"],
                    "original": base64.b64encode(old).decode() if isinstance(old, bytes) else None,
                }
            )
        space(ctx, len(encode(doc)) + 4096 + 512 * len(self.changes))
        marker = step_log(ctx, cid)
        with marker.open("xb") as log:
            persist(record_path, doc)
            try:
                for index, (path, change) in enumerate(self.changes.items()):
                    if isinstance(change["new"], bytes) and path.parent.is_dir():
                        temps[path] = stage(
                            path, change["new"], change["mode"], temporary=prepared_path(path, cid, index)
                        )
                for index, (path, change) in enumerate(self.changes.items()):
                    ctx.tick()
                    ctx.authorize(path, write=True)
                    entry = doc["entries"][index]
                    data = change["new"]
                    if isinstance(data, bytes) and path not in temps:
                        temps[path] = stage(
                            path, data, change["mode"], temporary=prepared_path(path, cid, index)
                        )
                    if path in temps:
                        entry["staged"] = journal_stamp(ctx, temps[path])
                        entry["attributes"] = attributes(temps[path])
                    if path in self.sources:
                        source = ctx.resolve(self.sources[path], links=False)
                        if source.is_file() and source in self.guards:
                            ctx.recheck({source: self.guards[source]})
                    if change["old"] is DIRECTORY:
                        # Prior child removals legitimately change this timestamp.
                        if not stamp(path) or stamp(path)[:2] != self.guards[path][:2]:
                            raise Fault("stale_revision", path=ctx.display(path))
                    else:
                        ctx.recheck({path: self.guards[path]})
                    entry["state"] = "publishing"
                    progress(log, index, entry)
                    try:
                        if data is DIRECTORY:
                            path.mkdir(mode=change["mode"])
                        elif data is None:
                            path.rmdir() if change["old"] is DIRECTORY else path.unlink()
                        elif change["old"] is None:
                            publish_new(temps[path], path)
                        else:
                            ctx.recheck({path: self.guards[path]})
                            os.replace(temps[path], path)
                    except (FileExistsError, Fault):
                        entry["state"] = "unchanged"
                        raise
                    entry["state"] = "committed"
                    entry["revision"] = journal_stamp(ctx, path)
                    syncdir(path.parent)
                    progress(log, index, entry)
                doc["state"] = "committed"
                persist(record_path, doc)
            except (Exception, KeyboardInterrupt) as error:
                log.close()
                if not recover(ctx, doc):
                    raise Fault("recovery_required", change=cid, status="partial") from error
                if isinstance(error, Fault):
                    error.fields.update(change=cid, rolled_back=True)
                    raise
                if isinstance(error, FileExistsError):
                    raise Fault("already_exists", change=cid, rolled_back=True) from error
                raise Fault("publish_failed", change=cid, rolled_back=True) from error
        # The terminal record already owns the outcome. Cleanup failure cannot
        # turn a committed change into a request the caller should repeat.
        with contextlib.suppress(OSError):
            marker.unlink(missing_ok=True)
            syncdir(ctx.state)
        rows = doc["paths"]
        for path, row in zip(self.changes, rows):
            row["revision"] = revision(stamp(path))
        ctx.versions.clear()
        return result(rows, "committed", change=cid, changed=len(rows), reversible=True)


def control(ctx, name, a):
    key = a.get("target")
    if name in ("show changes in plan", "apply plan", "discard plan"):
        plan = ctx.plans.get(key)
        if not plan:
            raise Fault("plan_not_found")
        if name == "show changes in plan":
            return result(list(plan.describe(True)), "preview", plan=key, digest=plan.digest)
        del ctx.plans[key]
        if name != "apply plan":
            return result(code="discarded")
        receipt = plan.apply()
        if hasattr(plan, "rubbish"):
            receipt.data["rubbish"] = plan.rubbish
            ctx.deleted = [r["id"] for r in plan.rubbish]
        return receipt
    if name == "show change":
        return result([public(read_record(ctx, key))])
    if name == "list changes":
        root = ctx.resolve(a["path"]) if "path" in a else None
        return result(
            [
                public(doc)
                for doc in list_records(ctx)
                if (not a.get("yesterday") or doc["time"] > time.time() - 86400)
                and (not root or any(inside(ctx.resolve(p["path"]), root) for p in doc["paths"]))
            ]
        )
    if name == "recover changes":
        with locked(ctx):
            rows = []
            for doc in list_records(ctx):
                if doc["state"] in ("pending", "recovery_required"):
                    recover(ctx, doc)
                    rows.append(public(doc))
            ok = all(v["state"] == "rolled_back" for v in rows)
            return result(rows, "recovered" if ok else "recovery_required", status="ok" if ok else "partial")
    if name == "undo change":
        doc = read_record(ctx, key)
        if doc["state"] != "committed":
            raise Fault("cannot_undo")
        boot = boot_id(ctx)
        after_boot = boot and doc.get("boot") and boot != doc["boot"]
        tx = Change(ctx, "undo change")
        for entry in reversed(doc["entries"]):
            path = ctx.resolve(entry["path"], write=True, links=False)
            if entry.get("drive") != drive_id(ctx, path):
                raise Fault("drive_changed", status="denied")
            actual = snapshot(ctx, path)
            if fingerprint(actual) != entry["after"] or (
                actual is not DIRECTORY
                and not revision_matches(path, entry, journal_stamp(ctx, path) or (), after_boot)
            ):
                raise Fault("stale_revision", path=entry["path"])
            old = entry["before"]
            data = (
                None
                if old is None
                else DIRECTORY
                if old == "tier"
                else base64.b64decode(entry["original"], validate=True)
            )
            if fingerprint(data) != old:
                raise Fault("invalid_journal")
            tx.put(path, data, replace=True, mode=entry["mode"])
        return tx.finish()
    raise Fault("unknown_directive")
