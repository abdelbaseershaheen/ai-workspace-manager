"""Read shutdown/sleep evidence from the Windows System event log (no admin required)."""
from __future__ import annotations

import re
import subprocess
from datetime import datetime, timezone

from ..domain.rules import OsEvent

SHUTDOWN_IDS = (41, 1074, 6008)
_EV = re.compile(r"<EventID[^>]*>(\d+)</EventID>.*?SystemTime='([^']+)'", re.S)


def query_events(since_ms: int, ids: tuple[int, ...] = SHUTDOWN_IDS, timeout_s: float = 10.0) -> list[OsEvent]:
    """Return System-log events with the given ids created at/after ``since_ms``.

    Fails open: returns [] if the log cannot be read (absence of evidence is then classified
    conservatively as 'suspected', never as 'normal').
    """
    since = datetime.fromtimestamp(since_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    idq = " or ".join(f"EventID={i}" for i in ids)
    q = f"*[System[({idq}) and TimeCreated[@SystemTime>='{since}']]]"
    try:
        cp = subprocess.run(["wevtutil", "qe", "System", f"/q:{q}", "/f:xml"], capture_output=True, text=True,
                            timeout=timeout_s, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return []
    out = []
    for m in _EV.finditer(cp.stdout or ""):
        ts = m.group(2).rstrip("Z")
        try:
            dt = datetime.fromisoformat(ts[:26]).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        out.append(OsEvent(int(m.group(1)), int(dt.timestamp() * 1000)))
    return out
