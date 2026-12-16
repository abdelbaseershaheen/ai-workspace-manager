"""Build Claude Code / Windows Terminal launch argv (no shell strings — argv lists only)."""
from __future__ import annotations

import re
import uuid

_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
# "new" = each launch opens its own Windows Terminal window. A shared name (e.g. "aiwm")
# put every restored session as a tab in one window.
WT_WINDOW = "new"


def _check_uuid(sid: str) -> str:
    s = sid.lower()
    if not _UUID.match(s):
        raise ValueError(f"not a session uuid: {sid!r}")
    return s


# Names Claude assigns itself when a session is resumed. They must never replace a name the user set.
PLACEHOLDER_NAME_PREFIXES = ("Resuming previous",)


def is_placeholder_name(name: str | None) -> bool:
    """True if ``name`` is one of Claude's automatic resume placeholders rather than a user-chosen name."""
    return not name or name.startswith(PLACEHOLDER_NAME_PREFIXES)


def claude_resume_argv(claude_exe: str, session_id: str, name: str | None = None) -> list[str]:
    """Exact-conversation resume. Never ``--continue`` (could pick another conversation).

    With ``name``, ``--name`` keeps the user's name on the resumed session instead of a placeholder.
    """
    argv = [claude_exe, "--resume", _check_uuid(session_id)]
    if name and not is_placeholder_name(name):
        argv += ["--name", _safe_title(name)]
    return argv


def claude_new_argv(claude_exe: str, session_id: str | None = None, name: str | None = None) -> tuple[list[str], str]:
    """New conversation with a pre-assigned id so the manager knows its identity up-front."""
    sid = _check_uuid(session_id) if session_id else str(uuid.uuid4())
    argv = [claude_exe, "--session-id", sid]
    if name:
        argv += ["--name", _safe_title(name)]
    return argv, sid


def _safe_title(t: str) -> str:
    # ';' separates wt subcommands; strip control chars and quotes
    return re.sub(r'[;\x00-\x1f"]', " ", t).strip()[:80] or "claude"


def wt_new_tab_argv(wt_exe: str, cwd: str, title: str, command: list[str], window: str = WT_WINDOW) -> list[str]:
    """``wt -w <window> new-tab -d <cwd> --title <t> -- <command...>``."""
    return [wt_exe, "-w", window, "new-tab", "-d", cwd, "--title", _safe_title(title), "--", *command]
