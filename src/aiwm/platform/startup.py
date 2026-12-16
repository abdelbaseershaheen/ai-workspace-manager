"""Optional, per-user, reversible 'start with Windows' registration (HKCU Run key; no admin).

Chosen over Task Scheduler: an ON LOGON scheduled task generally needs elevation, while the
HKCU Run key is user-scoped, documented, and removed by deleting one value.
"""
from __future__ import annotations

import sys
import winreg
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "AIWorkspaceManager"


def launch_command(src_dir: Path | None = None) -> str:
    """Command line that starts the tray app minimized, without a console window.

    The packaged exe is windowed and starts the UI itself, so it only needs ``--minimized``.
    """
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --minimized'
    src = src_dir or Path(__file__).resolve().parents[2]
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe") if exe.with_name("pythonw.exe").exists() else exe
    code = f"import sys; sys.path.insert(0, {str(src)!r}); from aiwm.cli import main; main(['ui', '--minimized'])"
    return f'"{pyw}" -c "{code}"'


def status() -> str | None:
    """Registered command, or None."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return str(winreg.QueryValueEx(k, VALUE)[0])
    except FileNotFoundError:
        return None


def enable() -> str:
    cmd = launch_command()
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        winreg.SetValueEx(k, VALUE, 0, winreg.REG_SZ, cmd)
    return cmd


def disable() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, VALUE)
        return True
    except FileNotFoundError:
        return False
