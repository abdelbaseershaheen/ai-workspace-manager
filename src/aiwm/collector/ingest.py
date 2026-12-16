"""Apply one hook event to the database in a single transaction (stdlib only).

Used by the hook entry point (live) and by spool ingestion (replay of events that could not
be written at the time). Idempotent: the same event (same dedupe key) is applied once.
"""
from __future__ import annotations

import hashlib
import json
import ntpath
import sqlite3
from collections import namedtuple

from ..adapters.claude.payload import HookEvent, normalize
from ..domain.redact import redact
from ..domain.risk import side_effect_risk
from ..domain.rules import activity_for_event, operation_outcome_for
from ..domain.states import Activity, OperationOutcome, ProcessState, Provenance, RecoveryState, Termination, can_transition
from ..persistence.db import audit
from ..persistence.workspace import update_snapshot
from ..paths import normalize_path

CONFIRMED_END_REASONS = frozenset({"prompt_input_exit", "clear", "logout", "resume"})
# events whose payload shape is still unverified on this machine: keep their KEY NAMES (never values)
SHAPE_CAPTURE_EVENTS = frozenset({"Notification", "PermissionRequest", "StopFailure", "Interrupt", "TaskCreated", "TaskCompleted", "PreCompact", "PostCompact"})
PROMPT_MAX = 500
COMMAND_MAX = 300
ERROR_MAX = 500


# Facts the collector observes besides the payload: received_at (UTC ISO), claude_pid (parent of
# the hook process == claude.exe), proc_create_ft (its creation FILETIME), boot_ms.
EventContext = namedtuple("EventContext", ["received_at", "claude_pid", "proc_create_ft", "boot_ms"])


def dedupe_key(raw: bytes, payload: dict, received_at: str) -> str:
    """Stable identity for an event delivery. Same raw payload in the same second = duplicate
    (e.g. an identical handler configured in two settings files, or a spool re-ingest)."""
    h = hashlib.sha256()
    h.update(raw)
    h.update(received_at[:19].encode())
    return h.hexdigest()


