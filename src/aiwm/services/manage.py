"""User-initiated project & conversation management (all changes audited)."""
from __future__ import annotations

import os
import sqlite3
import subprocess
import uuid

from ..adapters.claude.launch import claude_new_argv
from ..domain.states import ProcessState, Provenance
from ..paths import normalize_path
from ..persistence.db import audit, tx, utc_now

PROJECT_FLAGS = ("favorite", "archived", "auto_restore", "monitoring", "privacy_mode")
CATEGORIES = ("professional", "personal", "research", "trading", "other")


class ManageError(ValueError):
    """Invalid management request."""


def git_root(path: str) -> str | None:
    """Repository root of ``path`` (read-only ``git rev-parse``), or None."""
    try:
        cp = subprocess.run(["git", "-C", path, "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=5,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return None
    return os.path.normpath(cp.stdout.strip()) if cp.returncode == 0 and cp.stdout.strip() else None


def add_project(conn: sqlite3.Connection, path: str, name: str | None = None, category: str | None = None) -> int:
    """Register a directory as a project (provenance=user, so sessions in subfolders join it).
    Existing auto-discovered project at the same path is promoted, not duplicated."""
    if not os.path.isdir(path):
        raise ManageError(f"not a directory: {path}")
    if category is not None and category not in CATEGORIES:
        raise ManageError(f"category must be one of {CATEGORIES}")
    norm, now = normalize_path(path), utc_now()
    root = git_root(path)
    with tx(conn):
        row = conn.execute("SELECT id, provenance FROM projects WHERE norm_path=?", (norm,)).fetchone()
        if row is not None:
            conn.execute("UPDATE projects SET provenance=?, git_root=COALESCE(?, git_root), category=COALESCE(?, category), archived=0, name=COALESCE(?, name) WHERE id=?",
                         (Provenance.USER, root, category, name, row["id"]))
            audit(conn, "project", row["id"], "provenance", row["provenance"], Provenance.USER, "registered by user", Provenance.USER)
            return int(row["id"])
        cur = conn.execute("INSERT INTO projects(name, path, norm_path, git_root, category, created_at, provenance) VALUES (?,?,?,?,?,?,?)",
                           (name or os.path.basename(os.path.normpath(path)) or path, os.path.normpath(path), norm, root, category, now, Provenance.USER))
        audit(conn, "project", cur.lastrowid, "created", None, path, "registered by user", Provenance.USER)
        return int(cur.lastrowid)


def set_project_flag(conn: sqlite3.Connection, project_id: int, flag: str, value: bool) -> None:
    if flag not in PROJECT_FLAGS:
        raise ManageError(f"unknown project flag {flag!r}")
    with tx(conn):
        old = conn.execute(f"SELECT {flag} FROM projects WHERE id=?", (project_id,)).fetchone()
        if old is None:
            raise ManageError("no such project")
        conn.execute(f"UPDATE projects SET {flag}=? WHERE id=?", (int(value), project_id))
        audit(conn, "project", project_id, flag, old[0], int(value), "changed by user", Provenance.USER)


def set_project_category(conn: sqlite3.Connection, project_id: int, category: str | None) -> None:
    if category is not None and category not in CATEGORIES:
        raise ManageError(f"category must be one of {CATEGORIES}")
    with tx(conn):
        old = conn.execute("SELECT category FROM projects WHERE id=?", (project_id,)).fetchone()
        conn.execute("UPDATE projects SET category=? WHERE id=?", (category, project_id))
        audit(conn, "project", project_id, "category", old[0] if old else None, category, "changed by user", Provenance.USER)


def rename_conversation(conn: sqlite3.Connection, conversation_id: int, title: str | None) -> None:
    """Manager-side name (Claude's own /rename is not changed). Empty → revert to Claude's title."""
    t = (title or "").strip()[:120] or None
    with tx(conn):
        old = conn.execute("SELECT user_title FROM conversations WHERE id=?", (conversation_id,)).fetchone()
        conn.execute("UPDATE conversations SET user_title=? WHERE id=?", (t, conversation_id))
        audit(conn, "conversation", conversation_id, "user_title", old[0] if old else None, t, "renamed by user", Provenance.USER)


def set_conversation_archived(conn: sqlite3.Connection, conversation_id: int, archived: bool) -> None:
    with tx(conn):
        conn.execute("UPDATE conversations SET archived=? WHERE id=?", (int(archived), conversation_id))
        audit(conn, "conversation", conversation_id, "archived", None, int(archived), "changed by user", Provenance.USER)


def set_restore_pref(conn: sqlite3.Connection, conversation_id: int, pref: str) -> None:
    if pref not in ("default", "always", "never"):
        raise ManageError("restore preference must be default|always|never")
    with tx(conn):
        old = conn.execute("SELECT restore_pref FROM conversations WHERE id=?", (conversation_id,)).fetchone()
        conn.execute("UPDATE conversations SET restore_pref=? WHERE id=?", (pref, conversation_id))
        audit(conn, "conversation", conversation_id, "restore_pref", old[0] if old else None, pref, "changed by user", Provenance.USER)


def prepare_new_session(conn: sqlite3.Connection, project_id: int, claude_exe: str, name: str | None = None, instance_id: str | None = None) -> tuple[str, list[str], str]:
    """Pre-register a NEW conversation with a manager-assigned session id (so its identity is
    known before Claude starts) plus a 'starting' execution that the SessionStart hook binds.
    Returns (session_id, argv, cwd)."""
    p = conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
    if p is None:
        raise ManageError("no such project")
    if not os.path.isdir(p["path"]):
        raise ManageError(f"project directory unavailable: {p['path']}")
    sid = str(uuid.uuid4())
    argv, sid = claude_new_argv(claude_exe, sid, name)
    now = utc_now()
    with tx(conn):
        cur = conn.execute("INSERT INTO conversations(session_id, project_id, original_cwd, current_cwd, user_title, created_at, last_activity_at, activity, provenance) VALUES (?,?,?,?,?,?,?,?,?)",
                           (sid, project_id, p["path"], p["path"], name, now, now, "unknown", Provenance.LAUNCHER))
        conn.execute("INSERT INTO executions(conversation_id, app_instance_id, launch_method, process_state, started_at, provenance) VALUES (?,?,?,?,?,?)",
                     (cur.lastrowid, instance_id, "manager", ProcessState.STARTING, now, Provenance.LAUNCHER))
        audit(conn, "conversation", cur.lastrowid, "created", None, sid, "new session from manager", Provenance.USER)
    return sid, argv, p["path"]
