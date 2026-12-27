"""Borrow the Windows clipboard for a moment, then put back whatever you had copied."""
import ctypes
import time
from contextlib import contextmanager
from ctypes import c_size_t, c_uint, c_void_p

TEXT = 13
PICTURE_HANDLES = (2, 3, 9, 14)  # not plain memory. Windows makes these again from the plain copy beside them
_user, _kernel = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
_user.OpenClipboard.argtypes, _user.EnumClipboardFormats.argtypes = [c_void_p], [c_uint]
_user.GetClipboardData.argtypes, _user.GetClipboardData.restype = [c_uint], c_void_p
_user.SetClipboardData.argtypes, _user.SetClipboardData.restype = [c_uint, c_void_p], c_void_p
_kernel.GlobalAlloc.argtypes, _kernel.GlobalAlloc.restype = [c_uint, c_size_t], c_void_p
_kernel.GlobalLock.argtypes, _kernel.GlobalLock.restype = [c_void_p], c_void_p
_kernel.GlobalUnlock.argtypes = [c_void_p]
_kernel.GlobalSize.argtypes, _kernel.GlobalSize.restype = [c_void_p], c_size_t


@contextmanager
def _open():
    for _ in range(20):  # another app may be using it
        if _user.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        raise OSError("The clipboard is busy")
    try:
        yield
    finally:
        _user.CloseClipboard()


def read() -> list[tuple[int, bytes]]:
    found = []
    with _open():
        kind = _user.EnumClipboardFormats(0)
        while kind:
            handle = _user.GetClipboardData(kind) if kind not in PICTURE_HANDLES else None
            place = _kernel.GlobalLock(handle) if handle else None
            if place:
                found.append((kind, ctypes.string_at(place, _kernel.GlobalSize(handle))))
                _kernel.GlobalUnlock(handle)
            kind = _user.EnumClipboardFormats(kind)
    return found


def write(contents):
    with _open():
        _user.EmptyClipboard()
        for kind, data in contents:
            handle = _kernel.GlobalAlloc(2, max(1, len(data)))
            ctypes.memmove(_kernel.GlobalLock(handle), data, len(data))
            _kernel.GlobalUnlock(handle)
            _user.SetClipboardData(kind, handle)


@contextmanager
def holding(text: str):
    before = read()
    write([(TEXT, (text + "\0").encode("utf-16-le"))])
    try:
        yield
    finally:
        write(before)
