"""Collector ingest semantics (in-process, with explicit EventContext)."""
import json

from conftest import make_project, new_sid, payload

from aiwm.collector.ingest import EventContext, ingest

T = "2026-12-12T10:00:00.000Z"


def ctx(t=T, pid=4242, ft=111):
    return EventContext(received_at=t, claude_pid=pid, proc_create_ft=ft, boot_ms=0)


def feed(conn, p, t=T, **kw):
    return ingest(conn, json.dumps(p).encode(), ctx(t, **kw))


def one(conn, sql, *a):
    return conn.execute(sql, a).fetchone()


def test_session_start_registers_project_conversation_execution(env, conn):
    cwd, sid = make_project(env["tmp"], "Alpha Project ü"), new_sid()  # spaces + unicode
    assert feed(conn, payload("SessionStart", sid, cwd, source="startup")) == "applied"
    c = one(conn, "SELECT * FROM conversations WHERE session_id=?", sid)
    e = one(conn, "SELECT * FROM executions WHERE conversation_id=?", c["id"])
    p = one(conn, "SELECT * FROM projects WHERE id=?", c["project_id"])
    assert p["name"] == "Alpha Project ü" and e["pid"] == 4242 and e["proc_create_ft"] == 111 and e["process_state"] == "running"


def test_duplicate_event_applied_once(env, conn):
    cwd, sid = make_project(env["tmp"], "a"), new_sid()
    p = payload("UserPromptSubmit", sid, cwd, prompt="do x")
    assert feed(conn, p) == "applied"
    assert feed(conn, p) == "duplicate"
    assert one(conn, "SELECT COUNT(*) FROM lifecycle_events")[0] == 1


def test_operation_lifecycle_and_out_of_order(env, conn):
    cwd, sid = make_project(env["tmp"], "a"), new_sid()
    feed(conn, payload("SessionStart", sid, cwd, source="startup"))
    # completion arrives BEFORE the start
    feed(conn, payload("PostToolUse", sid, cwd, tool_name="Bash", tool_input={"command": "pytest"}, tool_use_id="t1", duration_ms=5), t="2026-12-12T10:00:02.000Z")
    feed(conn, payload("PreToolUse", sid, cwd, tool_name="Bash", tool_input={"command": "pytest"}, tool_use_id="t1"), t="2026-12-12T10:00:01.000Z")
    op = one(conn, "SELECT * FROM operations WHERE tool_use_id='t1'")
    assert op["outcome"] == "succeeded" and op["started_at"] and op["completed_at"]
    assert one(conn, "SELECT COUNT(*) FROM operations")[0] == 1


def test_older_event_does_not_regress_activity(env, conn):
    cwd, sid = make_project(env["tmp"], "a"), new_sid()
    feed(conn, payload("Stop", sid, cwd), t="2026-12-12T10:00:05.000Z")
    feed(conn, payload("UserPromptSubmit", sid, cwd, prompt="x"), t="2026-12-12T10:00:01.000Z")
    assert one(conn, "SELECT activity FROM conversations")[0] == "idle"


def test_failure_and_interrupt_outcomes(env, conn):
    cwd, sid = make_project(env["tmp"], "a"), new_sid()
    feed(conn, payload("PostToolUseFailure", sid, cwd, tool_name="Bash", tool_use_id="f1", error="Exit code 3", is_interrupt=False))
    feed(conn, payload("PostToolUseFailure", sid, cwd, tool_name="Bash", tool_use_id="f2", error="x", is_interrupt=True))
    assert one(conn, "SELECT outcome FROM operations WHERE tool_use_id='f1'")[0] == "failed"
    assert one(conn, "SELECT outcome FROM operations WHERE tool_use_id='f2'")[0] == "interrupted"


def test_stop_never_completes_task(env, conn):
    cwd, sid = make_project(env["tmp"], "a"), new_sid()
    feed(conn, payload("UserPromptSubmit", sid, cwd, prompt="build it"))
    feed(conn, payload("Stop", sid, cwd, last_assistant_message="Done!"), t="2026-12-12T10:00:09.000Z")
    c = one(conn, "SELECT task_state, activity, objective FROM conversations")
    assert c["task_state"] == "unknown" and c["activity"] == "idle" and c["objective"] == "build it"


def test_session_end_normal_exit_and_pending_op_becomes_unknown(env, conn):
    cwd, sid = make_project(env["tmp"], "a"), new_sid()
    feed(conn, payload("SessionStart", sid, cwd, source="startup"))
    feed(conn, payload("PreToolUse", sid, cwd, tool_name="Bash", tool_input={"command": "az deployment create"}, tool_use_id="d1"))
    feed(conn, payload("SessionEnd", sid, cwd, reason="prompt_input_exit"), t="2026-12-12T10:00:09.000Z")
    e = one(conn, "SELECT * FROM executions")
    op = one(conn, "SELECT * FROM operations")
    assert e["process_state"] == "exited" and e["termination"] == "normal_exit_confirmed" and e["end_reason"] == "prompt_input_exit"
    assert op["outcome"] == "unknown" and op["verification"] == "required" and op["side_effect_risk"] == "external"
    assert one(conn, "SELECT recovery_state FROM conversations")[0] == "recommended"


