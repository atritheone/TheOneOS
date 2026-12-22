"""Run an explicitly selected Python program as the ordinary Lintel user."""

import os
import runpy
import sys
from pathlib import Path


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
