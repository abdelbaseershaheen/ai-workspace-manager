import json

from conftest import make_project, new_sid, payload

from aiwm.collector.ingest import EventContext, ingest
from aiwm.services import queries as Q
from aiwm.services import restore as R


def feed(conn, p, t, pid=1):
    ingest(conn, json.dumps(p).encode(), EventContext(t, pid, 1, 0))


def test_counters_and_summary(env, conn):
    cwd = make_project(env["tmp"], "p")
    a, b, c = new_sid(), new_sid(), new_sid()
    feed(conn, payload("SessionStart", a, cwd), "2026-12-12T10:00:00.000Z", 1)
    feed(conn, payload("UserPromptSubmit", a, cwd, prompt="x"), "2026-12-12T10:00:01.000Z", 1)
    feed(conn, payload("SessionStart", b, cwd), "2026-12-12T10:00:00.000Z", 2)
    feed(conn, payload("PermissionRequest", b, cwd, tool_name="Bash"), "2026-12-12T10:00:02.000Z", 2)
    feed(conn, payload("SessionStart", c, cwd), "2026-12-12T10:00:00.000Z", 3)
    k = Q.counters(conn)
    assert (k.projects, k.running, k.working, k.waiting, k.idle) == (1, 3, 1, 1, 1)
    assert Q.tray_summary(k) == "3 running · 1 working · 1 waiting for you"


def test_recovery_listing_and_dismiss(env, conn):
    cwd, s = make_project(env["tmp"], "p"), new_sid()
    feed(conn, payload("SessionStart", s, cwd), "2026-12-12T10:00:00.000Z")
    feed(conn, payload("PreToolUse", s, cwd, tool_name="Bash", tool_input={"command": "git push"}, tool_use_id="t"), "2026-12-12T10:00:01.000Z")
    feed(conn, payload("SessionEnd", s, cwd, reason="prompt_input_exit"), "2026-12-12T10:00:02.000Z")
    rec = Q.recovery_candidates(conn)
    assert len(rec) == 1 and rec[0].unknown_ops == 1
    ops = Q.operations_to_verify(conn)
    assert ops[0].description == "git push" and ops[0].side_effect_risk == "external"
    R.dismiss(conn, rec[0].conversation_id)
    assert Q.recovery_candidates(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM audit_events WHERE cause='dismissed by user'").fetchone()[0] == 1
