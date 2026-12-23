"""Byte range locks are released by closing the owning file."""

import msvcrt
import os


def exclusive(file):
    file.seek(0)
    msvcrt.locking(file.fileno(), msvcrt.LK_LOCK, 1)
    file.seek(0, os.SEEK_END)
