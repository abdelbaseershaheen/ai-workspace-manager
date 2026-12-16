"""Reconciliation: compare recorded executions with observed reality.

One code path serves startup recovery and every heartbeat tick, so the reboot path is exercised
continuously, not only on the rare day Windows restarts.

Liveness rule (the only one): a process is the same process iff pid exists AND its creation
FILETIME equals the recorded one. Heartbeat gaps (sleep/hibernate) never mark anything missing.

Two phases, so live hooks are never pushed to the spool by a long write lock:
  1. gather (no transaction): read open executions, probe processes, query the OS event log,
     check directories/transcripts — all the slow work;
  2. apply (one short BEGIN IMMEDIATE): re-read each row and apply only if it is unchanged
     since gathering (a hook may have updated it meanwhile).
"""
from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass, field
from typing import Callable, Protocol

from ..adapters.claude.discovery import LiveSession, find_transcript
from ..adapters.claude.launch import is_placeholder_name
from ..collector.ingest import resolve_project
from ..domain.rules import OsEvent, activity_from_agent_status, activity_on_loss, classify_termination, recovery_state_for
from ..domain.states import Activity, OperationOutcome, ProcessState, Provenance, RecoveryState, Termination
from ..persistence.db import audit, iso_to_ms, tx, utc_now
from ..persistence.workspace import update_snapshot

RESTORE_BIND_TIMEOUT_MS = 120_000   # a manager launch must be observed alive within this
REOPEN_GRACE_MS = 30_000            # an exited row is reopened by discovery only after this

_OPEN = (ProcessState.STARTING, ProcessState.RUNNING, ProcessState.CLOSING, ProcessState.UNKNOWN)


class Probe(Protocol):
    def __call__(self, pid: int) -> int | None: ...  # creation FILETIME or None


@dataclass
class ReconcileReport:
    alive: int = 0
    lost: list[dict] = field(default_factory=list)
    discovered: list[str] = field(default_factory=list)
    bound: list[str] = field(default_factory=list)
    launch_timeouts: list[str] = field(default_factory=list)
    skipped_changed: int = 0          # rows changed by a hook between gather and apply
    renamed: int = 0                  # conversations whose stored name followed Claude's name
    snapshot_id: int | None = None


@dataclass
class _Obs:
    """Gathered evidence for one open execution."""
    row: sqlite3.Row
    kind: str                          # alive | lost | bind | timeout | wait
    ct: int | None = None
    live: LiveSession | None = None
    term: Termination | None = None
    evidence: str = ""
    resources_missing: bool = False


def reconcile(conn: sqlite3.Connection, live: list[LiveSession], probe: Probe,
              os_events: Callable[[int], list[OsEvent]], instance_id: str | None = None,
              now: str | None = None) -> ReconcileReport:
    """Reconcile DB state with live observations. See docs/PHASE0_ANALYSIS.md §9."""
    now = now or utc_now()
    now_ms = iso_to_ms(now) or 0
    live_by_sid = {s.session_id: s for s in live}
    obs = _gather(conn, live_by_sid, probe, os_events, now_ms)
    discover = _gather_discovery(conn, live_by_sid, obs, probe, now_ms)
    rep = ReconcileReport()
    with tx(conn):
        for o in obs:
            cur = conn.execute("SELECT e.*, c.activity, c.recovery_state, c.session_id FROM executions e JOIN conversations c ON c.id=e.conversation_id WHERE e.id=?",
                               (o.row["id"],)).fetchone()
            if cur is None or cur["process_state"] != o.row["process_state"] or cur["pid"] != o.row["pid"]:
                rep.skipped_changed += 1
                continue
            if o.kind == "alive":
                _apply_alive(conn, cur, o, now, rep)
            elif o.kind == "lost":
                _apply_lost(conn, cur, o, now, rep)
            elif o.kind == "bind":
                _apply_bind(conn, cur, o, now, rep)
            elif o.kind == "timeout":
                _apply_timeout(conn, cur, now, rep)
        for ls, ct in discover:
            if _register_discovered(conn, ls, ct, now, now_ms):
                rep.discovered.append(ls.session_id)
        rep.renamed = _sync_names(conn, live, now)
        rep.snapshot_id = update_snapshot(conn, now, instance_id, "reconcile")
    return rep


