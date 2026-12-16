"""Claude Code hook entry point. Configured as:  <python> -I <this file>

Contract (critical — this runs inside every Claude Code session):
  * never writes to stdout (stdout on SessionStart/UserPromptSubmit is injected into context)
  * always exits 0 (exit 2 would BLOCK Claude's action)
  * never calls the network, never spawns Claude, finishes in ~100 ms
  * on DB failure the event is spooled to disk; on any failure an error line goes to the log
"""
from __future__ import annotations

import os
import sys

_SRC = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

MAX_STDIN = 4 * 1024 * 1024
HOOK_DB_TIMEOUT_MS = 700


def main() -> None:
    sys.stdout = open(os.devnull, "w")  # belt and braces: nothing may reach Claude's context
    raw = b""
    ctx = None
    try:
        from aiwm.collector.ingest import EventContext, ingest
        from aiwm.paths import db_path, spool_dir
        from aiwm.persistence.db import open_db, utc_now
        from aiwm.platform.wintime import boot_time_ms, process_create_time

        raw = sys.stdin.buffer.read(MAX_STDIN)
        ppid = os.getppid()
        ctx = EventContext(received_at=utc_now(), claude_pid=ppid, proc_create_ft=process_create_time(ppid), boot_ms=boot_time_ms())
        try:
            conn = open_db(db_path(), busy_timeout_ms=HOOK_DB_TIMEOUT_MS)
            try:
                ingest(conn, raw, ctx)
            finally:
                conn.close()
        except Exception as db_err:  # sqlite3.Error, PersistenceError, OSError...
            import sqlite3
            from aiwm.persistence.db import PersistenceError
            if isinstance(db_err, (sqlite3.Error, PersistenceError, OSError)):
                from aiwm.collector.spool import spool_event
                spool_event(spool_dir(), raw, ctx)
                _log(f"db write failed, spooled: {type(db_err).__name__}: {db_err}")
            else:
                raise
    except Exception as e:  # invalid payload or bug: log, never disturb Claude
        _log(f"hook error: {type(e).__name__}: {e}")


def _log(msg: str) -> None:
    try:
        from aiwm.paths import log_dir
        from aiwm.persistence.db import utc_now
        d = log_dir()
        d.mkdir(parents=True, exist_ok=True)
        with open(d / "collector.log", "a", encoding="utf-8") as f:
            f.write(f"{utc_now()} pid={os.getpid()} {msg}\n")
    except Exception:
        pass


if __name__ == "__main__":
    try:
        main()
    finally:
        os._exit(0)
