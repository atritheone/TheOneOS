"""Byte range locks are released by closing the owning file."""

import ctypes as c
import msvcrt
import os
from contextlib import contextmanager

from .drives import BAD, k


class Overlapped(c.Structure):
    _fields_ = [
        ("internal", c.c_size_t),
        ("high", c.c_size_t),
        ("offset", c.c_uint64),
        ("event", c.c_void_p),
    ]


@contextmanager
def writer_scope(ctx):
    """Queue on byte zero of the same writer lock used by older installs."""
    # One outstanding operation per private handle. Waiting on the handle
    # itself is sufficient and lets the kernel select the next waiter.
    h = k.CreateFileW(str(ctx.writer_lock), 0xC0000000, 3, None, 4, 0x40000080, None)
    if h == BAD:
        raise c.WinError(c.get_last_error())
    handle = c.c_void_p(h)
    op = Overlapped()
    size = c.c_uint()
    try:
        try:
            if not k.LockFileEx(handle, 2, 0, 1, 0, c.byref(op)):
                if c.get_last_error() != 997:  # ERROR_IO_PENDING
                    raise c.WinError(c.get_last_error())
                while not k.GetOverlappedResultEx(handle, c.byref(op), c.byref(size), 20, False):
                    if c.get_last_error() != 258:  # WAIT_TIMEOUT
                        raise c.WinError(c.get_last_error())
                    ctx.tick()
        except BaseException:
            # The kernel may still own op even after a cancel request.
            k.CancelIoEx(handle, c.byref(op))
            k.GetOverlappedResult(handle, c.byref(op), c.byref(size), True)
            raise
        ctx.tick()
        yield
    finally:
        k.CloseHandle(h)


def exclusive(file):
    file.seek(0)
    msvcrt.locking(file.fileno(), msvcrt.LK_LOCK, 1)
    file.seek(0, os.SEEK_END)
