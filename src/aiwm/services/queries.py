"""Read models for the dashboard / recovery center / tray (pure SQL, no Qt — testable)."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from ..domain.states import WAITING_ACTIVITIES, WORKING_ACTIVITIES

_OPEN = ("starting", "running", "closing", "unknown")


@dataclass(frozen=True)
class Counters:
    projects: int
    running: int
    working: int
    waiting: int
    idle: int
    interrupted: int
    recovery_needed: int
    ops_to_verify: int


@dataclass(frozen=True)
class ConversationRow:
    conversation_id: int
    session_id: str
    project: str
    title: str
    cwd: str
    process_state: str | None
    activity: str
    recovery_state: str
    objective: str | None
    last_activity_at: str | None
    termination: str | None
    termination_evidence: str | None
    last_seen_at: str | None
    unknown_ops: int


@dataclass(frozen=True)
class OperationRow:
    session_id: str
    project: str
    tool_name: str | None
    description: str | None
    started_at: str | None
    side_effect_risk: str
    outcome: str


_CONV_SQL = """
SELECT c.id AS conversation_id, c.session_id, p.name AS project, COALESCE(c.user_title, c.title, p.name) AS title,
       c.original_cwd AS cwd, e.process_state, c.activity, c.recovery_state, c.objective, c.last_activity_at,
       e.termination, e.termination_evidence, e.last_seen_at,
       (SELECT COUNT(*) FROM operations o WHERE o.conversation_id=c.id AND o.outcome='unknown' AND o.verification='required') AS unknown_ops