def ingest(conn: sqlite3.Connection, raw: bytes, ctx: EventContext, key: str | None = None) -> str:
    """Decode, validate and apply one hook event. Returns 'applied' | 'duplicate' | 'ignored'.

    Raises:
        InvalidPayload / json.JSONDecodeError for unusable input; sqlite3.Error on DB failure
        (caller spools the event).
    """
    payload = json.loads(raw.decode("utf-8", errors="replace"))
    ev = normalize(payload)
    key = key or dedupe_key(raw, payload, ctx.received_at)
    conn.execute("BEGIN IMMEDIATE")
    try:
        result = _apply(conn, ev, ctx, key, payload)
        conn.execute("COMMIT")
        return result
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _apply(conn: sqlite3.Connection, ev: HookEvent, ctx: EventContext, key: str, payload: dict) -> str:
    now = ctx.received_at
    if conn.execute("SELECT 1 FROM lifecycle_events WHERE dedupe_key=?", (key,)).fetchone():
        return "duplicate"

    conv = conn.execute("SELECT * FROM conversations WHERE session_id=?", (ev.session_id,)).fetchone()
    project = resolve_project(conn, conv, ev.cwd, now)
    if project is not None and not project["monitoring"]:
        return "ignored"  # confidential project: record nothing
    if conv is None:
        if project is None:
            return "ignored"  # no cwd and unknown session: cannot attribute
        conn.execute(
            "INSERT INTO conversations(session_id, project_id, original_cwd, current_cwd, transcript_path, created_at, last_activity_at, provenance) VALUES (?,?,?,?,?,?,?,?)",
            (ev.session_id, project["id"], ev.cwd, ev.cwd, ev.transcript_path, now, now, Provenance.HOOK),
        )
        conv = conn.execute("SELECT * FROM conversations WHERE session_id=?", (ev.session_id,)).fetchone()
    privacy = bool(project["privacy_mode"]) if project is not None else False

    exec_id = _bind_execution(conn, conv, ev, ctx)
    data = _event_data(ev, privacy)
    if ev.event in SHAPE_CAPTURE_EVENTS:
        data["payload_keys"] = sorted(str(k) for k in payload)
    conn.execute(
        "INSERT INTO lifecycle_events(dedupe_key, session_id, execution_id, event, subtype, tool_use_id, received_at, claude_pid, data) VALUES (?,?,?,?,?,?,?,?,?)",
        (key, ev.session_id, exec_id, ev.event, ev.subtype, ev.tool_use_id, now, ctx.claude_pid, json.dumps(data, ensure_ascii=False)),
    )

    # --- conversation fields
    updates: dict[str, object] = {"last_activity_at": now}
    if ev.cwd:
        updates["current_cwd"] = ev.cwd
    if ev.transcript_path and not conv["transcript_path"]:
        updates["transcript_path"] = ev.transcript_path
    if ev.title:
        updates["title"] = ev.title
    if ev.event == "UserPromptSubmit" and ev.prompt and not privacy:
        updates["objective"] = redact(ev.prompt, PROMPT_MAX)
    new_act = activity_for_event(ev.event, ev.subtype)
    if new_act is not None and (conv["activity_at"] is None or now >= conv["activity_at"]) and new_act != conv["activity"]:
        updates["activity"] = new_act
        updates["activity_at"] = now
        audit(conn, "conversation", conv["id"], "activity", conv["activity"], new_act, ev.event, Provenance.HOOK)
    if ev.event == "SessionStart" and ev.subtype == "resume" and conv["recovery_state"] == RecoveryState.RESTORING:
        updates["recovery_state"] = RecoveryState.RESTORED
        audit(conn, "conversation", conv["id"], "recovery_state", conv["recovery_state"], RecoveryState.RESTORED, "SessionStart(resume)", Provenance.HOOK)
    cols = ", ".join(f"{k}=?" for k in updates)
    conn.execute(f"UPDATE conversations SET {cols} WHERE id=?", (*updates.values(), conv["id"]))
    if project is not None:
        conn.execute("UPDATE projects SET last_activity_at=? WHERE id=?", (now, project["id"]))

    # --- operations
    if ev.tool_use_id and ev.event in ("PreToolUse", "PostToolUse", "PostToolUseFailure"):
        _apply_operation(conn, conv["id"], exec_id, ev, now, privacy)

    # --- session end
    if ev.event == "SessionEnd" and exec_id is not None:
        _end_execution(conn, conv, exec_id, ev, now)
    if ev.event == "SessionStart":
        update_snapshot(conn, now, None, "hook:SessionStart")
    elif ev.event == "SessionEnd" and ev.subtype in CONFIRMED_END_REASONS:
        update_snapshot(conn, now, None, f"hook:SessionEnd({ev.subtype})", allow_shrink=True)
    return "applied"


def resolve_project(conn: sqlite3.Connection, conv: sqlite3.Row | None, cwd: str | None, now: str) -> sqlite3.Row | None:
    """Project of an existing conversation, else the registered project containing cwd (longest
    prefix), else a new project rooted at cwd."""
    if conv is not None:
        return conn.execute("SELECT * FROM projects WHERE id=?", (conv["project_id"],)).fetchone()
    if not cwd:
        return None
    norm = normalize_path(cwd)
    exact = conn.execute("SELECT * FROM projects WHERE norm_path=?", (norm,)).fetchone()
    if exact is not None:
        return exact
    # A session in a subdirectory joins a project only if the USER registered that root.
    # (Auto-created projects never absorb subfolders: a session once started in the home
    # folder or Desktop must not swallow every project beneath it.)
    best = None
    for row in conn.execute("SELECT * FROM projects WHERE provenance=?", (Provenance.USER,)):
        np_ = row["norm_path"]
        if norm.startswith(np_.rstrip("\\/") + "\\") and (best is None or len(np_) > len(best["norm_path"])):
            best = row
    if best is not None:
        return best
    name = ntpath.basename(ntpath.normpath(cwd)) or cwd
    conn.execute(
        "INSERT INTO projects(name, path, norm_path, created_at, last_activity_at, provenance) VALUES (?,?,?,?,?,?)",
        (name, cwd, norm, now, now, Provenance.HOOK),
    )
    return conn.execute("SELECT * FROM projects WHERE norm_path=?", (norm,)).fetchone()


