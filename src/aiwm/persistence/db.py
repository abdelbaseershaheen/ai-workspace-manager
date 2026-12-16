"""SQLite connection + versioned migrations (stdlib only — imported by the hook collector)."""
from __future__ import annotations

import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).with_name("migrations")
BUSY_TIMEOUT_MS = 2000  # hook budget: SessionEnd hooks share 1.5 s; collector overrides lower


class PersistenceError(Exception):
    """Raised when the database cannot be opened, migrated, or written."""


def utc_now() -> str:
    """Current UTC time as ISO-8601 with milliseconds and 'Z'."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def iso_to_ms(ts: str | None) -> int | None:
    """Convert our ISO-8601 'Z' timestamp to epoch milliseconds."""
    if not ts:
        return None
    return int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp() * 1000)


def connect(db_path: Path, busy_timeout_ms: int = BUSY_TIMEOUT_MS) -> sqlite3.Connection:
    """Open the database in WAL mode with durable settings. Autocommit off; use ``with conn:``."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = sqlite3.connect(db_path, timeout=busy_timeout_ms / 1000, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")   # durability over speed: power loss is the use case
        conn.execute("PRAGMA foreign_keys=ON")
    except sqlite3.Error as e:
        raise PersistenceError(f"cannot open database {db_path}: {e}") from e
    return conn


def schema_version(conn: sqlite3.Connection) -> int:
    """Return applied schema version (PRAGMA user_version)."""
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def available_migrations() -> list[tuple[int, Path]]:
    """Sorted (version, path) of migration files named NNNN_*.sql."""
    out = []
    for p in MIGRATIONS_DIR.glob("*.sql"):
        out.append((int(p.name.split("_", 1)[0]), p))
    return sorted(out)


def migrate(conn: sqlite3.Connection) -> int:
    """Apply pending migrations, each atomically. Returns the resulting version."""
    current = schema_version(conn)
    for version, path in available_migrations():
        if version <= current:
            continue
        sql = path.read_text(encoding="utf-8")
        try:
            conn.execute("BEGIN IMMEDIATE")
            # re-check under the write lock: another process may have migrated meanwhile
            if schema_version(conn) >= version:
                conn.execute("ROLLBACK")
                continue
            for stmt in _split_sql(sql):
                conn.execute(stmt)
            conn.execute(f"PRAGMA user_version={version}")
            conn.execute("COMMIT")
        except sqlite3.Error as e:
            conn.execute("ROLLBACK")
            raise PersistenceError(f"migration {path.name} failed: {e}") from e
        current = version
    return current


def _split_sql(sql: str) -> list[str]:
    """Split a migration script into statements (no semicolons inside our DDL literals)."""
    lines = [l for l in sql.splitlines() if not l.strip().startswith("--")]
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]


def open_db(db_path: Path, busy_timeout_ms: int = BUSY_TIMEOUT_MS) -> sqlite3.Connection:
    """Connect and ensure the schema is current."""
    migrations = available_migrations()
    if not migrations:  # a build without its migration files must fail loudly, not with an index error
        raise PersistenceError(f"no schema migrations found in {MIGRATIONS_DIR}")
    conn = connect(db_path, busy_timeout_ms)
    if schema_version(conn) < migrations[-1][0]:
        migrate(conn)
    return conn


def quick_check(conn: sqlite3.Connection) -> str:
    """Run PRAGMA quick_check; returns 'ok' or the first problem."""
    return str(conn.execute("PRAGMA quick_check").fetchone()[0])


def backup(conn: sqlite3.Connection, dest: Path) -> Path:
    """Consistent online backup using the SQLite backup API (WAL-safe)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    target = sqlite3.connect(tmp)
    try:
        conn.backup(target)
    finally:
        target.close()
    os.replace(tmp, dest)
    return dest


def audit(conn: sqlite3.Connection, entity: str, entity_id: object, field: str, old: object, new: object, cause: str, provenance: str) -> None:
    """Append an audit row (call inside the same transaction as the change)."""
    conn.execute(
        "INSERT INTO audit_events(at, entity, entity_id, field, old, new, cause, provenance) VALUES (?,?,?,?,?,?,?,?)",
        (utc_now(), entity, str(entity_id), field, None if old is None else str(old), None if new is None else str(new), cause, provenance),
    )


from contextlib import contextmanager
from typing import Iterator


@contextmanager
def tx(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Atomic write transaction (BEGIN IMMEDIATE … COMMIT/ROLLBACK). Connections are opened in
    autocommit mode, so plain ``with conn:`` would NOT group statements — always use this."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