# ----------------------------------------------------------------------------- gather

def _gather(conn: sqlite3.Connection, live_by_sid: dict[str, LiveSession], probe: Probe,
            os_events: Callable[[int], list[OsEvent]], now_ms: int) -> list[_Obs]:
    rows = conn.execute(
        "SELECT e.*, c.session_id, c.original_cwd, c.transcript_path FROM executions e JOIN conversations c ON c.id=e.conversation_id "
        "WHERE e.process_state IN (?,?,?,?)", _OPEN).fetchall()
    cache: dict[int, list[OsEvent]] = {}
    out = []
    for r in rows:
        ls = live_by_sid.get(r["session_id"])
        if r["pid"] is None:  # manager launch, claude pid not yet known
            if ls is not None and (ct := probe(ls.pid)) is not None:
                out.append(_Obs(r, "bind", ct=ct, live=ls))
            elif now_ms - (iso_to_ms(r["started_at"]) or now_ms) > RESTORE_BIND_TIMEOUT_MS:
                out.append(_Obs(r, "timeout"))
            continue
        ct = probe(r["pid"])
        if ct is not None and (ct == r["proc_create_ft"] or (r["proc_create_ft"] is None and ls is not None and ls.pid == r["pid"])):
            out.append(_Obs(r, "alive", ct=ct, live=ls))
            continue
        last_seen = iso_to_ms(r["last_seen_at"]) or iso_to_ms(r["started_at"]) or now_ms
        end_seen = conn.execute("SELECT 1 FROM lifecycle_events WHERE execution_id=? AND event='SessionEnd' LIMIT 1", (r["id"],)).fetchone() is not None
        if not end_seen and last_seen not in cache:
            cache[last_seen] = os_events(last_seen)
        term, evidence = classify_termination(end_seen, cache.get(last_seen, []), last_seen, now_ms)
        missing = not os.path.isdir(r["original_cwd"]) or find_transcript(r["session_id"], r["transcript_path"]) is None
        out.append(_Obs(r, "lost", term=term, evidence=evidence, resources_missing=missing))
    return out


def _gather_discovery(conn: sqlite3.Connection, live_by_sid: dict[str, LiveSession], obs: list[_Obs], probe: Probe, now_ms: int) -> list[tuple[LiveSession, int]]:
    tracked = {o.row["session_id"] for o in obs if o.kind in ("alive", "bind")}
    out = []
    for sid, ls in live_by_sid.items():
        if sid in tracked:
            continue
        ct = probe(ls.pid)
        if ct is None or (ls.proc_create_ft is not None and ct != ls.proc_create_ft):
            continue  # stale registry entry or pid reused
        out.append((ls, ct))
    return out


# ----------------------------------------------------------------------------- apply

def _apply_alive(conn: sqlite3.Connection, cur: sqlite3.Row, o: _Obs, now: str, rep: ReconcileReport) -> None:
    rep.alive += 1
    if cur["proc_create_ft"] is None:
        conn.execute("UPDATE executions SET last_seen_at=?, proc_create_ft=? WHERE id=?", (now, o.ct, cur["id"]))
    else:
        conn.execute("UPDATE executions SET last_seen_at=? WHERE id=?", (now, cur["id"]))
    if o.live is not None:
        current = Activity(cur["activity"])
        new = activity_from_agent_status(current, o.live.status)
        if new is not None and new != current:
            conn.execute("UPDATE conversations SET activity=?, activity_at=? WHERE id=?", (new, now, cur["conversation_id"]))
            audit(conn, "conversation", cur["conversation_id"], "activity", current, new, f"agents status={o.live.status}", Provenance.AGENT_CLI)


