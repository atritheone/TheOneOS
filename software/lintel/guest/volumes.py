"""Project Windows volumes into the numbered tiers used by Brick."""

import ctypes
import errno
import fcntl
import os
import re
import stat
from pathlib import Path, PureWindowsPath

from brick.brick import Context, Fault, inside, stamp
from program import program_allowed

BASE = Path("/.ephemeral/volumes")
DATA = Path("/.ephemeral/lintel")
MARKER = "the one/settings/hardware-root.marker"
PROTECTED = {".ephemeral", ".remainder", ".rubbish", "boot", "the one"}
INTERNAL = {"dev", "etc", ".ephemeral"}
UNSAFE = re.compile(
    r'[\x00-\x1f\\:<>|"*?]|[. ]$|^(?:CON|AUX|PRN|NUL|COM[1-9]|LPT[1-9])(?:\.|$)', re.IGNORECASE
)
DRIVE = re.compile(r"([A-Z])([WTD])([RF])([RWO])([A-Fa-f0-9-]{36})")


def parse(argv):
    """The launcher records a volume GUID, never a caller-supplied Linux path."""
    drives = {}
    letters = set()
    index, extra = 0, 3
    while index < len(argv) and argv[index] != "--":
        match = DRIVE.fullmatch(argv[index])
        if not match or index + 2 >= len(argv):
            raise ValueError("Invalid Windows volume information")
        letter, role, media, access, guid = match.groups()
        number = {"T": 1, "W": 2, "D": extra}[role]
        if number in drives or letter in letters:
            raise ValueError("Ambiguous drive map")
        extra += role == "D"
        root = BASE / guid
        if not root.is_dir() or root.stat().st_dev == BASE.stat().st_dev:
            raise ValueError("Volume unavailable " + letter)
        label, fs = argv[index + 1 : index + 3]
        if role == "T":
            marker = root / MARKER
            if (
                not label.upper().startswith("T1OS")
                or not marker.is_file()
                or marker.is_symlink()
                or marker.stat().st_size > 64
                or marker.read_bytes().strip() != b"T1OS hardware root filesystem"
            ):
                raise ValueError("The volume containing The One OS changed during launch")
        drives[number] = {
            "root": root,
            "letter": letter,
            "uuid": guid,
            "label": label or letter + ":",
            "read_only": access == "R",
            "overlay": access == "O",
            "removable": media == "R",
            "filesystem": fs,
        }
        letters.add(letter)
        index += 3
    if 2 not in drives or index + 1 >= len(argv):
        raise ValueError("Missing Windows system volume")
    drives.setdefault(
        1,
        {
            "root": Path("/"),
            "letter": None,
            "uuid": "local",
            "label": "The One OS (local)",
            "read_only": False,
            "removable": False,
            "filesystem": "ext4",
        },
    )
    return dict(sorted(drives.items())), argv[index + 1], argv[index + 2 :]