def test_secrets_redacted_in_stored_prompt_and_command(env, conn):
    cwd, sid = make_project(env["tmp"], "a"), new_sid()
    feed(conn, payload("UserPromptSubmit", sid, cwd, prompt="my key is sk-ant-api03-SECRETSECRETSECRET123"))
    feed(conn, payload("PreToolUse", sid, cwd, tool_name="Bash", tool_input={"command": "PGPASSWORD=hunter2 psql"}, tool_use_id="p1"))
    dump = json.dumps([dict(r) for r in conn.execute("SELECT * FROM conversations")] + [dict(r) for r in conn.execute("SELECT * FROM operations")] +
                      [dict(r) for r in conn.execute("SELECT * FROM lifecycle_events")])
    assert "SECRETSECRET" not in dump and "hunter2" not in dump


def test_privacy_mode_stores_no_text(env, conn):
    cwd, sid = make_project(env["tmp"], "conf"), new_sid()
    feed(conn, payload("SessionStart", sid, cwd))
    conn.execute("UPDATE projects SET privacy_mode=1")
    feed(conn, payload("UserPromptSubmit", sid, cwd, prompt="confidential plan"), t="2026-12-12T10:00:01.000Z")
    feed(conn, payload("PreToolUse", sid, cwd, tool_name="Bash", tool_input={"command": "cat secret.txt"}, tool_use_id="q"), t="2026-12-12T10:00:02.000Z")
    dump = json.dumps([dict(r) for r in conn.execute("SELECT * FROM conversations")] + [dict(r) for r in conn.execute("SELECT * FROM operations")] +
                      [dict(r) for r in conn.execute("SELECT * FROM lifecycle_events")])
    assert "confidential plan" not in dump and "secret.txt" not in dump
    assert one(conn, "SELECT activity FROM conversations")[0] == "executing_tool"  # metadata still tracked


def test_monitoring_disabled_records_nothing_new(env, conn):
    cwd, sid = make_project(env["tmp"], "off"), new_sid()
    feed(conn, payload("SessionStart", sid, cwd))
    conn.execute("UPDATE projects SET monitoring=0")
    n = one(conn, "SELECT COUNT(*) FROM lifecycle_events")[0]
    assert feed(conn, payload("UserPromptSubmit", sid, cwd, prompt="x"), t="2026-12-12T10:00:03.000Z") == "ignored"
    assert one(conn, "SELECT COUNT(*) FROM lifecycle_events")[0] == n


def test_subdirectory_session_maps_to_registered_project(env, conn):
    root = make_project(env["tmp"], "mono")
    sub = root / "pkg" / "a"
    sub.mkdir(parents=True)
    feed(conn, payload("SessionStart", new_sid(), root))
    conn.execute("UPDATE projects SET provenance='user'")  # user registered the root
    feed(conn, payload("SessionStart", new_sid(), sub), t="2026-12-12T10:00:01.000Z")
    assert one(conn, "SELECT COUNT(*) FROM projects")[0] == 1


def test_auto_project_does_not_absorb_subfolders(env, conn):
    home = make_project(env["tmp"], "home")
    proj = home / "real-project"
    proj.mkdir()
    feed(conn, payload("SessionStart", new_sid(), home))
    feed(conn, payload("SessionStart", new_sid(), proj), t="2026-12-12T10:00:01.000Z")
    assert one(conn, "SELECT COUNT(*) FROM projects")[0] == 2


def test_session_end_reason_other_is_not_confirmed_normal(env, conn):
    cwd, sid = make_project(env["tmp"], "a"), new_sid()
    feed(conn, payload("SessionStart", sid, cwd))
    feed(conn, payload("SessionEnd", sid, cwd, reason="other"), t="2026-12-12T10:00:01.000Z")
    assert one(conn, "SELECT termination FROM executions")[0] == "exit_reason_unknown"
    assert one(conn, "SELECT recovery_state FROM conversations")[0] == "available"


def test_clear_then_resume_in_same_process_reopens(env, conn):
    cwd, a, b = make_project(env["tmp"], "a"), new_sid(), new_sid()
    feed(conn, payload("SessionStart", a, cwd, source="startup"))
    feed(conn, payload("SessionEnd", a, cwd, reason="clear"), t="2026-12-12T10:00:01.000Z")
    feed(conn, payload("SessionStart", b, cwd, source="clear"), t="2026-12-12T10:00:02.000Z")
    feed(conn, payload("SessionEnd", b, cwd, reason="resume"), t="2026-12-12T10:00:03.000Z")
    feed(conn, payload("SessionStart", a, cwd, source="resume"), t="2026-12-12T10:00:04.000Z")
    st = {r[0]: r[1] for r in conn.execute("SELECT c.session_id, e.process_state FROM executions e JOIN conversations c ON c.id=e.conversation_id")}
    assert st == {a: "running", b: "exited"}


def test_hooks_alone_maintain_workspace_snapshot(env, conn):
    cwd = make_project(env["tmp"], "a")
    a, b = new_sid(), new_sid()
    feed(conn, payload("SessionStart", a, cwd))
    feed(conn, payload("SessionStart", b, cwd), t="2026-12-12T10:00:01.000Z", pid=4343)
    snap = one(conn, "SELECT id FROM workspace_snapshots ORDER BY id DESC LIMIT 1")[0]
    assert one(conn, "SELECT COUNT(*) FROM workspace_snapshot_members WHERE snapshot_id=?", snap)[0] == 2


def test_audit_trail_written(env, conn):
    cwd, sid = make_project(env["tmp"], "a"), new_sid()
    feed(conn, payload("SessionStart", sid, cwd))
    feed(conn, payload("UserPromptSubmit", sid, cwd, prompt="x"), t="2026-12-12T10:00:01.000Z")
    fields = {r["field"] for r in conn.execute("SELECT field FROM audit_events")}
    assert {"process_state", "activity"} <= fields
