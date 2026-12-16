"""Single entry point for the packaged executable.

``AIWorkspaceManager.exe`` with no arguments starts the UI. Claude Code runs it with
``--collector`` as a hook: the collector then records the event and the process always exits 0,
because a hook that exits non-zero would block Claude's action. The collector is imported
only in that branch, so the UI's Qt imports never run for hook calls.
"""
from __future__ import annotations

import sys

COLLECTOR_FLAG = "--collector"
EXECUTABLE_NAME = "AIWorkspaceManager.exe"  # the name PyInstaller gives the build; hook identity depends on it


def run_collector() -> int:
    """Run one hook event through the collector. Never raises, never writes to stdout, returns 0."""
    try:
        from .collector.hook_entry import main as collect
        collect()
    except BaseException:  # the hook contract: swallow everything, exit 0
        pass
    return 0


def main(argv: list[str] | None = None) -> int:
    """Dispatch: the hook collector when ``--collector`` is given, otherwise the desktop UI."""
    argv = list(sys.argv if argv is None else argv)
    if COLLECTOR_FLAG in argv:
        return run_collector()
    from .ui.app import main as ui_main
    return ui_main(argv)
