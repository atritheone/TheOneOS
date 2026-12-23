"""Run an explicitly selected Python program as the ordinary Lintel user."""

import os
import runpy
import sys
from pathlib import Path


class Transcript:
    """Mirror program writes while retaining the original terminal handles."""

    def __init__(self, stream, fd):
        self.stream, self.fd = stream, fd
        if hasattr(stream, "buffer"):
            self.buffer = Transcript(stream.buffer, fd)

    def __getattr__(self, key):
        return getattr(self.stream, key)

    def write(self, data):
        written = self.stream.write(data)
        if written and self.fd is not None:
            part = data[:written]
            view = memoryview(part.encode("utf8", "replace") if isinstance(part, str) else part)
            try:
                while view:
                    view = view[os.write(self.fd, view) :]
            except OSError:
                self.fd = None
        return written

    def writelines(self, lines):
        for line in lines:
            self.write(line)


sys.argv.pop(0)
path = Path(sys.argv[0])
work = Path.cwd().parent
os.environ.update(TMP=str(work), TEMP=str(work))
sys.path.extend([str(Path(__file__).parent / "packages"), str(work / "packages"), str(path.parent)])
for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(encoding="utf-8", newline="\n")
if sys.stdout.isatty():
    fd = os.open(work / "transcript", os.O_WRONLY | os.O_BINARY | os.O_CREAT | os.O_EXCL)
    sys.stdout = Transcript(sys.stdout, fd)
    sys.stderr = Transcript(sys.stderr, fd)
runpy.run_path(str(path), run_name="__main__")
