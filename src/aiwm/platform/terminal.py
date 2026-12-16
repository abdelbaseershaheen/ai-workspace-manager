"""Spawn interactive terminals (Windows Terminal, fallback: new console window)."""
from __future__ import annotations

import shutil
import subprocess

from ..adapters.claude.launch import wt_new_tab_argv


class LaunchError(Exception):
    """The terminal could not be started."""


def launch_in_terminal(cwd: str, title: str, command: list[str], prefer: str = "wt") -> str:
    """Open ``command`` in a new terminal tab/window in ``cwd``. Returns the method used.

    The terminal process returns immediately; the caller must NOT treat its pid as Claude's.
    """
    wt = shutil.which("wt") if prefer == "wt" else None
    try:
        if wt:
            subprocess.Popen(wt_new_tab_argv(wt, cwd, title, command), cwd=cwd, close_fds=True)
            return "wt"
        subprocess.Popen(command, cwd=cwd, creationflags=subprocess.CREATE_NEW_CONSOLE, close_fds=True)
        return "console"
    except OSError as e:
        raise LaunchError(str(e)) from e
