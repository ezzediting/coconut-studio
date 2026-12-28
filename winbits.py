"""What background.pyw needs from Windows. macbits.py does the same on a Mac."""
import ctypes, subprocess, sys
from ctypes import wintypes as w

HIDDEN = {"creationflags": subprocess.CREATE_NO_WINDOW}
_mutex = _event = None

k = ctypes.WinDLL("kernel32", use_last_error=True)
k.CreateMutexW.restype = k.CreateEventW.restype = k.CreateToolhelp32Snapshot.restype = w.HANDLE
k.CreateMutexW.argtypes = [w.LPVOID, w.BOOL, w.LPCWSTR]; k.CreateEventW.argtypes = [w.LPVOID, w.BOOL, w.BOOL, w.LPCWSTR]
k.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]; k.CloseHandle.argtypes = k.SetEvent.argtypes = [w.HANDLE]
k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]


class Entry(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD), ("heap", ctypes.c_size_t), ("module", w.DWORD), ("threads", w.DWORD),
                ("parent", w.DWORD), ("priority", w.LONG), ("flags", w.DWORD), ("name", w.WCHAR * 260)]


k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(Entry)]


def premiere(name):
    """Is Premiere open?"""
    snap = k.CreateToolhelp32Snapshot(2, 0)
    if snap in (None, w.HANDLE(-1).value): return False
    try:
        e = Entry(); e.size = ctypes.sizeof(Entry)
        more = k.Process32FirstW(snap, ctypes.byref(e))
        while more:
            if e.name.lower().startswith(name): return True
            more = k.Process32NextW(snap, ctypes.byref(e))
        return False
    finally: k.CloseHandle(snap)


def lock(port):
    """True for the only copy that runs."""
    global _mutex
    _mutex = k.CreateMutexW(None, False, f"CoconutStudioHelper{port}")
    if ctypes.get_last_error() != 183: return True
    unlock(); return False


def unlock():
    global _mutex
    if _mutex: k.CloseHandle(_mutex)
    _mutex = None


def _asked(port):
    global _event
    if not _event: _event = k.CreateEventW(None, False, False, f"CoconutStudioWanted{port}")
    return _event


def ask(port): k.SetEvent(_asked(port))


def asked(port, seconds):
    """Waits; True at once when the desktop shortcut asks for the helper."""
    return k.WaitForSingleObject(_asked(port), int(seconds * 1000)) == 0


def launch(script, *args): subprocess.Popen([sys.executable, str(script), *args], cwd=str(script.parent), **HIDDEN)


def again(script): launch(script, "--after")


def gone(helper): pass      # Windows ends what the helper had started
