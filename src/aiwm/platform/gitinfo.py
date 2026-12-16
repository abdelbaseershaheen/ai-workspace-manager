"""Read-only git queries used to label restored windows (branch of a checkout)."""
from __future__ import annotations

import subprocess

GIT_TIMEOUT_S = 5


def git_branch_of(cwd: str) -> str | None:
    """Return the checked-out branch name of ``cwd``, or None if it is not a git checkout or HEAD is detached.

    Never raises: a missing git, a timeout or a non-repo folder all yield None.
    """
    try:
        cp = subprocess.run(["git", "-C", cwd, "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True,
                            timeout=GIT_TIMEOUT_S, stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    branch = cp.stdout.strip() if cp.returncode == 0 else ""
    return None if not branch or branch == "HEAD" else branch
