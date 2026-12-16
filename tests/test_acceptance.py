"""Phase 1 acceptance tests (docs/PHASE0_ANALYSIS.md §11) with REAL processes.

Each simulated agent is a real OS process that runs the real collector as its child, exactly
like claude.exe → hook. Liveness uses the real Win32 probe. The real ~/.claude and the user's
real sessions are never touched (AIWM_HOME / CLAUDE_CONFIG_DIR are temp dirs; live-session
discovery is injected).
"""
import json
import sqlite3
import subprocess
import sys
import time

from conftest import BASE_PY, HOOK_ENTRY, SimAgent, make_project, make_transcript, new_sid, payload

from aiwm.adapters.claude.discovery import LiveSession
from aiwm.collector.ingest import EventContext, ingest
from aiwm.collector.spool import ingest_spool
from aiwm.domain.rules import OsEvent
from aiwm.paths import db_path, spool_dir
from aiwm.persistence.db import open_db, utc_now
from aiwm.platform.wintime import process_create_time
from aiwm.services import restore as R
from aiwm.services.reconcile import reconcile

NO_OS_EVENTS = lambda ms: []  # noqa: E731


def rows(conn, sql, *a):
    return conn.execute(sql, a).fetchall()


def test_A1_sessions_bound_to_real_pids(env, conn):
    pa, pb = make_project(env["tmp"], "proj A"), make_project(env["tmp"], "proj-B")
    sids = [new_sid() for _ in range(3)]
    sims = [SimAgent(env["tmp"], [payload("SessionStart", s, cwd, source="startup")]) for s, cwd in zip(sids, [pa, pa, pb])]
    try:
        assert rows(conn, "SELECT COUNT(*) FROM projects")[0][0] == 2
        for sim, sid in zip(sims, sids):
            e = rows(conn, "SELECT e.* FROM executions e JOIN conversations c ON c.id=e.conversation_id WHERE c.session_id=?", sid)[0]
            assert e["pid"] == sim.pid
            assert e["proc_create_ft"] == process_create_time(sim.pid)
            assert e["process_state"] == "running"
        rep = reconcile(conn, [], process_create_time, NO_OS_EVENTS)
        assert rep.alive == 3 and not rep.lost
    finally:
        for s in sims:
            s.kill()


def test_A2_normal_exit(env, conn):
    cwd, sid = make_project(env["tmp"], "p"), new_sid()
    make_transcript(env["cfg"], sid, cwd)
    SimAgent(env["tmp"], [payload("SessionStart", sid, cwd), payload("SessionEnd", sid, cwd, reason="prompt_input_exit")], stay_alive=False)
    rep = reconcile(conn, [], process_create_time, NO_OS_EVENTS)
    e = rows(conn, "SELECT * FROM executions")[0]
    assert e["process_state"] == "exited" and e["termination"] == "normal_exit_confirmed"
    assert rows(conn, "SELECT recovery_state FROM conversations")[0][0] == "not_required"
    assert not rep.lost


def test_A3_killed_mid_tool_is_interrupted_with_unknown_operation(env, conn):
    cwd, sid = make_project(env["tmp"], "p"), new_sid()
    make_transcript(env["cfg"], sid, cwd)
    sim = SimAgent(env["tmp"], [payload("SessionStart", sid, cwd), payload("UserPromptSubmit", sid, cwd, prompt="run migrations"),
                                payload("PreToolUse", sid, cwd, tool_name="Bash", tool_input={"command": "alembic upgrade head"}, tool_use_id="m1")])
    assert rows(conn, "SELECT activity FROM conversations")[0][0] == "executing_tool"
    reconcile(conn, [], process_create_time, NO_OS_EVENTS)  # snapshot while alive
    sim.kill()
    rep = reconcile(conn, [], process_create_time, NO_OS_EVENTS)
    assert len(rep.lost) == 1
    e = rows(conn, "SELECT * FROM executions")[0]
    c = rows(conn, "SELECT * FROM conversations")[0]
    op = rows(conn, "SELECT * FROM operations")[0]
    assert e["process_state"] == "missing" and e["termination"] == "unexpected_termination_suspected"
    assert e["last_activity"] == "executing_tool"
    assert c["activity"] == "interrupted" and c["recovery_state"] == "recommended" and c["objective"] == "run migrations"
    assert op["outcome"] == "unknown" and op["verification"] == "required" and op["side_effect_risk"] == "external"
    assert rows(conn, "SELECT COUNT(*) FROM recovery_records")[0][0] == 1
    # second reconcile is idempotent
    assert not reconcile(conn, [], process_create_time, NO_OS_EVENTS).lost


