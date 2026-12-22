"""Windows host-side wakeup for the test mailbox. Request and reply files are unchanged."""

import contextlib
import ctypes
import sys
from ctypes import wintypes
from pathlib import Path


@contextlib.contextmanager
def watch(folder):
    """Wait for atomic renames instead of sleeping between directory probes."""
    if sys.platform != "win32":
        raise RuntimeError("This test transport requires Windows.")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    start = kernel.FindFirstChangeNotificationW
    start.argtypes = (wintypes.LPCWSTR, wintypes.BOOL, wintypes.DWORD)
    start.restype = wintypes.HANDLE
    advance = kernel.FindNextChangeNotification
    close = kernel.FindCloseChangeNotification
    for fn in (advance, close):
        fn.argtypes = (wintypes.HANDLE,)
        fn.restype = wintypes.BOOL
    wait = kernel.WaitForSingleObject
    wait.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    wait.restype = wintypes.DWORD
    handle = start(str(Path(folder).resolve(strict=True)), False, 1)
    if handle in (None, ctypes.c_void_p(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())

    def wake():
        event = wait(handle, 25)
        if event == 0x102:
            return
        if event or not advance(handle):
            raise ctypes.WinError(ctypes.get_last_error())

    try:
        yield wake
    finally:
        close(handle)
