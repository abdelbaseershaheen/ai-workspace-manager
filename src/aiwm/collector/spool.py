"""Fallback spool for hook events that could not be written to SQLite (stdlib only).

One file per event, written atomically (tmp + os.replace) so a crash mid-write never leaves a
partial record that looks complete. Files hold the raw payload until ingested, then are deleted.
"""
from __future__ import annotations

import base64
import json
import os
import sqlite3
from pathlib import Path

from .ingest import EventContext, dedupe_key, ingest


def spool_event(spool: Path, raw: bytes, ctx: EventContext) -> Path:
    """Persist an event for later ingestion; returns the spool file path."""
    spool.mkdir(parents=True, exist_ok=True)
    try:
        payload = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        payload = {}
    rec = {
        "key": dedupe_key(raw, payload, ctx.received_at),
        "raw_b64": base64.b64encode(raw).decode(),
        "ctx": ctx._asdict(),
    }
    name = f"{ctx.received_at.replace(':', '').replace('.', '')}_{os.getpid()}"
    tmp = spool / (name + ".tmp")
    final = spool / (name + ".json")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, final)
    return final


def ingest_spool(conn: sqlite3.Connection, spool: Path) -> dict[str, int]:
    """Apply all spooled events in arrival order; delete each after its transaction commits.

    Malformed files are moved to ``spool/bad`` (never silently dropped). Returns counters.
    """
    stats = {"applied": 0, "duplicate": 0, "ignored": 0, "bad": 0}
    if not spool.is_dir():
        return stats
    for f in sorted(spool.glob("*.json")):
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
            raw = base64.b64decode(rec["raw_b64"])
            ctx = EventContext(**rec["ctx"])
            res = ingest(conn, raw, ctx, key=rec["key"])
            stats[res] += 1
            f.unlink()
        except sqlite3.Error:
            raise  # DB still unavailable: leave the spool intact
        except Exception:
            bad = spool / "bad"
            bad.mkdir(exist_ok=True)
            os.replace(f, bad / f.name)
            stats["bad"] += 1
    for t in spool.glob("*.tmp"):  # interrupted writes: incomplete by construction
        bad = spool / "bad"
        bad.mkdir(exist_ok=True)
        os.replace(t, bad / t.name)
    return stats
