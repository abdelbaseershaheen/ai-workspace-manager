"""Typed application settings stored in the ``settings`` table (JSON values, validated)."""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from ..persistence.db import audit, tx

DEFAULTS: dict[str, Any] = {
    "heartbeat_s": 12,
    "notify_enabled": True,
    "notify_waiting": True,      # Claude needs approval / input
    "notify_lost": True,         # session ended without a normal exit
    "notify_finished": False,    # a response finished (Stop) — off: noisy
    "startup_restore": "ask",    # off | ask | interrupted | all   (what to do after an abnormal termination)
    "confirm_restore": True,     # confirm before opening more than one tab
    "theme": "system",           # system | light | dark
    "terminal": "wt",            # wt | console
    "close_hint_shown": False,   # the "still running in the tray" notice was shown once
    "starter_kit_dir": "",       # golden-rules starter kit folder; "" = automatic (bundled or repo kit)
}
_CHOICES = {"startup_restore": {"off", "ask", "interrupted", "all"}, "theme": {"system", "light", "dark"}, "terminal": {"wt", "console"}}
_RANGES = {"heartbeat_s": (5, 300)}


class SettingsError(ValueError):
    """Invalid setting key or value."""


def validate(key: str, value: Any) -> Any:
    if key not in DEFAULTS:
        raise SettingsError(f"unknown setting {key!r}")
    d = DEFAULTS[key]
    if isinstance(d, bool):
        if not isinstance(value, bool):
            raise SettingsError(f"{key} must be true/false")
    elif isinstance(d, int):
        if isinstance(value, bool) or not isinstance(value, int):
            raise SettingsError(f"{key} must be an integer")
        lo, hi = _RANGES.get(key, (None, None))
        if lo is not None and not lo <= value <= hi:
            raise SettingsError(f"{key} must be between {lo} and {hi}")
    elif isinstance(d, str) and not isinstance(value, str):
        raise SettingsError(f"{key} must be text")
    elif key in _CHOICES and value not in _CHOICES[key]:
        raise SettingsError(f"{key} must be one of {sorted(_CHOICES[key])}")
    return value


def get(conn: sqlite3.Connection, key: str) -> Any:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    if row is None:
        return DEFAULTS[key]
    try:
        return validate(key, json.loads(row[0]))
    except (ValueError, SettingsError):
        return DEFAULTS[key]  # corrupt value: fail safe to default


def all_settings(conn: sqlite3.Connection) -> dict[str, Any]:
    return {k: get(conn, k) for k in DEFAULTS}


def set_value(conn: sqlite3.Connection, key: str, value: Any) -> None:
    validate(key, value)
    old = get(conn, key)
    if old == value:
        return
    with tx(conn):
        conn.execute("INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))
        audit(conn, "config", key, "value", json.dumps(old), json.dumps(value), "settings changed", "user")
