"""Docker CLI queries (read-only). Never raises: failures come back as a readable error string."""
from __future__ import annotations

import json
import subprocess

COMPOSE_TIMEOUT_S = 15


def compose_config(folder: str) -> tuple[dict | None, str | None]:
    """Resolved compose configuration of ``folder``.

    Returns:
        ``(config, None)`` on success, or ``(None, message)`` where message is the first line docker printed
        (for example a missing ``${VAR:?...}`` variable), or why docker could not run at all.
    """
    try:
        cp = subprocess.run(["docker", "compose", "config", "--format", "json"], cwd=folder, capture_output=True,
                            text=True, timeout=COMPOSE_TIMEOUT_S, stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.SubprocessError) as e:
        return None, f"docker not available: {e}"
    if cp.returncode != 0:
        first = next((line.strip() for line in (cp.stderr or "").splitlines() if line.strip()), "docker compose config failed")
        return None, first
    try:
        data = json.loads(cp.stdout)
    except ValueError:
        return None, "docker compose config returned unreadable output"
    return (data, None) if isinstance(data, dict) else (None, "docker compose config returned unexpected output")