FROM conversations c
JOIN projects p ON p.id = c.project_id
LEFT JOIN executions e ON e.id = (SELECT id FROM executions WHERE conversation_id=c.id ORDER BY id DESC LIMIT 1)
WHERE c.archived = 0 AND p.archived = 0
"""


def counters(conn: sqlite3.Connection) -> Counters:
    """Aggregate numbers for the dashboard header and tray tooltip."""
    rows = conversations(conn, open_only=True)
    act = [r.activity for r in rows]
    return Counters(
        projects=conn.execute("SELECT COUNT(*) FROM projects WHERE archived=0").fetchone()[0],
        running=len(rows),
        working=sum(a in WORKING_ACTIVITIES for a in act),
        waiting=sum(a in WAITING_ACTIVITIES for a in act),
        idle=sum(a == "idle" for a in act),
        interrupted=conn.execute("SELECT COUNT(*) FROM conversations WHERE activity='interrupted' AND archived=0").fetchone()[0],
        recovery_needed=conn.execute("SELECT COUNT(*) FROM conversations WHERE recovery_state IN ('recommended','failed','manual_intervention') AND archived=0").fetchone()[0],
        ops_to_verify=conn.execute("SELECT COUNT(*) FROM operations WHERE outcome='unknown' AND verification='required'").fetchone()[0],
    )


def conversations(conn: sqlite3.Connection, open_only: bool = False, limit: int = 500) -> list[ConversationRow]:
    """Conversations, newest activity first. ``open_only`` = latest execution is open."""
    sql = _CONV_SQL + (" AND e.process_state IN (?,?,?,?)" if open_only else "") + " ORDER BY p.favorite DESC, c.last_activity_at DESC LIMIT ?"
    params = (*_OPEN, limit) if open_only else (limit,)
    return [ConversationRow(**dict(r)) for r in conn.execute(sql, params)]


def recovery_candidates(conn: sqlite3.Connection) -> list[ConversationRow]:
    """Conversations whose recovery needs attention, most recent first."""
    sql = _CONV_SQL + " AND c.recovery_state IN ('recommended','available','failed','manual_intervention','restoring') AND (e.process_state IS NULL OR e.process_state NOT IN (?,?,?,?)) ORDER BY c.last_activity_at DESC"
    return [ConversationRow(**dict(r)) for r in conn.execute(sql, _OPEN)]


def operations_to_verify(conn: sqlite3.Connection) -> list[OperationRow]:
    """Operations started without a recorded outcome — must be checked by the user, never replayed."""
    sql = """SELECT c.session_id, p.name AS project, o.tool_name, o.description, o.started_at, o.side_effect_risk, o.outcome
             FROM operations o JOIN conversations c ON c.id=o.conversation_id JOIN projects p ON p.id=c.project_id
             WHERE o.outcome='unknown' AND o.verification='required' ORDER BY o.started_at DESC"""
    return [OperationRow(**dict(r)) for r in conn.execute(sql)]


def mark_operation_verified(conn: sqlite3.Connection, session_id: str, description: str | None) -> None:
    """User confirmed they checked an uncertain operation (audit-logged by caller's transaction)."""
    conn.execute("""UPDATE operations SET verification='verified' WHERE outcome='unknown' AND verification='required'
                    AND conversation_id=(SELECT id FROM conversations WHERE session_id=?) AND description IS ?""", (session_id, description))


def tray_summary(c: Counters) -> str:
    """One-line aggregate e.g. '6 running · 2 waiting · 1 needs recovery'."""
    parts = [f"{c.running} running"]
    if c.working:
        parts.append(f"{c.working} working")
    if c.waiting:
        parts.append(f"{c.waiting} waiting for you")
    if c.recovery_needed:
        parts.append(f"{c.recovery_needed} need recovery")
    if c.ops_to_verify:
        parts.append(f"{c.ops_to_verify} ops to verify")
    return " · ".join(parts)


@dataclass(frozen=True)
class ProjectRow:
    project_id: int
    name: str
    path: str
    category: str | None
    favorite: bool
    monitoring: bool
    privacy_mode: bool
    auto_restore: bool
    conversations: int
    running: int
    last_activity_at: str | None
    last_objective: str | None
    pending_recovery: int


def projects(conn: sqlite3.Connection, include_archived: bool = False) -> list[ProjectRow]:
    """Projects, favorites first then most recent activity."""
    sql = """SELECT p.id AS project_id, p.name, p.path, p.category, p.favorite, p.monitoring, p.privacy_mode, p.auto_restore,
                 (SELECT COUNT(*) FROM conversations c WHERE c.project_id=p.id AND c.archived=0) AS conversations,
                 (SELECT COUNT(DISTINCT c.id) FROM conversations c JOIN executions e ON e.conversation_id=c.id
                    WHERE c.project_id=p.id AND e.process_state IN ('starting','running','closing','unknown')) AS running,
                 p.last_activity_at,
                 (SELECT c.objective FROM conversations c WHERE c.project_id=p.id AND c.objective IS NOT NULL ORDER BY c.last_activity_at DESC LIMIT 1) AS last_objective,
                 (SELECT COUNT(*) FROM conversations c WHERE c.project_id=p.id AND c.recovery_state IN ('recommended','failed','manual_intervention')) AS pending_recovery
             FROM projects p""" + ("" if include_archived else " WHERE p.archived=0") + " ORDER BY p.favorite DESC, p.last_activity_at DESC"
    out = []
    for r in conn.execute(sql):
        d = dict(r)
        for k in ("favorite", "monitoring", "privacy_mode", "auto_restore"):
            d[k] = bool(d[k])
        out.append(ProjectRow(**d))
    return out


def conversation_detail(conn: sqlite3.Connection, conversation_id: int, events: int = 15) -> dict:
    """Everything the session details panel shows (latest first)."""
    c = conn.execute("SELECT c.*, p.name AS project, p.path AS project_path FROM conversations c JOIN projects p ON p.id=c.project_id WHERE c.id=?", (conversation_id,)).fetchone()
    if c is None:
        return {}
    return {
        "conversation": dict(c),
        "executions": [dict(r) for r in conn.execute("SELECT id, pid, launch_method, process_state, started_at, last_seen_at, ended_at, end_reason, termination, termination_evidence FROM executions WHERE conversation_id=? ORDER BY id DESC LIMIT 10", (conversation_id,))],
        "events": [dict(r) for r in conn.execute("SELECT event, subtype, received_at, data FROM lifecycle_events WHERE session_id=? ORDER BY id DESC LIMIT ?", (c["session_id"], events))],
        "open_ops": [dict(r) for r in conn.execute("SELECT tool_name, description, started_at, outcome, side_effect_risk, verification FROM operations WHERE conversation_id=? AND (outcome IN ('pending','unknown')) ORDER BY id DESC LIMIT 20", (conversation_id,))],
        "recent_ops": [dict(r) for r in conn.execute("SELECT tool_name, description, outcome, duration_ms, completed_at FROM operations WHERE conversation_id=? ORDER BY id DESC LIMIT 10", (conversation_id,))],
    }
