"""Normalise Claude Code hook stdin JSON into a stable internal shape (stdlib only).

Field names verified against Claude Code 2.1.346 payloads captured 2026-12-12
(tests/fixtures/hooks). Unknown/missing fields degrade to None — never raise on extras.
"""
from __future__ import annotations

import re
from collections import namedtuple

_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
MAX_FIELD = 100_000


class InvalidPayload(ValueError):
    """Hook input that cannot be attributed to a session."""


# namedtuple, not dataclass: `dataclasses` imports `inspect` (~35 ms) on the hook's hot path
HookEvent = namedtuple("HookEvent", ['event', 'session_id', 'cwd', 'transcript_path', 'subtype', 'tool_use_id', 'tool_name', 'command', 'file_path', 'prompt', 'title', 'error', 'is_interrupt', 'duration_ms', 'permission_mode', 'model'])


def _s(v: object) -> str | None:
    return v[:MAX_FIELD] if isinstance(v, str) and v else None


def normalize(p: dict) -> HookEvent:
    """Validate and normalise a decoded hook payload.

    Raises:
        InvalidPayload: if session_id or hook_event_name is missing/malformed.
    """
    if not isinstance(p, dict):
        raise InvalidPayload("payload is not an object")
    sid = p.get("session_id")
    ev = p.get("hook_event_name")
    if not isinstance(sid, str) or not _UUID.match(sid):
        raise InvalidPayload("missing/invalid session_id")
    if not isinstance(ev, str) or not ev.isidentifier():
        raise InvalidPayload("missing/invalid hook_event_name")
    ti = p.get("tool_input") if isinstance(p.get("tool_input"), dict) else {}
    subtype = p.get("source") or p.get("reason") or p.get("notification_type") or p.get("trigger")
    dur = p.get("duration_ms")
    return HookEvent(
        event=ev,
        session_id=sid.lower(),
        cwd=_s(p.get("cwd")),
        transcript_path=_s(p.get("transcript_path")),
        subtype=_s(subtype),
        tool_use_id=_s(p.get("tool_use_id")),
        tool_name=_s(p.get("tool_name")),
        command=_s(ti.get("command")),
        file_path=_s(ti.get("file_path") or ti.get("notebook_path") or ti.get("path")),
        prompt=_s(p.get("prompt")),
        title=_s(p.get("session_title")),
        error=_s(p.get("error")),
        is_interrupt=bool(p.get("is_interrupt")),
        duration_ms=int(dur) if isinstance(dur, (int, float)) else None,
        permission_mode=_s(p.get("permission_mode")),
        model=_s(p.get("model")),
    )
