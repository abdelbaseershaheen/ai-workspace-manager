import pytest

from aiwm.adapters.claude.payload import InvalidPayload, normalize
from aiwm.domain.redact import redact
from aiwm.domain.risk import side_effect_risk


@pytest.mark.parametrize("secret", [
    "sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123",
    "ghp_" + "a" * 36,
    "AKIA" + "B" * 16,
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghij",
])
def test_redacts_known_tokens(secret):
    out = redact(f"use {secret} now")
    assert secret not in out and "REDACTED" in out


def test_redacts_key_value_and_url_password():
    out = redact("PGPASSWORD=hunter2 psql postgres://admin:s3cret@db:5432/x api_key: 'abc123'")
    assert "hunter2" not in out and "s3cret" not in out and "abc123" not in out


def test_truncates():
    assert redact("x" * 1000, 10).startswith("x" * 10) and redact("x" * 1000, 10).endswith("[truncated]")


def test_normalize_valid_pretool():
    ev = normalize({"session_id": "D602F98F-43A7-4508-A557-3FD891F7FD82", "hook_event_name": "PreToolUse", "cwd": "C:\\p",
                    "tool_name": "Bash", "tool_input": {"command": "echo hi"}, "tool_use_id": "toolu_1"})
    assert ev.session_id == "d602f98f-43a7-4508-a557-3fd891f7fd82" and ev.command == "echo hi" and ev.tool_use_id == "toolu_1"


@pytest.mark.parametrize("bad", [{}, [], {"session_id": "nope", "hook_event_name": "Stop"},
                                 {"session_id": "d602f98f-43a7-4508-a557-3fd891f7fd82", "hook_event_name": "rm -rf /"}])
def test_normalize_rejects_malformed(bad):
    with pytest.raises(InvalidPayload):
        normalize(bad)


def test_risk():
    assert side_effect_risk("Read", None) == "none"
    assert side_effect_risk("Edit", None) == "local"
    assert side_effect_risk("Bash", "git push origin main") == "external"
    assert side_effect_risk("Bash", "alembic upgrade head") == "external"
    assert side_effect_risk("Bash", "rm -rf build") == "local"
    assert side_effect_risk("Bash", "pytest -q") == "unknown"
