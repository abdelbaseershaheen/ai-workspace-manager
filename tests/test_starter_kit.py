"""Starter-kit application: copies missing files, strips .template, never overwrites, skips kit docs."""
from __future__ import annotations

from pathlib import Path

import pytest

from aiwm.services import starter_kit as sk

# The real kit is the maintainer's private folder (gitignored, not in the public repo).
REPO_KIT = Path(__file__).resolve().parents[1] / "ai-agent-starter-kit"
needs_repo_kit = pytest.mark.skipif(not (REPO_KIT / "CLAUDE.md").is_file(), reason="private starter kit not present")


def _make_kit(root: Path) -> Path:
    kit = root / "kit"
    (kit / ".claude" / "skills" / "root-cause").mkdir(parents=True)
    (kit / "CLAUDE.md").write_text("claude rules", encoding="utf-8")
    (kit / "AGENT_OPERATING_RULES.md").write_text("method", encoding="utf-8")
    (kit / "SESSION_CONTINUITY.template.md").write_text("continuity", encoding="utf-8")
    (kit / ".claude" / "skills" / "root-cause" / "SKILL.md").write_text("skill", encoding="utf-8")
    (kit / "README.md").write_text("kit docs", encoding="utf-8")
    (kit / "SETUP.md").write_text("kit setup", encoding="utf-8")
    return kit


def test_plan_renames_templates_and_skips_kit_docs(tmp_path: Path) -> None:
    kit = _make_kit(tmp_path)
    targets = [f.target for f in sk.plan(kit)]
    assert "SESSION_CONTINUITY.md" in targets
    assert ".claude/skills/root-cause/SKILL.md" in targets
    assert "CLAUDE.md" in targets
    assert "README.md" not in targets and "SETUP.md" not in targets


def test_apply_copies_missing_files_into_empty_project(tmp_path: Path) -> None:
    kit = _make_kit(tmp_path)
    project = tmp_path / "proj"
    project.mkdir()
    report = sk.apply(project, kit)
    assert (project / "CLAUDE.md").read_text(encoding="utf-8") == "claude rules"
    assert (project / "SESSION_CONTINUITY.md").read_text(encoding="utf-8") == "continuity"
    assert (project / ".claude" / "skills" / "root-cause" / "SKILL.md").exists()
    assert not (project / "README.md").exists()
    assert "CLAUDE.md" in report.created and report.skipped == []


def test_apply_never_overwrites_existing_project_files(tmp_path: Path) -> None:
    kit = _make_kit(tmp_path)
    project = tmp_path / "proj"
    project.mkdir()
    (project / "CLAUDE.md").write_text("the project's own rules", encoding="utf-8")
    report = sk.apply(project, kit)
    assert (project / "CLAUDE.md").read_text(encoding="utf-8") == "the project's own rules"
    assert "CLAUDE.md" in report.skipped
    assert "AGENT_OPERATING_RULES.md" in report.created


def test_second_apply_is_a_no_op(tmp_path: Path) -> None:
    kit = _make_kit(tmp_path)
    project = tmp_path / "proj"
    project.mkdir()
    sk.apply(project, kit)
    again = sk.apply(project, kit)
    assert again.created == [] and len(again.skipped) == len(sk.plan(kit))


def test_missing_lists_absent_targets(tmp_path: Path) -> None:
    kit = _make_kit(tmp_path)
    project = tmp_path / "proj"
    project.mkdir()
    (project / "CLAUDE.md").write_text("x", encoding="utf-8")
    assert "CLAUDE.md" not in sk.missing(project, kit)
    assert "AGENT_OPERATING_RULES.md" in sk.missing(project, kit)


def test_missing_kit_raises(tmp_path: Path) -> None:
    with pytest.raises(sk.StarterKitError):
        sk.plan(tmp_path / "nope")


def test_missing_project_raises(tmp_path: Path) -> None:
    kit = _make_kit(tmp_path)
    with pytest.raises(sk.StarterKitError):
        sk.apply(tmp_path / "no-such-project", kit)


@needs_repo_kit
def test_repo_kit_is_found_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    from aiwm import paths
    monkeypatch.delenv("AIWM_STARTER_KIT", raising=False)
    kit = paths.starter_kit_dir()
    assert (kit / "CLAUDE.md").exists() and (kit / "SESSION_CONTINUITY.template.md").exists()


class _Row:
    def __init__(self, path: str) -> None:
        self.path = path


def test_new_project_notice_fires_only_for_projects_appearing_after_baseline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from aiwm.ui import app as ui_app

    kit = _make_kit(tmp_path)
    old = tmp_path / "old"
    old.mkdir()
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    rows = [_Row(str(old))]
    notices: list[str] = []

    stub = _Stub(kit, notices)
    monkeypatch.setattr(ui_app.Q, "projects", lambda _conn: rows)
    ui_app.App._announce_new_projects(stub)  # first tick: baseline, no notice
    assert notices == []
    rows.append(_Row(str(fresh)))
    ui_app.App._announce_new_projects(stub)
    assert len(notices) == 1 and "fresh" in notices[0][1]
    assert notices[0][2] == f"project:{fresh}"  # clicking it opens that project
    ui_app.App._announce_new_projects(stub)  # already announced
    assert len(notices) == 1


class _Stub:
    """Just enough of App for _announce_new_projects."""

    conn = None

    def __init__(self, kit: Path, notices: list) -> None:
        self.kit, self.notices = kit, notices
        self._known_project_paths = None
        self._kit_warned = False

    def _kit_dir(self) -> Path:
        return self.kit

    def _notify(self, title: str, text: str, **kw) -> None:
        self.notices.append((title, text, kw.get("target")))


def test_missing_kit_is_announced_once_with_a_locate_action(env: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Uses the env fixture: the skipped check is logged, and that log must not be the real one."""
    from aiwm.ui import app as ui_app

    rows = [_Row(str(tmp_path / "old"))]
    notices: list = []
    stub = _Stub(tmp_path / "no-kit-here", notices)
    monkeypatch.setattr(ui_app.Q, "projects", lambda _conn: rows)
    ui_app.App._announce_new_projects(stub)
    rows += [_Row(str(tmp_path / "a")), _Row(str(tmp_path / "b"))]
    ui_app.App._announce_new_projects(stub)
    rows.append(_Row(str(tmp_path / "c")))
    ui_app.App._announce_new_projects(stub)
    assert len(notices) == 1                       # told once, not once per project
    title, text, target = notices[0]
    assert title == "Starter kit not found" and "locate" in text and target == "kit"


def test_configured_kit_folder_is_used_and_env_still_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from aiwm import paths
    monkeypatch.delenv("AIWM_STARTER_KIT", raising=False)
    assert paths.starter_kit_dir(str(tmp_path)) == tmp_path
    monkeypatch.setenv("AIWM_STARTER_KIT", str(tmp_path / "env"))
    assert paths.starter_kit_dir(str(tmp_path)) == tmp_path / "env"


def test_is_kit_needs_claude_md(tmp_path: Path) -> None:
    assert not sk.is_kit(tmp_path)
    assert sk.is_kit(_make_kit(tmp_path))


@needs_repo_kit
def test_real_kit_applies_to_a_fresh_folder(tmp_path: Path) -> None:
    from aiwm import paths
    project = tmp_path / "new-project"
    project.mkdir()
    report = sk.apply(project, paths.starter_kit_dir())
    assert "CLAUDE.md" in report.created
    assert (project / "SESSION_CONTINUITY.md").exists() and (project / "KNOWLEDGE_BASE.md").exists()
    assert sk.missing(project, paths.starter_kit_dir()) == []