def _apply_bind(conn: sqlite3.Connection, cur: sqlite3.Row, o: _Obs, now: str, rep: ReconcileReport) -> None:
    assert o.live is not None
    conn.execute("UPDATE executions SET pid=?, proc_create_ft=?, process_state=?, last_seen_at=? WHERE id=?",
                 (o.live.pid, o.ct, ProcessState.RUNNING, now, cur["id"]))
    audit(conn, "execution", cur["id"], "process_state", cur["process_state"], ProcessState.RUNNING, f"discovered pid {o.live.pid}", Provenance.AGENT_CLI)
    if cur["recovery_state"] == RecoveryState.RESTORING:
        conn.execute("UPDATE conversations SET recovery_state=? WHERE id=?", (RecoveryState.RESTORED, cur["conversation_id"]))
        audit(conn, "conversation", cur["conversation_id"], "recovery_state", RecoveryState.RESTORING, RecoveryState.RESTORED, "session observed live", Provenance.AGENT_CLI)
    rep.bound.append(cur["session_id"])


def _apply_timeout(conn: sqlite3.Connection, cur: sqlite3.Row, now: str, rep: ReconcileReport) -> None:
    conn.execute("UPDATE executions SET process_state=?, ended_at=?, termination=?, termination_evidence=? WHERE id=?",
                 (ProcessState.MISSING, now, Termination.EXIT_REASON_UNKNOWN, "launched but never observed running", cur["id"]))
    audit(conn, "execution", cur["id"], "process_state", cur["process_state"], ProcessState.MISSING, "launch timeout", Provenance.PROCESS_PROBE)
    if cur["recovery_state"] == RecoveryState.RESTORING:
        conn.execute("UPDATE conversations SET recovery_state=? WHERE id=?", (RecoveryState.FAILED, cur["conversation_id"]))
        audit(conn, "conversation", cur["conversation_id"], "recovery_state", RecoveryState.RESTORING, RecoveryState.FAILED, "launch timeout", Provenance.PROCESS_PROBE)
    rep.launch_timeouts.append(cur["session_id"])


def _apply_lost(conn: sqlite3.Connection, cur: sqlite3.Row, o: _Obs, now: str, rep: ReconcileReport) -> None:
    assert o.term is not None
    act = Activity(cur["activity"])
    lost_act = activity_on_loss(act)
    end_seen = o.term == Termination.NORMAL_EXIT_CONFIRMED
    new_state = ProcessState.EXITED if end_seen else ProcessState.MISSING
    conn.execute("UPDATE executions SET process_state=?, ended_at=?, termination=?, termination_evidence=?, last_activity=? WHERE id=?",
                 (new_state, now, o.term, o.evidence, act, cur["id"]))
    audit(conn, "execution", cur["id"], "process_state", cur["process_state"], new_state, o.evidence, Provenance.PROCESS_PROBE)
    if lost_act != act:
        conn.execute("UPDATE conversations SET activity=?, activity_at=? WHERE id=?", (lost_act, now, cur["conversation_id"]))
        audit(conn, "conversation", cur["conversation_id"], "activity", act, lost_act, "process lost", Provenance.PROCESS_PROBE)
    conn.execute("UPDATE operations SET outcome=?, verification='required' WHERE execution_id=? AND outcome=?",
                 (OperationOutcome.UNKNOWN, cur["id"], OperationOutcome.PENDING))
    unknown_ops = conn.execute("SELECT COUNT(*) FROM operations WHERE execution_id=? AND outcome=? AND verification='required'",
                               (cur["id"], OperationOutcome.UNKNOWN)).fetchone()[0]
    rstate = recovery_state_for(o.term, unknown_ops, o.resources_missing)
    if rstate != cur["recovery_state"]:
        conn.execute("UPDATE conversations SET recovery_state=? WHERE id=?", (rstate, cur["conversation_id"]))
        audit(conn, "conversation", cur["conversation_id"], "recovery_state", cur["recovery_state"], rstate, o.evidence, Provenance.PROCESS_PROBE)
    conn.execute("INSERT INTO recovery_records(conversation_id, execution_id, detected_at, termination, evidence, unknown_ops, state) VALUES (?,?,?,?,?,?,?)",
                 (cur["conversation_id"], cur["id"], now, o.term, o.evidence, unknown_ops, rstate))
    rep.lost.append({"session_id": cur["session_id"], "termination": str(o.term), "evidence": o.evidence,
                     "activity_at_loss": str(act), "unknown_ops": unknown_ops, "recovery": str(rstate)})


