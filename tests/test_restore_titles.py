"""Restored window names: project name; branch when one project name maps to several folders;
session name when one project has several restored sessions."""
from aiwm.platform.gitinfo import git_branch_of
from aiwm.services.restore import RestoreItem, tab_titles


def _item(project: str, cwd: str, title: str | None = None, session: str = "s1") -> RestoreItem:
    return RestoreItem(conversation_id=1, session_id=session, project=project, cwd=cwd, title=title or project,
                       recovery_state="idle", last_activity=None)


def test_single_session_per_project_uses_project_name_only():
    items = [_item("alpha", "C:/a"), _item("beta", "C:/b")]
    assert tab_titles(items, lambda cwd: "main") == ["alpha", "beta"]


def test_same_project_in_two_folders_gets_branch_and_session_name():
    branches = {"C:/repo-main": "main", "C:/repo-dev": "dev"}
    items = [_item("repo", "C:/repo-main", "feature x", "s1"), _item("repo", "C:/repo-dev", "fix y", "s2"), _item("other", "C:/o")]
    assert tab_titles(items, lambda cwd: branches.get(cwd)) == ["repo (main) \u2014 feature x", "repo (dev) \u2014 fix y", "other"]


def test_two_sessions_in_one_folder_get_their_session_names():
    items = [_item("AI-Terminal", "C:/at", "AI-Terminal", "ebaebf08-aaaa"), _item("AI-Terminal", "C:/at", "ai-agent-starter-kit", "e3f48d27-bbbb")]
    assert tab_titles(items, lambda cwd: "main") == ["AI-Terminal \u2014 ebaebf08", "AI-Terminal \u2014 ai-agent-starter-kit"]


def test_project_prefix_is_not_repeated_in_session_name():
    items = [_item("AI-Terminal", "C:/at", "AI-Terminal ai-agent-starter-kit", "e3f48d27-x"), _item("AI-Terminal", "C:/at", "AI-Terminal", "70bd8619-y")]
    assert tab_titles(items, lambda cwd: "main") == ["AI-Terminal \u2014 ai-agent-starter-kit", "AI-Terminal \u2014 70bd8619"]


def test_no_branch_available_falls_back_to_project_name_plus_session():
    items = [_item("repo", "C:/x", "one", "s1"), _item("repo", "C:/y", "two", "s2")]
    assert tab_titles(items, lambda cwd: None) == ["repo \u2014 one", "repo \u2014 two"]


def test_git_branch_of_non_repo_is_none(tmp_path):
    assert git_branch_of(str(tmp_path)) is None