def _bind_execution(conn: sqlite3.Connection, conv: sqlite3.Row, ev: HookEvent, ctx: EventContext) -> int | None:
    """Find or create the execution (this conversation in this claude.exe process)."""
    if ctx.claude_pid is None:
        row = conn.execute(
            "SELECT id FROM executions WHERE conversation_id=? ORDER BY id DESC LIMIT 1", (conv["id"],)
        ).fetchone()
        return row["id"] if row else None
    row = conn.execute(
        "SELECT * FROM executions WHERE conversation_id=? AND pid=? AND proc_create_ft IS ?",
        (conv["id"], ctx.claude_pid, ctx.proc_create_ft),
    ).fetchone()
    if row is None:
        # a manager-launched execution waiting for its process (pid unknown: wt.exe owns it)
        pending = conn.execute(
            "SELECT * FROM executions WHERE conversation_id=? AND pid IS NULL AND process_state=? ORDER BY id DESC LIMIT 1",
            (conv["id"], ProcessState.STARTING),
        ).fetchone()
        if pending is not None:
            conn.execute(
                "UPDATE executions SET pid=?, proc_create_ft=?, boot_ms=?, process_state=?, last_seen_at=? WHERE id=?",
                (ctx.claude_pid, ctx.proc_create_ft, ctx.boot_ms, ProcessState.RUNNING, ctx.received_at, pending["id"]),
            )
            audit(conn, "execution", pending["id"], "process_state", ProcessState.STARTING, ProcessState.RUNNING, f"{ev.event} bound pid {ctx.claude_pid}", Provenance.HOOK)
            return int(pending["id"])
        if ev.event == "SessionEnd":
            # end for an execution we never saw start (manager installed mid-session): record it exited
            state = ProcessState.EXITED
        else:
            state = ProcessState.RUNNING
        cur = conn.execute(
            "INSERT INTO executions(conversation_id, pid, proc_create_ft, boot_ms, launch_method, process_state, started_at, last_seen_at, provenance) VALUES (?,?,?,?,?,?,?,?,?)",
            (conv["id"], ctx.claude_pid, ctx.proc_create_ft, ctx.boot_ms, "external", state, ctx.received_at, ctx.received_at, Provenance.HOOK),
        )
        exec_id = int(cur.lastrowid)
        audit(conn, "execution", exec_id, "process_state", None, state, ev.event, Provenance.HOOK)
        return exec_id
    exec_id = int(row["id"])
    old = ProcessState(row["process_state"])
    if ev.event == "SessionStart" and old == ProcessState.EXITED:
        # same claude.exe re-entered this conversation (/clear then /resume): the process is
        # demonstrably alive and running it again — reopen rather than show a live session as exited
        conn.execute("UPDATE executions SET process_state=?, ended_at=NULL, end_reason=NULL, termination=NULL, termination_evidence=NULL, last_seen_at=? WHERE id=?",
                     (ProcessState.RUNNING, ctx.received_at, exec_id))
        audit(conn, "execution", exec_id, "process_state", old, ProcessState.RUNNING, f"SessionStart({ev.subtype}) in same process: reopened", Provenance.HOOK)
    elif ev.event != "SessionEnd" and old in (ProcessState.STARTING, ProcessState.UNKNOWN, ProcessState.NOT_STARTED):
        conn.execute("UPDATE executions SET process_state=?, last_seen_at=? WHERE id=?", (ProcessState.RUNNING, ctx.received_at, exec_id))
        audit(conn, "execution", exec_id, "process_state", old, ProcessState.RUNNING, ev.event, Provenance.HOOK)
    elif old in (ProcessState.RUNNING, ProcessState.CLOSING):
        conn.execute("UPDATE executions SET last_seen_at=? WHERE id=?", (ctx.received_at, exec_id))
    return exec_id


