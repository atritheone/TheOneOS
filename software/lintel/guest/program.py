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


def program_allowed(path):
    if str(path).startswith("/.ephemeral/volumes/"):
        return True
    return len(path.parts) > 1 and path.parts[1].casefold() not in {
        ".ephemeral",
        ".rubbish",
        ".remainder",
        "dev",
        "etc",
        "the one",
        "boot",
    }


if __name__ == "__main__":
    sys.argv.pop(0)
    if sys.argv[0] == "--transcript":
        fd = int(sys.argv[1])
        del sys.argv[:2]
        os.set_inheritable(fd, False)
        sys.stdout = Transcript(sys.stdout, fd)
        sys.stderr = Transcript(sys.stderr, fd)
    sys.stdin.reconfigure(newline=None)
    path = Path(sys.argv[0])
    if (
        os.getuid() != 1000
        or not path.is_absolute()
        or path.resolve(strict=True) != path
        or path.suffix.lower() != ".py"
        or not path.is_file()
        or not program_allowed(path)
    ):
        raise SystemExit("Lintel needs an ordinary Python file in a user tier.")
    sys.path.insert(0, str(path.parent))
    sys.path.extend(["/the one/catalogue/image", "/.ephemeral/lintel/python/site-packages"])
    runpy.run_path(str(path), run_name="__main__")
