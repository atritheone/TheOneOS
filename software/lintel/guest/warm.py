"""Fork fresh one-command engines from a single-threaded, preloaded guest."""

import json
import os
import struct
import sys
import tempfile
import traceback

from brick.brick import Fault
from bridge import MAX, Channel


def worker(run, drives, language):
    # Keep all control handles non-inheritable. Jobs receive only the private
    # output files and /dev/null, never the Windows request stream.
    src = os.fdopen(os.dup(0), "rb", buffering=0)
    dst = os.fdopen(os.dup(1), "wb", buffering=0)
    with open("/dev/null", "rb") as null:
        os.dup2(null.fileno(), 0)
    while header := src.read(4):
        n = int.from_bytes(header, "little")
        if len(header) != 4 or not 0 < n <= 128 * 1024:
            return 125
        data = bytearray()
        while len(data) < n:
            block = src.read(n - len(data))
            if not block:
                return 125
            data.extend(block)
        current, args = json.loads(data)
        with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
            os.dup2(output.fileno(), 1)
            os.dup2(errors.fileno(), 2)
            pid = os.fork()
            if not pid:
                status = 125
                try:
                    channel = Channel(
                        pipes=(
                            os.fdopen(os.dup(src.fileno()), "rb"),
                            os.fdopen(os.dup(dst.fileno()), "wb"),
                        )
                    )
                    status = run(drives, current, args, channel, language)
                except (Fault, OSError, ValueError) as exc:
                    print("lintel:", exc, file=sys.stderr)
                except Exception:  # noqa: BLE001 - isolate one failed guest
                    traceback.print_exc()
                finally:
                    sys.stdout.flush()
                    sys.stderr.flush()
                    os._exit(status or 0)
            _, status = os.waitpid(pid, 0)
            output.seek(0)
            errors.seek(0)
            data = json.dumps(
                [
                    1,
                    0,
                    "complete",
                    [
                        os.waitstatus_to_exitcode(status),
                        output.read(MAX).decode(errors="replace"),
                        errors.read(65536).decode(errors="replace"),
                    ],
                ],
                ensure_ascii=False,
            ).encode()
            if len(data) > MAX:
                data = b'[1,0,"complete",[125,"","Result too large. Use a session."]]'
            view = memoryview(struct.pack("<I", len(data)) + data)
            while view:
                view = view[dst.write(view) :]
    return 0
