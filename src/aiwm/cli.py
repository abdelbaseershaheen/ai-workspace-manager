"""``aiwm`` command line — the Phase 1 operator interface (the Phase 2 UI uses the same services)."""
from __future__ import annotations

import argparse
import json
import sys
import time

from . import paths
from .adapters.claude import hooks_config
from .adapters.claude.discovery import claude_executable, list_live_sessions
from .collector.spool import ingest_spool
from .persistence.db import backup, open_db, quick_check, tx, utc_now
from .platform.eventlog import query_events
from .platform.terminal import launch_in_terminal
from .platform.wintime import process_create_time
from .services import restore as restore_svc
from .services.instance import AlreadyRunning, InstanceLock, register_instance, stop_instance
from .services.reconcile import reconcile


def _conn():
    return open_db(paths.db_path())


def cmd_reconcile(args: argparse.Namespace, instance_id: str | None = None) -> int:
    conn = _conn()
    print(f"db: {paths.db_path()}  integrity: {quick_check(conn)}")
    sp = ingest_spool(conn, paths.spool_dir())
    if any(sp.values()):
        print(f"spool ingested: {sp}")
    live = list_live_sessions()
    rep = reconcile(conn, live, process_create_time, query_events, instance_id)
    print(f"live sessions observed: {len(live)}  executions alive: {rep.alive}  discovered: {len(rep.discovered)}  bound: {len(rep.bound)}")
    for l in rep.lost:
        print(f"  LOST {l['session_id'][:8]}  {l['termination']}  (activity at loss: {l['activity_at_loss']}, unknown ops: {l['unknown_ops']}) -> {l['recovery']}\n       evidence: {l['evidence']}")
    for s in rep.launch_timeouts:
        print(f"  LAUNCH TIMEOUT {s[:8]} - restore did not come up; see recovery center")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    conn = _conn()
    rows = conn.execute(
        "SELECT p.name, c.session_id, c.title, c.activity, c.recovery_state, c.objective, c.last_activity_at, "
        " (SELECT process_state FROM executions e WHERE e.conversation_id=c.id ORDER BY e.id DESC LIMIT 1) AS pstate, "
        " (SELECT termination FROM executions e WHERE e.conversation_id=c.id ORDER BY e.id DESC LIMIT 1) AS term, "
        " (SELECT COUNT(*) FROM operations o WHERE o.conversation_id=c.id AND o.outcome='unknown' AND o.verification='required') AS unk "
        "FROM conversations c JOIN projects p ON p.id=c.project_id WHERE c.archived=0 ORDER BY c.last_activity_at DESC LIMIT ?",
        (args.limit,)).fetchall()
    if args.json:
        print(json.dumps([dict(r) for r in rows], indent=1))
        return 0
    print(f"{'project':<22} {'session':<9} {'process':<8} {'activity':<18} {'recovery':<12} {'unk':>3}  title / objective")
    for r in rows:
        label = (r["title"] or "")[:30] + ("  - " + (r["objective"] or "")[:50] if r["objective"] and not args.no_text else "")
        print(f"{r['name'][:22]:<22} {r['session_id'][:8]:<9} {str(r['pstate'])[:8]:<8} {r['activity']:<18} {r['recovery_state']:<12} {r['unk']:>3}  {label}")
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    conn = _conn()
    # always reconcile first: after a reboot without the monitor running, pre-reboot executions
    # are still recorded as running and would be refused as "already running"
    ingest_spool(conn, paths.spool_dir())
    live_sessions = list_live_sessions()
    rep = reconcile(conn, live_sessions, process_create_time, query_events)
    if rep.lost:
        print(f"reconciled: {len(rep.lost)} session(s) found no longer running")
    if args.ids:
        ids = [r[0] for sid in args.ids for r in conn.execute("SELECT id FROM conversations WHERE session_id LIKE ?", (sid.lower() + "%",))]
    elif args.interrupted:
        ids = restore_svc.interrupted_ids(conn)
    else:
        ids = restore_svc.previous_workspace_ids(conn)
    live = {s.session_id for s in live_sessions}
    items = restore_svc.plan(conn, ids, live, claude_executable())
    if not items:
        print("nothing to restore")
        return 0
    for it in items:
        status = "OK " if it.ok else "-- "
        print(f"{status} {it.project[:20]:<20} {it.session_id[:8]}  {it.title[:40]:<40} recovery={it.recovery_state} unknown_ops={it.unknown_ops}")
        print(f"      cwd: {it.cwd}")
        print(f"      cmd: {' '.join(it.argv) if it.argv else '(none)'}" if it.ok else f"      problems: {'; '.join(it.problems)}")
    if args.dry_run:
        print("\n(dry run - nothing launched)")
        return 0
    ok = [i for i in items if i.ok]
    if len(ok) > 1 and not args.yes:
        if input(f"Open {len(ok)} terminal tabs? [y/N] ").strip().lower() != "y":
            return 1
    for it, res in restore_svc.execute(conn, items, launch_in_terminal):
        print(f"{it.session_id[:8]}: {res}")
    print("Note: interrupted operations are NOT re-run. Verify them inside each conversation.")
    return 0


