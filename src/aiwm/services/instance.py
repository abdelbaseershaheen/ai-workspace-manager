"""Manager single-instance lock + app instance records (detects manager crashes)."""
from __future__ import annotations

import msvcrt
import os
import sqlite3
import uuid
from pathlib import Path

from ..persistence.db import tx, utc_now
from ..platform.wintime import boot_time_ms, is_same_process_alive, process_create_time


class AlreadyRunning(Exception):
    """Another manager instance holds the lock."""


class InstanceLock:
    """Exclusive byte-range lock on a file, held for the process lifetime (released by the OS on crash)."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._f = open(path, "a+b")
        try:
            self._f.seek(0)
            msvcrt.locking(self._f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as e:
            self._f.close()
            raise AlreadyRunning(str(path)) from e

    def release(self) -> None:
        try:
            self._f.seek(0)
            msvcrt.locking(self._f.fileno(), msvcrt.LK_UNLCK, 1)
        finally:
            self._f.close()


def register_instance(conn: sqlite3.Connection) -> tuple[str, str, list[str]]:
    """Record this manager instance; mark dead predecessors that never stopped cleanly.
    Returns (instance_id, started_at, crashed_predecessor_ids)."""
    iid, now, pid = str(uuid.uuid4()), utc_now(), os.getpid()
    crashed = []
    with tx(conn):
        for r in conn.execute("SELECT id, pid, proc_create_ft FROM app_instances WHERE stopped_at IS NULL").fetchall():
            if not is_same_process_alive(r["pid"], r["proc_create_ft"]):
                conn.execute("UPDATE app_instances SET stopped_at=?, end_state='crashed_detected' WHERE id=?", (now, r["id"]))
                crashed.append(r["id"])
        conn.execute("INSERT INTO app_instances(id, pid, proc_create_ft, boot_ms, started_at, last_seen_at) VALUES (?,?,?,?,?,?)",
                     (iid, pid, process_create_time(pid), boot_time_ms(), now, now))
    return iid, now, crashed


def stop_instance(conn: sqlite3.Connection, iid: str) -> None:
    with tx(conn):
        conn.execute("UPDATE app_instances SET stopped_at=?, end_state='clean' WHERE id=?", (utc_now(), iid))
