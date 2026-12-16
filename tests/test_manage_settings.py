import json

import pytest
from conftest import make_project, new_sid, payload

from aiwm.collector.ingest import EventContext, ingest
from aiwm.persistence.db import schema_version
from aiwm.services import manage as M
from aiwm.services import queries as Q
from aiwm.services import settings as S


def test_settings_defaults_validation_and_audit(env, conn):
    assert S.get(conn, "heartbeat_s") == 12
    S.set_value(conn, "theme", "dark")
    assert S.get(conn, "theme") == "dark"
    for k, v in (("theme", "neon"), ("heartbeat_s", 1), ("heartbeat_s", True), ("nope", 1), ("notify_lost", "yes")):
        with pytest.raises(S.SettingsError):
            S.set_value(conn, k, v)
    conn.execute("UPDATE settings SET value='{broken' WHERE key='theme'")
    assert S.get(conn, "theme") == "system"  # corrupt -> safe default
    assert conn.execute("SELECT COUNT(*) FROM audit_events WHERE entity='config'").fetchone()[0] == 1


def test_migration_0002_applied(env, conn):
    assert schema_version(conn) >= 2
    assert "user_title" in {r[1] for r in conn.execute("PRAGMA table_info(conversations)")}


def test_add_project_promotes_existing_and_subfolders_join(env, conn):
    root = make_project(env["tmp"], "mono")
    (root / "svc").mkdir()
    s1 = new_sid()
    ingest(conn, json.dumps(payload("SessionStart", s1, root)).encode(), EventContext("2026-12-12T10:00:00.000Z", 1, 1, 0))
    pid = M.add_project(conn, str(root), category="research")
    assert conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 1
    ingest(conn, json.dumps(payload("SessionStart", new_sid(), root / "svc")).encode(), EventContext("2026-12-12T10:00:01.000Z", 2, 1, 0))
    assert conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 1
    p = Q.projects(conn)[0]
    assert p.project_id == pid and p.category == "research" and p.conversations == 2


def test_add_project_rejects_missing_dir(env, conn):
    with pytest.raises(M.ManageError):
        M.add_project(conn, str(env["tmp"] / "nope"))


def test_flags_category_and_monitoring_toggle_takes_effect(env, conn):
    cwd, sid = make_project(env["tmp"], "conf"), new_sid()
    pid = M.add_project(conn, str(cwd))
    M.set_project_flag(conn, pid, "favorite", True)
    M.set_project_flag(conn, pid, "monitoring", False)
    with pytest.raises(M.ManageError):
        M.set_project_flag(conn, pid, "drop table", True)
    assert ingest(conn, json.dumps(payload("SessionStart", sid, cwd)).encode(), EventContext("2026-12-12T10:00:00.000Z", 1, 1, 0)) == "ignored"
    assert Q.projects(conn)[0].favorite


def test_rename_survives_claude_title_updates(env, conn):
    cwd, sid = make_project(env["tmp"], "p"), new_sid()
    ingest(conn, json.dumps(payload("SessionStart", sid, cwd, session_title="auto title")).encode(), EventContext("2026-12-12T10:00:00.000Z", 1, 1, 0))
    cid = conn.execute("SELECT id FROM conversations").fetchone()[0]
    M.rename_conversation(conn, cid, "  My API work  ")
    ingest(conn, json.dumps(payload("UserPromptSubmit", sid, cwd, prompt="x", session_title="new auto")).encode(), EventContext("2026-12-12T10:00:01.000Z", 1, 1, 0))
    assert Q.conversations(conn)[0].title == "My API work"
    M.rename_conversation(conn, cid, "")
    assert Q.conversations(conn)[0].title == "new auto"


def test_new_session_preregistered_then_bound_by_hook(env, conn):
    cwd = make_project(env["tmp"], "p")
    pid = M.add_project(conn, str(cwd))
    sid, argv, run_cwd = M.prepare_new_session(conn, pid, "C:/fake/claude.exe", name="feature x")
    assert argv[:3] == ["C:/fake/claude.exe", "--session-id", sid] and run_cwd == str(cwd)
    ingest(conn, json.dumps(payload("SessionStart", sid, cwd, source="startup")).encode(), EventContext("2026-12-12T10:00:00.000Z", 777, 9, 0))
    ex = conn.execute("SELECT * FROM executions").fetchall()
    assert len(ex) == 1 and ex[0]["pid"] == 777 and ex[0]["process_state"] == "running" and ex[0]["launch_method"] == "manager"
    assert Q.conversations(conn)[0].title == "feature x"


def test_restore_pref_never_excludes(env, conn):
    from aiwm.services import restore as R
    cwd, sid = make_project(env["tmp"], "p"), new_sid()
    ingest(conn, json.dumps(payload("SessionStart", sid, cwd)).encode(), EventContext("2026-12-12T10:00:00.000Z", 1, 1, 0))
    ingest(conn, json.dumps(payload("SessionEnd", sid, cwd, reason="other")).encode(), EventContext("2026-12-12T10:00:01.000Z", 1, 1, 0))
    cid = conn.execute("SELECT id FROM conversations").fetchone()[0]
    M.set_restore_pref(conn, cid, "never")
    assert any("excluded" in p for p in R.plan(conn, [cid], set(), "C:/x/claude.exe")[0].problems)
