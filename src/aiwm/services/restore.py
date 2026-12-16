"""Plan and execute exact-conversation restoration. Never replays operations; never falls back
to a new conversation silently."""
from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass, field
from typing import Callable

from ..adapters.claude.discovery import find_transcript
from ..adapters.claude.launch import claude_resume_argv
from ..domain.states import OPEN_PROCESS_STATES, Provenance, RecoveryState, ProcessState
from ..persistence.db import audit, tx, utc_now
from ..persistence.workspace import previous_workspace_ids  # noqa: F401  (re-export)
from ..platform.gitinfo import git_branch_of


@dataclass
class RestoreItem:
    conversation_id: int
    session_id: str
    project: str
    cwd: str
    title: str
    recovery_state: str
    last_activity: str | None
    argv: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    unknown_ops: int = 0

    @property
    def ok(self) -> bool:
        return not self.problems


def interrupted_ids(conn: sqlite3.Connection) -> list[int]:
    return [r[0] for r in conn.execute("SELECT id FROM conversations WHERE recovery_state IN (?,?) AND archived=0 ORDER BY last_activity_at DESC",
                                       (RecoveryState.RECOMMENDED, RecoveryState.FAILED))]


def plan(conn: sqlite3.Connection, conversation_ids: list[int], live_session_ids: set[str], claude_exe: str | None) -> list[RestoreItem]:
    """Validate each conversation for restoration (pure check; launches nothing)."""
    items = []
    for cid in conversation_ids:
        c = conn.execute("SELECT c.*, p.name AS pname FROM conversations c JOIN projects p ON p.id=c.project_id WHERE c.id=?", (cid,)).fetchone()
        if c is None:
            continue
        cwd = c["original_cwd"]
        it = RestoreItem(cid, c["session_id"], c["pname"], cwd, c["user_title"] or c["title"] or c["pname"], c["recovery_state"], c["activity"])
        it.unknown_ops = conn.execute("SELECT COUNT(*) FROM operations WHERE conversation_id=? AND outcome='unknown' AND verification='required'", (cid,)).fetchone()[0]
        if c["restore_pref"] == "never":
            it.problems.append("excluded from restoration by preference")
        if not claude_exe:
            it.problems.append("claude executable not found")
        if not os.path.isdir(cwd):
            it.problems.append(f"project directory unavailable: {cwd}")
        if find_transcript(c["session_id"], c["transcript_path"]) is None:
            it.problems.append("transcript not found (deleted by retention or moved)")
        open_exec = conn.execute("SELECT 1 FROM executions WHERE conversation_id=? AND process_state IN (?,?,?,?) LIMIT 1",
                                 (cid, *OPEN_PROCESS_STATES)).fetchone()
        if c["session_id"] in live_session_ids or open_exec:
            it.problems.append("already running - not restoring a duplicate")
        if claude_exe and not it.problems:
            it.argv = claude_resume_argv(claude_exe, c["session_id"], name=it.title)
        items.append(it)
    return items


def _session_name(it: RestoreItem) -> str:
    """The session's own name with the project name removed from its start; id prefix if nothing is left."""
    name = (it.title or "").strip()
    if name.startswith(it.project):
        name = name[len(it.project):].lstrip(" -\u2014:")
    return name or it.session_id[:8]


def tab_titles(items: list[RestoreItem], branch_of: Callable[[str], str | None]) -> list[str]:
    """Window/tab name per item.

    Base name is the project. When one project name maps to several folders, the branch is added.
    When one project has several restored sessions, the session's name is added so each window is distinct.
    A session with no name of its own (its name is just the project) falls back to its id prefix.

    Args:
        items: Items in launch order.
        branch_of: Returns the checked-out branch for a folder, or None.

    Returns:
        One title per item, in the same order.
    """
    folders: dict[str, set[str]] = {}
    sessions: dict[str, int] = {}
    for it in items:
        folders.setdefault(it.project, set()).add(it.cwd)
        sessions[it.project] = sessions.get(it.project, 0) + 1
    titles = []
    for it in items:
        title = it.project
        if len(folders[it.project]) > 1:
            branch = branch_of(it.cwd)
            if branch:
                title = f"{it.project} ({branch})"
        if sessions[it.project] > 1:
            name = _session_name(it)
            title = f"{title} \u2014 {name}"
        titles.append(title)
    return titles


def execute(conn: sqlite3.Connection, items: list[RestoreItem], launcher: Callable[[str, str, list[str]], str], instance_id: str | None = None,
            branch_of: Callable[[str], str | None] = git_branch_of) -> list[tuple[RestoreItem, str]]:
    """Launch each valid item. Records a 'starting' execution (pid bound later by the
    SessionStart hook or discovery) and sets recovery_state=restoring. Returns (item, result)."""
    results = []
    titles = tab_titles(items, branch_of)
    for it, title in zip(items, titles):
        if not it.ok:
            results.append((it, "skipped: " + "; ".join(it.problems)))
            continue
        now = utc_now()
        with tx(conn):
            cur = conn.execute("INSERT INTO executions(conversation_id, app_instance_id, launch_method, process_state, started_at, provenance) VALUES (?,?,?,?,?,?)",
                               (it.conversation_id, instance_id, "manager", ProcessState.STARTING, now, Provenance.LAUNCHER))
            audit(conn, "execution", cur.lastrowid, "process_state", None, ProcessState.STARTING, "restore requested", Provenance.LAUNCHER)
            conn.execute("UPDATE conversations SET recovery_state=? WHERE id=?", (RecoveryState.RESTORING, it.conversation_id))
            audit(conn, "conversation", it.conversation_id, "recovery_state", it.recovery_state, RecoveryState.RESTORING, "restore requested", Provenance.USER)
        try:
            method = launcher(it.cwd, title, it.argv)
            results.append((it, f"launched via {method}"))
        except Exception as e:
            with tx(conn):
                conn.execute("UPDATE executions SET process_state=?, ended_at=?, termination_evidence=? WHERE id=?",
                             (ProcessState.MISSING, utc_now(), f"launch failed: {e}", cur.lastrowid))
                conn.execute("UPDATE conversations SET recovery_state=? WHERE id=?", (RecoveryState.FAILED, it.conversation_id))
                audit(conn, "conversation", it.conversation_id, "recovery_state", RecoveryState.RESTORING, RecoveryState.FAILED, f"launch failed: {e}", Provenance.LAUNCHER)
            results.append((it, f"FAILED: {e}"))
    return results


def dismiss(conn: sqlite3.Connection, conversation_id: int) -> None:
    """User decided no recovery is needed (conversation stays in history; audit-logged)."""
    with tx(conn):
        row = conn.execute("SELECT recovery_state FROM conversations WHERE id=?", (conversation_id,)).fetchone()
        if row is None or row[0] == RecoveryState.NOT_REQUIRED:
            return
        conn.execute("UPDATE conversations SET recovery_state=? WHERE id=?", (RecoveryState.NOT_REQUIRED, conversation_id))
        conn.execute("UPDATE recovery_records SET resolved_at=?, note='dismissed by user' WHERE conversation_id=? AND resolved_at IS NULL", (utc_now(), conversation_id))
        audit(conn, "conversation", conversation_id, "recovery_state", row[0], RecoveryState.NOT_REQUIRED, "dismissed by user", Provenance.USER)
