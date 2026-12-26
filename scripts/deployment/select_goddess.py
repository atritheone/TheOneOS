"""Select an installed local GODDESS package by manifest hash or disable it."""
import argparse
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'source/build software'))
from GODDESS import native


def replace_pin(path, digest):
    if not native.HEX.fullmatch(digest):
        raise ValueError('Expected a SHA-256 manifest identity')
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        pending = Path(tmp.name)
        tmp.write((digest + '\n').encode('ascii'))
        tmp.flush()
        os.fchmod(tmp.fileno(), 0o644)
        os.fsync(tmp.fileno())
    try:
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


def select_release(pin, packages, target):
    native.protected(pin.parent)
    if target == 'disable':
        pin.unlink(missing_ok=True)
    else:
        if not native.HEX.fullmatch(target):
            raise ValueError('Specify the installed manifest digest or disable')
        native.verify(packages / target, target)
        replace_pin(pin, target)
    parent = os.open(pin.parent, os.O_DIRECTORY)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', help='manifest SHA-256, previous SHA-256 to roll back, or disable')
    args = parser.parse_args()
    if sys.platform != 'linux' or os.geteuid() != 0 or not sys.flags.isolated:
        parser.error('Use an isolated interpreter from a trusted administrator installation on T1OS.')
    select_release(native.PIN, native.ROOT, args.target)