def _sync_names(conn: sqlite3.Connection, live: list[LiveSession], now: str) -> int:
    """Make each known conversation's stored name follow Claude's current name, for every live session
    (hook-tracked or not). A user-set name is never replaced by a placeholder, and a stored placeholder
    is cleared so the project name shows instead.

    Returns:
        Number of conversations whose stored name changed.
    """
    changed = 0
    for ls in live:
        row = conn.execute("SELECT id, title FROM conversations WHERE session_id=?", (ls.session_id,)).fetchone()
        if row is None:
            continue
        stored = row["title"]
        if is_placeholder_name(ls.name):
            new = None if is_placeholder_name(stored) else stored
        else:
            new = ls.name
        if new != stored:
            conn.execute("UPDATE conversations SET title=? WHERE id=?", (new, row["id"]))
            audit(conn, "conversation", row["id"], "title", stored, new, "name from claude agents", Provenance.AGENT_CLI)
            changed += 1
    return changed


def _register_discovered(conn: sqlite3.Connection, ls: LiveSession, ct: int, now: str, now_ms: int) -> bool:
    """A live session with no open execution: started outside the manager / before hooks /
    re-entered in the same process."""
    conv = conn.execute("SELECT * FROM conversations WHERE session_id=?", (ls.session_id,)).fetchone()
    if conv is not None and conn.execute("SELECT 1 FROM executions WHERE conversation_id=? AND process_state IN (?,?,?,?)", (conv["id"], *_OPEN)).fetchone():
        return False  # a hook opened it after we gathered
    project = resolve_project(conn, conv, ls.cwd or None, now)
    if project is None or not project["monitoring"]:
        return False
    if conv is None:
        act = Activity.PROCESSING if ls.status == "busy" else Activity.IDLE if ls.status == "idle" else Activity.UNKNOWN
        name = None if is_placeholder_name(ls.name) else ls.name
        conn.execute("INSERT INTO conversations(session_id, project_id, original_cwd, current_cwd, title, created_at, last_activity_at, activity, activity_at, provenance) VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (ls.session_id, project["id"], ls.cwd, ls.cwd, name, now, now, act, now, Provenance.AGENT_CLI))
        conv = conn.execute("SELECT * FROM conversations WHERE session_id=?", (ls.session_id,)).fetchone()
    elif ls.name and not is_placeholder_name(ls.name) and ls.name != conv["title"]:
        # Claude's name follows /rename; keep the latest user-set name, never a resume placeholder.
        conn.execute("UPDATE conversations SET title=? WHERE id=?", (ls.name, conv["id"]))
    existing = conn.execute("SELECT * FROM executions WHERE conversation_id=? AND pid=? AND proc_create_ft=?", (conv["id"], ls.pid, ct)).fetchone()
    if existing is not None:
        # same process, row closed: reopen only if it closed a while ago (a just-ended session can
        # still be listed for a moment while its process exits)
        if existing["process_state"] == ProcessState.EXITED and now_ms - (iso_to_ms(existing["ended_at"]) or now_ms) > REOPEN_GRACE_MS:
            conn.execute("UPDATE executions SET process_state=?, ended_at=NULL, end_reason=NULL, termination=NULL, termination_evidence=NULL, last_seen_at=? WHERE id=?",
                         (ProcessState.RUNNING, now, existing["id"]))
            audit(conn, "execution", existing["id"], "process_state", ProcessState.EXITED, ProcessState.RUNNING, "live again in same process (discovery)", Provenance.AGENT_CLI)
            return True
        return False
    cur = conn.execute("INSERT INTO executions(conversation_id, pid, proc_create_ft, launch_method, process_state, started_at, last_seen_at, provenance) VALUES (?,?,?,?,?,?,?,?)",
                       (conv["id"], ls.pid, ct, "discovered", ProcessState.RUNNING, now, now, Provenance.AGENT_CLI))
    audit(conn, "execution", cur.lastrowid, "process_state", None, ProcessState.RUNNING, f"discovered via {ls.source}", Provenance.AGENT_CLI)
    return True