def test_A3b_os_shutdown_evidence_classifies_cause(env, conn):
    cwd, sid = make_project(env["tmp"], "p"), new_sid()
    make_transcript(env["cfg"], sid, cwd)
    sim = SimAgent(env["tmp"], [payload("SessionStart", sid, cwd)])
    sim.kill()
    shutdown_at = int(time.time() * 1000)
    rep = reconcile(conn, [], process_create_time, lambda ms: [OsEvent(1074, shutdown_at)])
    assert rep.lost[0]["termination"] == "system_shutdown_observed"


def test_A4_manager_restart_while_sessions_live_no_duplicates(env, conn):
    cwd, sid = make_project(env["tmp"], "p"), new_sid()
    sim = SimAgent(env["tmp"], [payload("SessionStart", sid, cwd)])
    try:
        reconcile(conn, [], process_create_time, NO_OS_EVENTS)
        conn.close()  # "manager crashed"
        c2 = open_db(db_path())
        live = [LiveSession(sid, sim.pid, str(cwd), "busy", None, "interactive", process_create_time(sim.pid), "agent_cli")]
        rep = reconcile(c2, live, process_create_time, NO_OS_EVENTS)
        assert rep.alive == 1 and not rep.lost and not rep.discovered
        assert rows(c2, "SELECT COUNT(*) FROM executions")[0][0] == 1
        assert rows(c2, "SELECT activity FROM conversations")[0][0] == "processing"  # agents status=busy filled in
        c2.close()
    finally:
        sim.kill()


def test_A5_pid_reuse_is_not_alive(env, conn):
    cwd, sid = make_project(env["tmp"], "p"), new_sid()
    other = subprocess.Popen([BASE_PY, "-c", "import time; time.sleep(60)"])
    try:
        ingest(conn, json.dumps(payload("SessionStart", sid, cwd)).encode(),
               EventContext(utc_now(), other.pid, process_create_time(other.pid) - 1, 0))  # recorded ft differs
        rep = reconcile(conn, [], process_create_time, NO_OS_EVENTS)
        assert len(rep.lost) == 1
    finally:
        other.kill()


def test_discovery_of_session_started_without_hooks(env, conn):
    cwd, sid = make_project(env["tmp"], "ext"), new_sid()
    proc = subprocess.Popen([BASE_PY, "-c", "import time; time.sleep(60)"])
    try:
        live = [LiveSession(sid, proc.pid, str(cwd), "idle", "named session", "interactive", process_create_time(proc.pid), "registry")]
        rep = reconcile(conn, live, process_create_time, NO_OS_EVENTS)
        assert rep.discovered == [sid]
        c = rows(conn, "SELECT * FROM conversations")[0]
        assert c["title"] == "named session" and c["provenance"] == "agent_cli"
        # stale registry entry (dead pid) is NOT registered
        stale = [LiveSession(new_sid(), 999_999, str(cwd), "idle", None, "interactive", 123, "registry")]
        assert reconcile(conn, live + stale, process_create_time, NO_OS_EVENTS).discovered == []
    finally:
        proc.kill()


