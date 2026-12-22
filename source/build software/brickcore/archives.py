"""In-memory, size-bounded local TAR and ZIP. Never invoke external archivers."""

import io
import tarfile
import zipfile
from pathlib import Path

from .archivepaths import Members
from .context import LIMITS, Fault, digest, inside, result
from .files import walk
from .journal import DIRECTORY, Change


def members():
    return Members(LIMITS["changes"] - 1, LIMITS["file"], LIMITS["output"], 200)


def extension(path):
    ext = path.suffix.casefold()
    if ext not in (".zip", ".tar"):
        raise Fault("invalid_format", "Choose a .zip or .tar archive.")
    return ext


def pack(ctx, source, destination, a):
    output = io.BytesIO()
    if inside(destination, source):
        raise Fault("invalid_destination")
    files = walk(ctx, source, a, recursive=True) if source.is_dir() else [(source, "file", 0, None)]
    zip_format = extension(destination) == ".zip"
    check = members()
    with (
        zipfile.ZipFile(output, "w")
        if zip_format
        else tarfile.open(fileobj=output, mode="w", format=tarfile.PAX_FORMAT)
    ) as archive:
        for path, kind, _, _ in files:
            if kind not in ("tier", "file"):
                raise Fault("unsupported_file")
            name = path.relative_to(source).as_posix() if path != source else path.name
            data = b"" if kind == "tier" else ctx.read(path)
            check.add(name, kind == "tier", len(data))
            if zip_format:
                item = zipfile.ZipInfo(name + ("/" if kind == "tier" else ""))
                item.external_attr = (0o40700 if kind == "tier" else 0o100600) << 16
                item.compress_type = zipfile.ZIP_STORED
                archive.writestr(item, data)
            else:
                item = tarfile.TarInfo(name)
                item.type = tarfile.DIRTYPE if kind == "tier" else tarfile.REGTYPE
                item.mode = 0o700 if kind == "tier" else 0o600
                item.size = len(data)
                archive.addfile(item, io.BytesIO(data))
            if output.tell() > LIMITS["file"]:
                raise Fault("file_too_large")
    return output.getvalue()


def contents(ctx, path):
    raw = ctx.read(path)
    stream = io.BytesIO(raw)
    check = members()
    if extension(path) == ".zip":
        with zipfile.ZipFile(stream, "r") as archive:
            infos = [(check.zip(entry), entry) for entry in archive.infolist()]
            for name, entry in infos:
                ctx.tick(entry.file_size)
                yield name, DIRECTORY if entry.is_dir() else archive.read(entry)
    else:
        with tarfile.open(fileobj=stream, mode="r:") as archive:
            for entry in archive:
                if entry.type not in (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.DIRTYPE) or entry.sparse:
                    raise ValueError("unsupported archive member")
                name = check.add(entry.name, entry.isdir(), entry.size)
                ctx.tick(entry.size)
                if entry.isdir():
                    yield name, DIRECTORY
                else:
                    with archive.extractfile(entry) as source:
                        data = source.read(entry.size + 1)
                    if len(data) != entry.size:
                        raise ValueError("incomplete archive member")
                    yield name, data


def perform(ctx, name, a, incoming):
    try:
        source = ctx.resolve(a.get("source", a.get("path")))
        tx = Change(ctx, name)
        if name == "pack":
            dest = ctx.resolve(a["destination"], write=True)
            tx.put(dest, pack(ctx, source, dest, a), source=source)
            return tx.finish(a.get("preview"))
        entries = list(contents(ctx, source))
        rows = [
            {
                "path": path,
                "kind": "tier" if data is DIRECTORY else "file",
                "size": 0 if data is DIRECTORY else len(data),
                "sha256": None if data is DIRECTORY else digest(data),
            }
            for path, data in entries
        ]
        if name != "unpack":
            return result(rows, "verified", unpacked_bytes=sum(r["size"] for r in rows))
        dest = ctx.resolve(a["destination"], write=True)
        tx.put(dest, DIRECTORY)
        directories = set()
        for key, data in entries:
            rel = Path(key)
            if rel.is_absolute() or not inside(dest / rel, dest):
                raise Fault("invalid_archive_path")
            directories.update(p for p in rel.parents if p != Path("."))
            if data is DIRECTORY:
                directories.add(rel)
        for folder in sorted(directories, key=lambda d: (len(d.parts), str(d))):
            tx.put(dest / folder, DIRECTORY)
        for key, data in entries:
            if data is not DIRECTORY:
                tx.put(dest / key, data, source=source)
        return tx.finish(a.get("preview"))
    except (tarfile.TarError, zipfile.BadZipFile, ValueError, NotImplementedError, EOFError) as error:
        raise Fault("invalid_archive", str(error)) from None
