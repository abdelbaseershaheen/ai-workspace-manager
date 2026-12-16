"""Classify potential side effects of a tool operation (for recovery verification; never for replay)."""
from __future__ import annotations

import re

_READ_ONLY_TOOLS = frozenset({"Read", "Grep", "Glob", "LS", "WebSearch", "WebFetch", "TodoWrite", "ToolSearch", "NotebookRead"})
_LOCAL_WRITE_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})

_EXTERNAL = re.compile(
    r"(?i)\b(git\s+push|git\s+push|deploy|kubectl|helm|terraform|az\s|aws\s|gcloud|docker\s+(push|run|compose)|"
    r"curl\s.*-X\s*(POST|PUT|PATCH|DELETE)|Invoke-RestMethod|Invoke-WebRequest|scp\s|rsync\s|ssh\s|sftp|"
    r"psql|sqlcmd|mysql\s|mongosh|alembic\s+upgrade|migrate|flyway|liquibase|npm\s+publish|twine\s+upload|"
    r"gh\s+(pr|release|issue)\s+(create|merge|edit|close)|order|trade)"
)
_LOCAL_DESTRUCTIVE = re.compile(r"(?i)\b(rm\s|del\s|Remove-Item|rmdir|git\s+(reset|clean|checkout|stash|rebase|commit)|mv\s|Move-Item)")


def side_effect_risk(tool_name: str | None, command: str | None) -> str:
    """Return 'none' | 'local' | 'external' | 'unknown' for an operation."""
    if tool_name in _READ_ONLY_TOOLS:
        return "none"
    if tool_name in _LOCAL_WRITE_TOOLS:
        return "local"
    if tool_name in ("Bash", "PowerShell") and command:
        if _EXTERNAL.search(command):
            return "external"
        if _LOCAL_DESTRUCTIVE.search(command):
            return "local"
        return "unknown"
    if tool_name and tool_name.startswith("mcp__"):
        return "external"
    return "unknown"
