import json

import pytest

from aiwm.adapters.claude import hooks_config as H

FOREIGN = {"type": "command", "command": "node", "args": ["C:/x/my-hook.js"]}


def write_settings(env, data):
    p = env["cfg"] / "settings.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


def test_install_preserves_everything_else_and_is_idempotent(env):
    orig = {"model": "opus", "permissions": {"allow": ["Bash(git *)"]}, "env": {"X": "1"},
            "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [FOREIGN]}]}}
    p = write_settings(env, orig)
    backup = H.install()
    assert backup is not None and json.loads(backup.read_text(encoding="utf-8")) == orig
    s1 = json.loads(p.read_text(encoding="utf-8"))
    assert {k: v for k, v in s1.items() if k != "hooks"} == {k: v for k, v in orig.items() if k != "hooks"}
    assert {"matcher": "Bash", "hooks": [FOREIGN]} in s1["hooks"]["PreToolUse"]
    assert H.status()["missing_events"] == [] and H.status()["runtime_ok"]
    H.install()
    s2 = json.loads(p.read_text(encoding="utf-8"))
    assert s1 == s2  # no duplicate handlers


def test_uninstall_restores_original_exactly(env):
    orig = {"theme": "dark", "hooks": {"Stop": [{"hooks": [FOREIGN]}]}}
    p = write_settings(env, orig)
    H.install()
    H.uninstall()
    assert json.loads(p.read_text(encoding="utf-8")) == orig


def test_install_on_missing_settings_and_clean_uninstall(env):
    H.install()
    p = env["cfg"] / "settings.json"
    assert set(json.loads(p.read_text(encoding="utf-8"))["hooks"]) == set(H.EVENTS)
    H.uninstall()
    assert json.loads(p.read_text(encoding="utf-8")) == {}


def test_refuses_to_touch_invalid_json(env):
    p = env["cfg"] / "settings.json"
    p.write_text('{"model": "opus",}', encoding="utf-8")  # trailing comma
    with pytest.raises(H.HookConfigError):
        H.install()
    assert p.read_text(encoding="utf-8") == '{"model": "opus",}'


def test_handler_is_exec_form_with_isolated_base_interpreter(env):
    h = H.handler()
    assert h["args"][:2] == ["-I", "-c"] and "hook_entry.py" in h["args"][2] and "os._exit(0)" in h["args"][2]
    assert "Scripts" not in h["command"]  # not the venv launcher
    assert h["timeout"] == H.HOOK_TIMEOUT_S


def test_deployed_runtime_runs_standalone(env):
    import subprocess, sys
    H.deploy_runtime()
    cp = subprocess.run([H.interpreter(), "-I", str(H.hook_script())],
                        input=b'{"session_id":"d602f98f-43a7-4508-a557-3fd891f7fd82","hook_event_name":"SessionStart","cwd":"C:\\\\"}',
                        capture_output=True, timeout=30)
    assert cp.returncode == 0 and cp.stdout == b""
    from aiwm.paths import db_path
    from aiwm.persistence.db import open_db
    c = open_db(db_path())
    assert c.execute("SELECT COUNT(*) FROM lifecycle_events").fetchone()[0] == 1


def test_handler_exits_0_when_runtime_missing(env):
    import shutil, subprocess
    H.deploy_runtime()
    shutil.rmtree(H.runtime_dir())
    h = H.handler()
    cp = subprocess.run([h["command"], *h["args"]], input=b'{"session_id":"d602f98f-43a7-4508-a557-3fd891f7fd82","hook_event_name":"PreToolUse"}',
                        capture_output=True, timeout=30)
    assert cp.returncode == 0 and cp.stdout == b""
