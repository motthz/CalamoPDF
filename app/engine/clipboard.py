"""The text in the Windows clipboard: the window asks for it to paste with the right mouse
button (the page itself is not allowed to read the clipboard without asking the user)."""
import sys

CF_UNICODETEXT = 13


def text():
    """The text copied last, "" if there is none (a picture, a file) or it is in use."""
    if sys.platform != "win32":
        return ""
    import ctypes
    import time
    from ctypes import wintypes
    user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")       # (own copies: the types stay ours)
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.GetClipboardData.argtypes, user32.GetClipboardData.restype = [wintypes.UINT], wintypes.HANDLE
    kernel32.GlobalLock.argtypes, kernel32.GlobalLock.restype = [wintypes.HGLOBAL], wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    for _ in range(10):                            # another program may be holding it for a moment
        if user32.OpenClipboard(None):
            break
        time.sleep(0.02)
    else:
        return ""
    try:
        h = user32.GetClipboardData(CF_UNICODETEXT)
        p = h and kernel32.GlobalLock(h)
        if not p:
            return ""
        try:
            return ctypes.wstring_at(p)
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()
