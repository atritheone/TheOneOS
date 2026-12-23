"""Length-framed, bounded private calls. No Python object deserialization."""

import json
import os
import struct
import sys
from pathlib import Path

from .drives import k

MAX = 40 * 1024 * 1024


def mapping(descriptors):
    volumes = {}
    extra = 3
    for desc, _, fs in descriptors:
        if desc[1] == "T":
            continue
        number = 2 if desc[1] == "W" else extra
        extra += desc[1] == "D"
        root = Path(desc[0] + ":\\")
        if fs.upper() == "NTFS" and k.GetDriveTypeW(str(root)) == 3:
            volumes[number] = root, desc[4:]
    return volumes


def serve(relay, descriptors, resident=None, console=False):
    import windows_brick as brick

    from . import files, providers

    volumes = mapping(descriptors)
    host = resident or providers.Host(volumes)
    host.console = console
    import secrets
    from . import ENGINE
    from . import transactions
    seq = 0
    key = None
    reservations = {}
    reserved = None
    stage_enabled = os.getenv("LINTEL_NATIVE_STAGE") == "1"
    limit = os.getenv("LINTEL_WINDOWS_ROOT")
    if limit:
        limit = Path(limit).resolve(strict=True)
        if not limit.is_dir():
            raise PermissionError("Expected a Windows directory")
    try:
        while header := relay.stdout.read(4):
            length = int.from_bytes(header, "little")
            if len(header) != 4 or not 0 < length <= MAX:
                break
            version, index, op, args = json.loads(relay.stdout.read(length))
            if resident and version == 1 and index == 0 and op == "complete":
                return args
            if version != 1 or index != seq + 1 or not isinstance(args, dict):
                break
            seq = index
            try:
                if op == "hello":
                    if seq != 1 or args.get("engine") != ENGINE:
                        raise brick.Fault("windows_version_mismatch")
                    key = secrets.token_hex(32)
                elif not key or not secrets.compare_digest(args.pop("key", ""), key):
                    raise PermissionError()
                if limit:
                    paths = [args[f] for f in ("path", "target", "scratch") if f in args]
                    paths.extend(args.get("records", {}))
                    if op == "files_batch":
                        paths.extend(r["path"] for r in args["requests"])
                    if op == "windows" and args.get("name") == "launch windows":
                        paths.append(args["args"]["path"])
                    for name in paths:
                        if not files.translate(volumes, name)[2].is_relative_to(limit):
                            raise PermissionError()
                if op == "hello":
                    value = dict(
                        protocol=1,
                        key=key,
                        readers=max(1, min(4, int(os.environ.get("LINTEL_READERS","4")))),
                        writers=os.getenv("LINTEL_WRITERS") == "parallel",
                        batch_reads=os.getenv("LINTEL_READERS") in ("2","4"),
                        routes={1: "guest storage", **{n: "native fixed NTFS" for n in volumes}},
                        worker_idle_seconds=300, worker_limit=1,
                        journal_versions=[1, 2, 3],
                        limited=bool(limit),
                        measure=os.getenv("LINTEL_MEASURE_IO") == "1",
                        guest_reads=os.getenv("LINTEL_GUEST_READS") == "1",
                        python=sys.version.split()[0],
                        drives=list(volumes),
                        staging=os.getenv("LINTEL_NATIVE_STAGE") == "1",
                        files=files.FILES,
                        remote=host.approval.get("action"),
                        git=host.git_reads,
                        tools=sorted(host.tools),
                    )
                elif op == "console_io" and console:
                    job = host.jobs[args["target"]]
                    value = job.exchange(args["data"], args["size"])
                    if value["done"]:
                        del host.jobs[job.id]
                elif op == "poll_job":
                    job = host.jobs[args["target"]]
                    value = job.report(True) if job.done.wait(0.04) else None
                elif op == "files_batch":
                    from concurrent.futures import ThreadPoolExecutor
                    requests = args["requests"]
                    if not 1 <= len(requests) <= 4:
                        raise brick.Fault("limit_exceeded")
                    def read(request):
                        try:
                            return None, files.run(volumes, request)
                        except Exception as exc:
                            error = brick.failure(exc)
                            return error.code, {"status": error.status, "message": str(exc)[:512]}
                    with ThreadPoolExecutor(max_workers=min(len(requests), 4)) as pool:
                        value = list(pool.map(read, requests))
                elif op == "files":
                    value = files.run(volumes, args)
                elif op == "prepare_tree" and stage_enabled:
                    reserved = transactions.prepare(volumes, **args)
                    value = True
                elif op == "publish_tree" and stage_enabled:
                    if not reserved or reserved[:2] != (args["target"], args["scratch"]):
                        raise PermissionError()
                    owned, reserved = reserved, None
                    value = transactions.publish(volumes, owned)
                elif op == "stage" and stage_enabled:
                    value = transactions.stage_file(volumes, reservations, **args)
                elif op == "commit_file" and stage_enabled:
                    value = transactions.commit_file(volumes, reservations, **args)
                elif op == "verify":
                    value = files.verify(volumes, args["records"])
                elif op == "windows":
                    value = host.invoke(args["name"], args["args"])
                elif op == "git":
                    value = host.repository(args)
                else:
                    raise ValueError("unsupported operation")
                data = brick.encode([1, seq, None, value])
                if len(data) > MAX:
                    raise brick.Fault("limit_exceeded")
            except Exception as exc:  # noqa: BLE001 - isolate provider faults
                outcome = brick.failure(exc)
                if os.environ.get("LINTEL_TRACE") == "1":
                    import traceback

                    traceback.print_exc()
                data = brick.encode(
                    [
                        1,
                        seq,
                        outcome.code,
                        {"status": outcome.status, "message": str(exc)[:512]},
                    ]
                )
            relay.stdin.write(struct.pack("<I", len(data)) + data)
            relay.stdin.flush()
    except (OSError, ValueError, EOFError):
        pass
    finally:
        if not resident:
            host.close()
            relay.stdin.close()
