"""Packaged-exe behaviour: launcher dispatch, the frozen hook handler, and the bundled starter kit."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from aiwm import launcher, paths
from aiwm.adapters.claude import hooks_config


def test_collector_flag_runs_collector_and_returns_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    import aiwm.collector.hook_entry as hook_entry
    monkeypatch.setattr(hook_entry, "main", lambda: calls.append("ran"))
    assert launcher.main(["AIWorkspaceManager.exe", "--collector"]) == 0
    assert calls == ["ran"]


def test_collector_swallows_failures_and_still_returns_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    import aiwm.collector.hook_entry as hook_entry

    def boom() -> None:
        raise RuntimeError("db exploded")
    monkeypatch.setattr(hook_entry, "main", boom)
    assert launcher.run_collector() == 0


def test_no_flag_starts_the_ui(monkeypatch: pytest.MonkeyPatch) -> None:
    import aiwm.ui.app as ui_app
    seen: list[list[str]] = []
    monkeypatch.setattr(ui_app, "main", lambda argv: seen.append(list(argv)) or 0)
    assert launcher.main(["AIWorkspaceManager.exe", "--minimized"]) == 0
    assert seen == [["AIWorkspaceManager.exe", "--minimized"]]


def test_frozen_handler_calls_the_exe_with_collector_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Apps\AIWorkspaceManager.exe")
    h = hooks_config.handler()
    assert h["command"] == r"C:\Apps\AIWorkspaceManager.exe" and h["args"] == [launcher.COLLECTOR_FLAG]


def test_frozen_handler_is_recognised_as_ours(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Apps\AIWorkspaceManager.exe")
    assert hooks_config._is_ours(hooks_config.handler())
    assert not hooks_config._is_ours({"command": r"C:\Apps\other.exe", "args": [launcher.COLLECTOR_FLAG]})


def test_source_handler_is_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(sys, "frozen", raising=False)
    h = hooks_config.handler()
    assert h["args"][:2] == ["-I", "-c"]


def test_frozen_starter_kit_comes_from_the_bundle(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("AIWM_STARTER_KIT", raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert paths.starter_kit_dir() == tmp_path / "ai-agent-starter-kit"


def test_release_build_can_exclude_the_starter_kit() -> None:
    import importlib.util
    spec = importlib.util.spec_from_file_location("build_exe", Path(__file__).resolve().parents[1] / "packaging" / "build_exe.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert not any("ai-agent-starter-kit" in a for a in mod.build_command(include_kit=False))


def test_frozen_startup_command_runs_the_exe_minimized(monkeypatch: pytest.MonkeyPatch) -> None:
    from aiwm.platform import startup
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Apps\AIWorkspaceManager.exe")
    assert startup.launch_command() == '"C:\\Apps\\AIWorkspaceManager.exe" --minimized'
