"""Stored conversation names follow Claude's name for every live session; placeholders never win."""
from aiwm.adapters.claude.discovery import LiveSession
from aiwm.services.reconcile import _sync_names

SID = "ebaebf08-9515-4060-bf41-fc106c69d6b9"
NOW = "2026-12-13T10:00:00.000Z"


def _conversation(conn, title):
    conn.execute("INSERT INTO projects(name, path, norm_path, created_at, provenance) VALUES (?,?,?,?,?)",
                 ("AI-Terminal", "C:/at", "c:/at", NOW, "user"))
    pid = conn.execute("SELECT id FROM projects WHERE name='AI-Terminal'").fetchone()[0]
    conn.execute("INSERT INTO conversations(session_id, project_id, original_cwd, current_cwd, title, created_at, last_activity_at, activity, activity_at, provenance) "
                 "VALUES (?,?,?,?,?,?,?,?,?,?)", (SID, pid, "C:/at", "C:/at", title, NOW, NOW, "idle", NOW, "agent_cli"))
    conn.commit()


def _live(name):
    return LiveSession(session_id=SID, pid=1, cwd="C:/at", status="idle", name=name, kind="interactive", proc_create_ft=None, source="agent_cli")


def _title(conn):
    return conn.execute("SELECT title FROM conversations WHERE session_id=?", (SID,)).fetchone()[0]


def test_hook_tracked_session_gets_claudes_new_name(conn):
    _conversation(conn, None)
    assert _sync_names(conn, [_live("ai-terminal-33")], NOW) == 1
    assert _title(conn) == "ai-terminal-33"


def test_rename_replaces_older_name(conn):
    _conversation(conn, "old name")
    _sync_names(conn, [_live("new name")], NOW)
    assert _title(conn) == "new name"


def test_placeholder_does_not_replace_user_name(conn):
    _conversation(conn, "ai-terminal-33")
    assert _sync_names(conn, [_live("Resuming previous session")], NOW) == 0
    assert _title(conn) == "ai-terminal-33"


def test_stored_placeholder_is_cleared(conn):
    _conversation(conn, "Resuming previous conversation")
    _sync_names(conn, [_live("Resuming previous conversation")], NOW)
    assert _title(conn) is None


def test_unknown_session_is_ignored(conn):
    _conversation(conn, "x")
    other = LiveSession(session_id="00000000-0000-0000-0000-000000000000", pid=2, cwd="C:/z", status=None, name="n", kind=None, proc_create_ft=None, source="agent_cli")
    assert _sync_names(conn, [other], NOW) == 0
