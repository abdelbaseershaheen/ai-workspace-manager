"""Filesystem locations. Overridable for tests: AIWM_HOME, CLAUDE_CONFIG_DIR."""
from __future__ import annotations

import os
import sys
from pathlib import Path


def aiwm_home() -> Path:
    """Manager data directory (DB, spool, backups, logs). Default %LOCALAPPDATA%\\AIWorkspaceManager."""
    env = os.environ.get("AIWM_HOME")
    if env:
        return Path(env)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "AIWorkspaceManager"


def db_path() -> Path:
    return aiwm_home() / "aiwm.db"


def spool_dir() -> Path:
    return aiwm_home() / "spool"


def log_dir() -> Path:
    return aiwm_home() / "logs"


def backups_dir() -> Path:
    return aiwm_home() / "backups"


def claude_config_dir() -> Path:
    """Claude Code config dir (honours CLAUDE_CONFIG_DIR)."""
    env = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(env) if env else Path.home() / ".claude"


def normalize_path(p: str) -> str:
    """Canonical key for a directory: absolute, normalised, case-folded (Windows paths are case-insensitive)."""
    return os.path.normcase(os.path.normpath(os.path.abspath(p)))


def starter_kit_dir(configured: str = "") -> Path:
    """Golden-rules starter kit folder.

    Args:
        configured: the folder chosen in Settings ("" = automatic).
    Returns:
        In order of precedence: the AIWM_STARTER_KIT environment variable, the configured folder,
        the kit bundled in a frozen build, or the kit next to the source tree. The folder may not exist.
    """
    env = os.environ.get("AIWM_STARTER_KIT")
    if env:
        return Path(env)
    if configured.strip():
        return Path(configured.strip())
    bundle = getattr(sys, "_MEIPASS", None)  # PyInstaller one-file: data is unpacked under _MEIPASS
    if bundle:
        return Path(bundle) / "ai-agent-starter-kit"
    return Path(__file__).resolve().parents[2] / "ai-agent-starter-kit"