def test_A7_restore_plan_and_execute(env, conn):
    pa = make_project(env["tmp"], "alpha")
    gone = make_project(env["tmp"], "gone")
    s_ok, s_live, s_gone, s_notx = new_sid(), new_sid(), new_sid(), new_sid()
    for s, d in ((s_ok, pa), (s_live, pa), (s_gone, gone), (s_notx, pa)):
        if s != s_notx:
            make_transcript(env["cfg"], s, d)
    sims = [SimAgent(env["tmp"], [payload("SessionStart", s, d)]) for s, d in ((s_ok, pa), (s_live, pa), (s_gone, gone), (s_notx, pa))]
    reconcile(conn, [], process_create_time, NO_OS_EVENTS)
    for sim in sims[:1] + sims[2:]:
        sim.kill()
    gone.rename(gone.with_name("gone-moved"))
    reconcile(conn, [], process_create_time, NO_OS_EVENTS)
    try:
        ids = R.previous_workspace_ids(conn)
        assert len(ids) == 4
        items = {i.session_id: i for i in R.plan(conn, ids, {s_live}, "C:/fake/claude.exe")}
        assert items[s_ok].ok and items[s_ok].argv == ["C:/fake/claude.exe", "--resume", s_ok, "--name", "alpha"]
        assert items[s_ok].cwd == str(pa)
        assert any("already running" in p for p in items[s_live].problems)
        assert any("directory unavailable" in p for p in items[s_gone].problems)
        assert any("transcript not found" in p for p in items[s_notx].problems)

        launched = []
        res = R.execute(conn, list(items.values()), lambda cwd, title, argv: launched.append((cwd, argv)) or "fake")
        assert launched == [(str(pa), ["C:/fake/claude.exe", "--resume", s_ok, "--name", "alpha"])]
        assert sum(r.startswith("skipped") for _, r in res) == 3
        c = rows(conn, "SELECT * FROM conversations WHERE session_id=?", s_ok)[0]
        assert c["recovery_state"] == "restoring"
        # a second restore request must refuse (execution is 'starting')
        again = R.plan(conn, [c["id"]], set(), "C:/fake/claude.exe")[0]
        assert not again.ok
        # the resumed claude process reports in → bound + restored, conversation identity kept
        resumed = SimAgent(env["tmp"], [payload("SessionStart", s_ok, pa, source="resume")])
        try:
            c = rows(conn, "SELECT * FROM conversations WHERE session_id=?", s_ok)[0]
            ex = rows(conn, "SELECT * FROM executions WHERE conversation_id=? ORDER BY id", c["id"])
            assert c["recovery_state"] == "restored"
            assert len(ex) == 2 and ex[-1]["launch_method"] == "manager" and ex[-1]["pid"] == resumed.pid
            assert rows(conn, "SELECT COUNT(*) FROM conversations WHERE session_id=?", s_ok)[0][0] == 1
        finally:
            resumed.kill()
    finally:
        sims[1].kill()


def test_A8_locked_db_spools_and_collector_stays_silent(env, conn):
    cwd, sid = make_project(env["tmp"], "p"), new_sid()
    blocker = sqlite3.connect(db_path(), timeout=1)
    blocker.execute("BEGIN EXCLUSIVE")
    try:
        t0 = time.time()
        cp = subprocess.run([sys.executable, "-I", str(HOOK_ENTRY)], input=json.dumps(payload("SessionStart", sid, cwd)).encode(),
                            capture_output=True, timeout=30)
        elapsed = time.time() - t0
    finally:
        blocker.rollback()
        blocker.close()
    assert cp.returncode == 0 and cp.stdout == b"" and cp.stderr == b""
    assert elapsed < 5
    assert len(list(spool_dir().glob("*.json"))) == 1
    assert rows(conn, "SELECT COUNT(*) FROM lifecycle_events")[0][0] == 0
    stats = ingest_spool(conn, spool_dir())
    assert stats["applied"] == 1 and not list(spool_dir().glob("*.json"))
    assert rows(conn, "SELECT COUNT(*) FROM conversations")[0][0] == 1
    # re-ingesting the same event (e.g. crash after commit, before unlink) is a no-op
    assert ingest_spool(conn, spool_dir())["applied"] == 0


def test_collector_silent_and_exit0_on_garbage(env):
    for data in (b"", b"not json", b'{"hook_event_name":"Stop"}', b"\xff\xfe" * 100):
        cp = subprocess.run([sys.executable, "-I", str(HOOK_ENTRY)], input=data, capture_output=True, timeout=30)
        assert cp.returncode == 0 and cp.stdout == b""


def test_concurrent_sessions_write_without_loss(env, conn):
    cwd = make_project(env["tmp"], "p")
    sids = [new_sid() for _ in range(8)]
    procs = []
    for s in sids:
        evs = [payload("SessionStart", s, cwd)] + [payload("PreToolUse", s, cwd, tool_name="Read", tool_use_id=f"t{i}") for i in range(5)]
        f = env["tmp"] / f"c-{s}.json"
        f.write_text(json.dumps(evs), encoding="utf-8")
        procs.append(subprocess.Popen([sys.executable, str(HOOK_ENTRY.parents[3] / "tests" / "sim" / "sim_agent.py"), str(f), "exit", str(HOOK_ENTRY)]))
    for p in procs:
        p.wait(120)
    spooled = ingest_spool(conn, spool_dir())
    assert rows(conn, "SELECT COUNT(*) FROM lifecycle_events")[0][0] == 8 * 6, spooled
    assert rows(conn, "SELECT COUNT(*) FROM operations")[0][0] == 40