def cmd_monitor(args: argparse.Namespace) -> int:
    try:
        lock = InstanceLock(paths.aiwm_home() / "manager.lock")
    except AlreadyRunning:
        print("another manager instance is already running", file=sys.stderr)
        return 2
    conn = _conn()
    iid, started, crashed = register_instance(conn)
    if crashed:
        print(f"previous manager instance(s) ended without clean shutdown: {len(crashed)}")
    try:
        cmd_reconcile(args, iid)
        while True:
            time.sleep(args.interval)
            try:
                ingest_spool(conn, paths.spool_dir())
                rep = reconcile(conn, list_live_sessions(), process_create_time, query_events, iid)
                with tx(conn):
                    conn.execute("UPDATE app_instances SET last_seen_at=? WHERE id=?", (utc_now(), iid))
                for l in rep.lost:
                    print(f"{utc_now()} LOST {l['session_id'][:8]} {l['termination']} -> {l['recovery']}")
                for s in rep.discovered:
                    print(f"{utc_now()} discovered {s[:8]}")
            except Exception as e:  # monitor must survive transient failures; surface them
                print(f"{utc_now()} monitor tick failed: {type(e).__name__}: {e}", file=sys.stderr)
    except KeyboardInterrupt:
        pass
    finally:
        stop_instance(conn, iid)
        lock.release()
    return 0


def cmd_hooks(args: argparse.Namespace) -> int:
    if args.action == "status":
        print(json.dumps(hooks_config.status(), indent=1))
    elif args.action == "preview":
        cur, new = hooks_config.preview()
        print(f"settings file: {hooks_config.settings_path()}")
        print(f"collector runtime: {hooks_config.runtime_dir()}  interpreter: {hooks_config.interpreter()}")
        print("current hooks section:\n" + json.dumps(cur, indent=1))
        print("proposed hooks section:\n" + json.dumps(new, indent=1))
    elif args.action == "install":
        b = hooks_config.install()
        print(f"installed. backup: {b}")
    elif args.action == "redeploy":
        print(f"runtime redeployed: {hooks_config.deploy_runtime()} (version {hooks_config.deployed_fingerprint()})")
    elif args.action == "uninstall":
        b = hooks_config.uninstall()
        print(f"uninstalled. backup: {b}" if b else "no manager hooks were installed")
    return 0


def cmd_backup(args: argparse.Namespace) -> int:
    dest = paths.backups_dir() / f"aiwm-{utc_now().replace(':', '').replace('.', '')}.db"
    print(backup(_conn(), dest))
    return 0


def cmd_startup(args: argparse.Namespace) -> int:
    from .platform import startup
    if args.action == "status":
        print(startup.status() or "not registered")
    elif args.action == "enable":
        print("registered:", startup.enable())
    else:
        print("removed" if startup.disable() else "was not registered")
    return 0


def cmd_ui(args: argparse.Namespace) -> int:
    from .ui.app import main as ui_main  # PySide6 only needed for the UI
    return ui_main(["aiwm"] + (["--minimized"] if args.minimized else []))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="aiwm", description="AI Workspace Manager")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("reconcile", help="reconcile recorded sessions with reality; print recovery report")
    s = sub.add_parser("status", help="list conversations and their state")
    s.add_argument("--limit", type=int, default=40)
    s.add_argument("--json", action="store_true")
    s.add_argument("--no-text", action="store_true", help="hide objectives (screen sharing)")
    r = sub.add_parser("restore", help="restore previous workspace (default), interrupted, or given ids")
    r.add_argument("--interrupted", action="store_true")
    r.add_argument("--ids", nargs="+", help="session id prefixes")
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--yes", action="store_true", help="don't ask before opening several tabs")
    m = sub.add_parser("monitor", help="run the heartbeat monitor in the foreground")
    m.add_argument("--interval", type=float, default=12.0)
    h = sub.add_parser("hooks", help="manage Claude Code hook integration")
    h.add_argument("action", choices=["status", "preview", "install", "uninstall", "redeploy"])
    sub.add_parser("backup", help="consistent database backup")
    st = sub.add_parser("startup", help="start-with-Windows registration (per user, reversible)")
    st.add_argument("action", choices=["status", "enable", "disable"])
    u = sub.add_parser("ui", help="start the desktop app (tray + dashboard + monitor)")
    u.add_argument("--minimized", action="store_true")
    args = p.parse_args(argv)
    return {"reconcile": cmd_reconcile, "status": cmd_status, "restore": cmd_restore, "monitor": cmd_monitor,
            "hooks": cmd_hooks, "backup": cmd_backup, "ui": cmd_ui, "startup": cmd_startup}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
