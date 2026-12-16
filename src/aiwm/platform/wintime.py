"""Win32 process identity helpers (stdlib ctypes only — safe to import from the hook collector).

A process is identified by (pid, creation FILETIME). FILETIME = 100-ns intervals since
1601-01-01 UTC; it is the same unit Claude Code stores as ``procStart`` in its session
registry, so values are directly comparable.
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259

if sys.platform == "win32":
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    _k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.GetTickCount64.restype = ctypes.c_ulonglong


def process_create_time(pid: int) -> int | None:
    """Return the creation FILETIME of a *running* process, or None if it is not running.

    Args:
        pid: operating-system process id.
    Returns:
        Creation time as int FILETIME, or None when the process does not exist, has exited
        (even if a handle keeps its object alive), or cannot be queried.
    """
    if sys.platform != "win32" or pid <= 0:
        return None
    h = _k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return None
    try:
        code = wintypes.DWORD()
        if not _k32.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != _STILL_ACTIVE:
            return None
        c, e, k, u = (wintypes.FILETIME() for _ in range(4))
        if not _k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u)):
            return None
        return (c.dwHighDateTime << 32) | c.dwLowDateTime
    finally:
        _k32.CloseHandle(h)


def is_same_process_alive(pid: int, create_time: int | None) -> bool:
    """True only if ``pid`` is running AND its creation time equals ``create_time`` (defeats PID reuse)."""
    if create_time is None:
        return False
    return process_create_time(pid) == create_time


def boot_time_ms() -> int:
    """Approximate boot time (epoch ms) from GetTickCount64, rounded to 10 s.

    Corroborating evidence only: with Windows Fast Startup a user "shutdown" hibernates the
    kernel and does not reset the tick count.
    """
    import time
    now_ms = int(time.time() * 1000)
    if sys.platform != "win32":
        return 0
    return round((now_ms - int(_k32.GetTickCount64())) / 10_000) * 10_000
