"""Live-session discovery and transcript location for Claude Code.

Primary source: ``claude agents --json`` (documented CLI). Corroboration: the undocumented
session registry ``<config>/sessions/<pid>.json`` which also carries ``procStart`` (FILETIME).
NEVER read ``sessions/*.key`` or ``.credentials.json``.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from ...paths import claude_config_dir


@dataclass(frozen=True)
class LiveSession:
    session_id: str
    pid: int
    cwd: str
    status: str | None          # busy | idle | None
    name: str | None
    kind: str | None            # interactive | bg | ...
    proc_create_ft: int | None  # from registry; None if unavailable
    source: str                 # agent_cli | registry


class DiscoveryError(Exception):
    """Live discovery unavailable (claude missing, CLI failure, unparseable output)."""


def claude_executable() -> str | None:
    """Absolute path of the claude executable, or None."""
    return shutil.which("claude")


def list_live_via_cli(timeout_s: float = 10.0) -> list[dict]:
    """Run ``claude agents --json``; returns its list. Raises DiscoveryError on failure."""
    exe = claude_executable()
    if not exe:
        raise DiscoveryError("claude executable not found on PATH")
    try:
        cp = subprocess.run([exe, "agents", "--json"], capture_output=True, timeout=timeout_s, stdin=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as e:
        raise DiscoveryError(f"claude agents failed: {e}") from e
    if cp.returncode != 0:
        raise DiscoveryError(f"claude agents exit {cp.returncode}")
    try:
        data = json.loads(cp.stdout.decode("utf-8", errors="replace"))
    except ValueError as e:
        raise DiscoveryError("claude agents returned non-JSON") from e
    if not isinstance(data, list):
        raise DiscoveryError("claude agents JSON is not a list")
    return data


def read_registry(config_dir: Path | None = None) -> dict[int, dict]:
    """Parse ``sessions/<pid>.json`` files (tolerant: unreadable files skipped). Keyed by pid."""
    d = (config_dir or claude_config_dir()) / "sessions"
    out: dict[int, dict] = {}
    if not d.is_dir():
        return out
    for f in d.glob("*.json"):  # *.key files deliberately never matched
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
            out[int(rec["pid"])] = rec
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return out


def _ft(v: object) -> int | None:
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def list_live_sessions(config_dir: Path | None = None, cli_rows: list[dict] | None = None) -> list[LiveSession]:
    """Merge CLI rows and registry. CLI wins for status/name; registry supplies procStart.

    If the CLI fails, falls back to the registry alone (each row then still needs a liveness
    probe by the caller — registry files can be stale after a crash).
    """
    reg = read_registry(config_dir)
    rows: list[dict]
    source = "agent_cli"
    if cli_rows is None:
        try:
            rows = list_live_via_cli()
        except DiscoveryError:
            rows, source = list(reg.values()), "registry"
    else:
        rows = cli_rows
    out = []
    for r in rows:
        try:
            pid = int(r["pid"])
            sid = str(r["sessionId"]).lower()
        except (KeyError, TypeError, ValueError):
            continue
        rr = reg.get(pid, {})
        out.append(LiveSession(
            session_id=sid, pid=pid, cwd=str(r.get("cwd") or rr.get("cwd") or ""),
            status=r.get("status") or rr.get("status"), name=r.get("name") or rr.get("name"),
            kind=r.get("kind") or rr.get("kind"),
            proc_create_ft=_ft(rr.get("procStart")) if str(rr.get("sessionId", "")).lower() == sid else None,
            source=source,
        ))
    return out


def find_transcript(session_id: str, hint: str | None = None, config_dir: Path | None = None) -> Path | None:
    """Locate a session transcript. Uses the recorded path first, then searches
    ``projects/*/<id>.jsonl`` (does not depend on decoding the ambiguous directory names)."""
    if hint:
        p = Path(hint)
        if p.is_file():
            return p
    base = (config_dir or claude_config_dir()) / "projects"
    if not base.is_dir():
        return None
    for p in base.glob(f"*/{session_id}.jsonl"):
        return p
    return None
