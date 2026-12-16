"""Workspace snapshots (stdlib only — updated by both the collector and reconcile).

A snapshot is the set of conversations with an open execution. A new snapshot is written only
when that set changes, and never when it is empty — so after a crash/reboot (where the whole
set disappears in one reconcile pass, or is never observed closing at all) the latest
snapshots still describe the pre-crash workspace.
"""
from __future__ import annotations

import sqlite3

_OPEN = ("starting", "running", "closing", "unknown")


def update_snapshot(conn: sqlite3.Connection, now: str, instance_id: str | None, reason: str, allow_shrink: bool = False) -> int | None:
    """Record membership if it changed (call inside the caller's transaction). Returns snapshot id.

    A snapshot only SHRINKS on a deliberate user exit (``allow_shrink``). Losses and ambiguous
    ends never write a smaller snapshot: when a terminal window with three tabs closes, or a
    slow shutdown spreads losses across two monitor ticks, the saved workspace must still
    contain all three conversations. Growth (a new member) always writes."""
    rows = conn.execute(
        "SELECT e.id AS eid, c.id AS cid, COALESCE(c.current_cwd, c.original_cwd) AS cwd, c.activity "
        "FROM executions e JOIN conversations c ON c.id=e.conversation_id WHERE e.process_state IN (?,?,?,?) "
        "ORDER BY e.started_at, e.id", _OPEN).fetchall()
    if not rows:
        return None
    seen, uniq = set(), []
    for r in rows:
        if r["cid"] not in seen:
            seen.add(r["cid"])
            uniq.append(r)
    last = conn.execute("SELECT id FROM workspace_snapshots ORDER BY id DESC LIMIT 1").fetchone()
    if last is not None:
        prev = {r[0] for r in conn.execute("SELECT conversation_id FROM workspace_snapshot_members WHERE snapshot_id=?", (last["id"],))}
        if prev == seen or (not allow_shrink and seen <= prev):
            for r in uniq:
                conn.execute("UPDATE workspace_snapshot_members SET activity=? WHERE snapshot_id=? AND conversation_id=?", (r["activity"], last["id"], r["cid"]))
            return int(last["id"])
    sid = conn.execute("INSERT INTO workspace_snapshots(created_at, reason, app_instance_id) VALUES (?,?,?)", (now, reason, instance_id)).lastrowid
    for i, r in enumerate(uniq):
        conn.execute("INSERT INTO workspace_snapshot_members(snapshot_id, conversation_id, execution_id, ordinal, cwd, activity) VALUES (?,?,?,?,?,?)",
                     (sid, r["cid"], r["eid"], i, r["cwd"], r["activity"]))
    return int(sid)


def previous_workspace_ids(conn: sqlite3.Connection, scan: int = 200) -> list[int]:
    """Conversation ids of the most recent snapshot that has at least one member which is no
    longer open — i.e. the workspace as it was before something was lost or closed.
    Independent of whether the manager was running before/after the reboot."""
    open_ids = {r[0] for r in conn.execute("SELECT DISTINCT conversation_id FROM executions WHERE process_state IN (?,?,?,?)", _OPEN)}
    for (snap_id,) in conn.execute("SELECT id FROM workspace_snapshots ORDER BY id DESC LIMIT ?", (scan,)).fetchall():
        members = [r[0] for r in conn.execute("SELECT conversation_id FROM workspace_snapshot_members WHERE snapshot_id=? ORDER BY ordinal", (snap_id,))]
        if any(m not in open_ids for m in members):
            return members
    return []