def prepare_user_tiers(drive, data):
    """Give imported folders writable metadata in the local upper layer once."""
    if not drive.get("overlay"):
        return
    marker = data / "user-tiers.ready"
    if marker.exists():
        return
    root = drive["root"]
    # Require a real kernel overlay; never chmod a Windows or removable drive.
    mounts = Path("/the one/drivers/processes/self/mountinfo").read_text()
    if not any(line.split()[4] == str(root) and " - overlay " in line for line in mounts.splitlines()):
        raise ValueError("The One OS local layer is unavailable")
    with (data / "user-tiers.lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if marker.exists():
            return
        device = root.stat().st_dev
        seen = 0
        for tier in ("master", "software"):
            for _, dirs, _, fd in os.fwalk(root / tier, follow_symlinks=False):
                info = os.fstat(fd)
                if info.st_dev != device or info.st_uid != os.getuid():
                    dirs.clear()
                    continue
                if not info.st_mode & stat.S_IWUSR:
                    os.fchmod(fd, (info.st_mode & 0o777) | stat.S_IWUSR)
                seen += 1
                if seen >= 4096:
                    break
        marker.touch()


def translate(drives, name):
    """Accept a Windows absolute directory on the launcher boundary only."""
    if re.match(r"^[A-Za-z]:[\\/]", name):
        path = PureWindowsPath(name)
        letter = path.drive[0].upper()
        for number, volume in drives.items():
            if volume["letter"] == letter:
                return f"{number}/" + "/".join(path.parts[1:])
        raise Fault("drive_unavailable", f"{letter}: is not mounted in this session")
    if name.startswith("\\\\"):
        raise Fault("drive_unavailable", "Use a local drive or a numbered tier")
    return name


# openat2 on the x86-64 WSL kernel checks all path components in one
# lookup. A Python realpath walk costs one DrvFs round trip per ancestor.
LIBC = ctypes.CDLL(None, use_errno=True)
SYS_OPENAT2 = 437
AT_FDCWD = -100
RESOLVE_NO_SYMLINKS = 4
OPEN_HOW = (ctypes.c_uint64 * 3)(os.O_PATH | os.O_CLOEXEC, 0, RESOLVE_NO_SYMLINKS)


READ_HOW = (ctypes.c_uint64 * 3)(os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK, 0, RESOLVE_NO_SYMLINKS)


def checked_stat(path):
    fd = LIBC.syscall(
        SYS_OPENAT2, AT_FDCWD, os.fsencode(path), ctypes.byref(OPEN_HOW), ctypes.sizeof(OPEN_HOW)
    )
    if fd == -1:
        code = ctypes.get_errno()
        if code == errno.ENOSYS:
            if path.resolve(strict=False) == path:
                return path.lstat()
            code = errno.ELOOP
        if code == errno.ELOOP:
            raise Fault("link_target_required", status="denied")
        raise OSError(code, os.strerror(code), os.fspath(path))
    try:
        return os.fstat(fd)
    finally:
        os.close(fd)


class LintelContext(Context):
    # The Windows mounts and the private rubbish tier use different filesystems.
    # Both the destination copy and source removal go in one change journal.
    cross_drive_moves = True
    program_allowed = staticmethod(program_allowed)

    def __init__(self, *, host, language, root=None, gui=False):
        self.rubbish_root = Path(host.data) / ".rubbish"
        self.measure_io = bool(getattr(host, "windows", None) and host.windows.features.get("measure"))
        self.adapter = host
        self.network = host
        super().__init__(root=host.data, host=host, language=language, gui=gui)
        self.cwd = self.drives[1]
        self.legacy = lambda name, args: host.service(self, name, args)

    def identity(self):
        # The Windows account owns the distribution. Do not impersonate a
        # login from the removable system or read its credentials.
        return ("lintel", (os.geteuid(), stamp("/etc/passwd")) if os.geteuid() == 1000 else None)

    def drive(self, path):
        target = path if isinstance(path, Path) else Path(path)
        parts = target.parts
        if parts[: len(self.rubbish_root.parts)] == self.rubbish_root.parts:
            return 1
        for number in self.drive_order:
            root = self.drives[number].parts
            if parts[: len(root)] == root:
                return number
        raise Fault("outside_drive", status="denied")

    def check_components(self, target):
        # openat2 checks all components in a single lookup. A missing suffix
        # is expected while constructing new tiers and archive members.
        try:
            checked_stat(target)
        except FileNotFoundError:
            pass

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
        # The mounted Windows volumes pay for each read across the WSL boundary.
        return self.open_checked_file if self.drive(root) != 1 else None

    @staticmethod
    def open_checked_file(path):
        fd = LIBC.syscall(
            SYS_OPENAT2, AT_FDCWD, os.fsencode(path), ctypes.byref(READ_HOW), ctypes.sizeof(READ_HOW)
        )
        if fd >= 0:
            return fd
        code = ctypes.get_errno()
        if code == errno.ENOSYS:
            checked_stat(path)
            return os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        if code == errno.ELOOP:
            raise Fault("link_target_required", status="denied")
        raise OSError(code, os.strerror(code), os.fspath(path))

    def journal_device(self, path):
        # st_dev is assigned per mount namespace. Windows volume GUIDs survive
        # a fresh launch. Including the storage mode keeps a local edit from
        # being replayed against the underlying USB after its ACLs change.
        if inside(path, self.root / ".rubbish"):
            return "rubbish/" + self.host.DRIVES[1]["uuid"]
        info = self.host.DRIVES[self.drive(path)]
        return ("overlay/" if info.get("overlay") else "volume/") + info["uuid"]

    def display(self, path=None):
        target = Path(path) if path is not None else self.cwd
        if inside(target, self.rubbish_root):
            return "1/" + target.relative_to(self.root).as_posix()
        number = self.drive(target)
        return str(number) + "/" + "/".join(target.parts[len(self.drives[number].parts) :])

    def resolve(self, name, *, write=False, links=True):
        # Only the trusted undo/recovery path resolves internal recycle entries.
        if not links and isinstance(name, str) and name.startswith("1/.rubbish/"):
            target = self.root / name[2:]
            return self.authorize(target, write=write)
        if isinstance(name, str):
            match = re.match(r"^([0-9]+)/", name)
            number = int(match[1]) if match else self.drive(self.cwd)
            if number == 1 and any(part.casefold() == ".ephemeral" for part in name.split("/")):
                raise Fault("protected_target", status="denied")
            if self.drives.get(number) != Path("/") and any(
                UNSAFE.search(part) for part in name.split("/") if part not in ("", ".", "..")
            ):
                raise Fault("invalid_windows_path")
        return super().resolve(name, write=write, links=links)

    def omit_entry(self, root, entry):
        name = entry.name
        if entry.is_symlink():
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
        if inside(target, self.rubbish_root):
            if ".." in target.parts or target.resolve(strict=False) != target:
                raise Fault("protected_target", status="denied")
            return 1
        number = super()._scope(target, write)
        root = self.drives[number]
        parts = target.parts[len(root.parts) :]
        first = parts[0].casefold() if parts else ""
        if number == 1:
            if first in INTERNAL | {".rubbish"} or write and first in PROTECTED:
                raise Fault("protected_target", status="denied")
            if (
                root == Path("/")
                and len(parts) >= 3
                and parts[:2] == ("the one", "drivers")
                and parts[2] in ("state", "processes", "nodes")
            ):
                raise Fault("protected_target", status="denied")
        if root.parts != ("/",):
            if any(UNSAFE.search(part) for part in parts):
                raise Fault("invalid_windows_path")
            if first in ("system volume information", "$recycle.bin"):
                raise Fault("protected_target", status="denied")
        # DrvFs can expose junctions as links. Never follow an intermediate
        # link even on a read. Array's own link format is resolved separately.
        if not write and not metadata and not hasattr(self, "workspace"):
            try:
                checked_stat(target)
            except FileNotFoundError:
                pass
        return number

    def authorize(self, target, write=False):
        target = Path(target)
        if self.drive(target) == 1:
            return super().authorize(target, write)
        # _scope already performs a no-symlink openat2 lookup for every
        # component on Windows. Avoid repeating lstat and arch.check on it.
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

    def can_stage(self, path):
        channel = getattr(self.host, "windows", None)
        return bool(channel and channel.features["staging"] and self.drive(path) in channel.features["drives"])

    def prepare_windows_tree(self, root, temp, changes):
        import base64
        rows = []
        for path, change in changes.items():
            self.authorize(path, write=True)
            if path == root:
                continue
            scratch = temp / path.relative_to(root)
            self.authorize(scratch, write=True)
            data = change["new"]
            rows.append([self.display(scratch), base64.b64encode(data).decode()
                         if isinstance(data, bytes) else None, change["after"]])
        self.host.windows.call("prepare_tree", target=self.display(root), scratch=self.display(temp), entries=rows)

    def publish_windows_tree(self, root, temp):
        self.host.windows.call("publish_tree", target=self.display(root), scratch=self.display(temp))

    def windows_publish(self, path, temp):
        self.host.windows.call("commit_file", target=self.display(path), scratch=self.display(temp))

    def windows_stage(self, path, temp, change):
        data = change["new"]
        import base64
        import hashlib
        channel = getattr(self.host, "windows", None)
        if not self.can_stage(temp):
            return False
        self.authorize(temp, write=True)
        expected = hashlib.sha256(data).hexdigest()
        actual = channel.call("stage", target=self.display(path), scratch=self.display(temp),
                              before=change["before"], payload=base64.b64encode(data).decode())
        if actual != expected or self.metadata(temp).st_size != len(data):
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