def test_A9_cli_restore_after_reboot_without_monitor(env, capsys, monkeypatch):
    """Sessions recorded only by hooks (manager never ran); 'reboot' kills them; the user runs
    `aiwm restore --dry-run` cold. It must reconcile first and offer the pre-reboot workspace."""
    from aiwm import cli
    cwd = make_project(env["tmp"], "proj")
    sids = [new_sid(), new_sid()]
    for s in sids:
        make_transcript(env["cfg"], s, cwd)
    sims = [SimAgent(env["tmp"], [payload("SessionStart", s, cwd)]) for s in sids]
    for sim in sims:
        sim.kill()  # reboot
    monkeypatch.setattr(cli, "list_live_sessions", lambda: [])
    monkeypatch.setattr(cli, "claude_executable", lambda: "C:/fake/claude.exe")
    monkeypatch.setattr(cli, "query_events", lambda ms: [OsEvent(1074, int(time.time() * 1000))])
    assert cli.main(["restore", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "2 session(s) found no longer running" in out
    for s in sids:
        assert f"--resume {s}" in out
    assert "already running" not in out


def test_A10_staggered_ambiguous_ends_keep_full_workspace(env, conn):
    """A terminal window with 3 tabs closes: each fires SessionEnd(reason=other) at a slightly
    different time. The previous workspace must still contain all 3."""
    cwd = make_project(env["tmp"], "p")
    sids = [new_sid() for _ in range(3)]
    for i, s in enumerate(sids):
        ingest(conn, json.dumps(payload("SessionStart", s, cwd)).encode(), EventContext(f"2026-12-12T10:00:0{i}.000Z", 100 + i, 1, 0))
    for i, s in enumerate(sids):
        ingest(conn, json.dumps(payload("SessionEnd", s, cwd, reason="other")).encode(), EventContext(f"2026-12-12T10:01:0{i}.000Z", 100 + i, 1, 0))
    assert len(R.previous_workspace_ids(conn)) == 3


def test_A11_losses_split_across_two_reconciles_keep_full_workspace(env, conn):
    cwd = make_project(env["tmp"], "p")
    sids = [new_sid() for _ in range(3)]
    for s in sids:
        make_transcript(env["cfg"], s, cwd)
    sims = [SimAgent(env["tmp"], [payload("SessionStart", s, cwd)]) for s in sids]
    reconcile(conn, [], process_create_time, NO_OS_EVENTS)
    sims[0].kill()
    reconcile(conn, [], process_create_time, NO_OS_EVENTS)   # slow shutdown: first loss seen alone
    for s in sims[1:]:
        s.kill()
    reconcile(conn, [], process_create_time, NO_OS_EVENTS)
    assert len(R.previous_workspace_ids(conn)) == 3


def test_deliberate_exit_shrinks_workspace(env, conn):
    cwd = make_project(env["tmp"], "p")
    a, b = new_sid(), new_sid()
    ingest(conn, json.dumps(payload("SessionStart", a, cwd)).encode(), EventContext("2026-12-12T10:00:00.000Z", 1, 1, 0))
    ingest(conn, json.dumps(payload("SessionStart", b, cwd)).encode(), EventContext("2026-12-12T10:00:01.000Z", 2, 1, 0))
    ingest(conn, json.dumps(payload("SessionEnd", a, cwd, reason="prompt_input_exit")).encode(), EventContext("2026-12-12T10:00:02.000Z", 1, 1, 0))
    last = conn.execute("SELECT id FROM workspace_snapshots ORDER BY id DESC LIMIT 1").fetchone()[0]
    members = {r[0] for r in conn.execute("SELECT c.session_id FROM workspace_snapshot_members m JOIN conversations c ON c.id=m.conversation_id WHERE snapshot_id=?", (last,))}
    assert members == {b}