def _apply_operation(conn: sqlite3.Connection, conv_id: int, exec_id: int | None, ev: HookEvent, now: str, privacy: bool) -> None:
    desc = None
    if not privacy:
        desc = redact(ev.command, COMMAND_MAX) if ev.command else ev.file_path
    risk = side_effect_risk(ev.tool_name, ev.command)
    existing = conn.execute("SELECT * FROM operations WHERE conversation_id=? AND tool_use_id=?", (conv_id, ev.tool_use_id)).fetchone()
    if ev.event == "PreToolUse":
        if existing is None:
            conn.execute(
                "INSERT INTO operations(conversation_id, execution_id, tool_use_id, tool_name, description, cwd, started_at, outcome, side_effect_risk) VALUES (?,?,?,?,?,?,?,?,?)",
                (conv_id, exec_id, ev.tool_use_id, ev.tool_name, desc, ev.cwd, now, OperationOutcome.PENDING, risk),
            )
        else:  # completion arrived first (out of order): only fill the start fields
            conn.execute("UPDATE operations SET started_at=COALESCE(started_at, ?) WHERE id=?", (now, existing["id"]))
        return
    outcome = operation_outcome_for(ev.event, ev.is_interrupt)
    err = None if privacy else redact(ev.error, ERROR_MAX)
    if existing is None:
        conn.execute(
            "INSERT INTO operations(conversation_id, execution_id, tool_use_id, tool_name, description, cwd, completed_at, outcome, error, duration_ms, side_effect_risk) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (conv_id, exec_id, ev.tool_use_id, ev.tool_name, desc, ev.cwd, now, outcome, err, ev.duration_ms, risk),
        )
    else:
        conn.execute(
            "UPDATE operations SET outcome=?, completed_at=?, error=?, duration_ms=?, verification='not_required' WHERE id=?",
            (outcome, now, err, ev.duration_ms, existing["id"]),
        )
        if existing["outcome"] != outcome:
            audit(conn, "operation", existing["id"], "outcome", existing["outcome"], outcome, ev.event, Provenance.HOOK)


def _end_execution(conn: sqlite3.Connection, conv: sqlite3.Row, exec_id: int, ev: HookEvent, now: str) -> None:
    row = conn.execute("SELECT * FROM executions WHERE id=?", (exec_id,)).fetchone()
    old = ProcessState(row["process_state"])
    if not can_transition(old, ProcessState.EXITED):
        return
    # Only reasons that are explicit user actions count as a confirmed normal exit. 'other'
    # (seen in -p mode; may also cover terminal close / OS shutdown — unverified) stays unknown.
    confirmed = ev.subtype in CONFIRMED_END_REASONS
    term = Termination.NORMAL_EXIT_CONFIRMED if confirmed else Termination.EXIT_REASON_UNKNOWN
    conn.execute(
        "UPDATE executions SET process_state=?, ended_at=?, end_reason=?, termination=?, termination_evidence=?, last_activity=? WHERE id=?",
        (ProcessState.EXITED, now, ev.subtype, term, f"SessionEnd(reason={ev.subtype})", conv["activity"], exec_id),
    )
    audit(conn, "execution", exec_id, "process_state", old, ProcessState.EXITED, f"SessionEnd({ev.subtype})", Provenance.HOOK)
    # operations still pending at a clean exit: outcome cannot be known
    n = conn.execute(
        "UPDATE operations SET outcome=?, verification='required' WHERE execution_id=? AND outcome=?",
        (OperationOutcome.UNKNOWN, exec_id, OperationOutcome.PENDING),
    ).rowcount
    new_rec = RecoveryState.RECOMMENDED if n else (RecoveryState.NOT_REQUIRED if confirmed else RecoveryState.AVAILABLE)
    if conv["recovery_state"] not in (RecoveryState.RESTORING,) and conv["recovery_state"] != new_rec:
        conn.execute("UPDATE conversations SET recovery_state=? WHERE id=?", (new_rec, conv["id"]))
        audit(conn, "conversation", conv["id"], "recovery_state", conv["recovery_state"], new_rec, "SessionEnd", Provenance.HOOK)


def _event_data(ev: HookEvent, privacy: bool) -> dict:
    """Sanitised fields kept with the event (never the raw payload)."""
    d: dict[str, object] = {}
    for k in ("tool_name", "permission_mode", "model", "duration_ms"):
        v = getattr(ev, k)
        if v is not None:
            d[k] = v
    if ev.is_interrupt:
        d["is_interrupt"] = True
    if not privacy:
        if ev.command:
            d["command"] = redact(ev.command, COMMAND_MAX)
        if ev.file_path:
            d["file_path"] = ev.file_path
        if ev.error:
            d["error"] = redact(ev.error, ERROR_MAX)
    return d
