"""Windows Terminal argv: each restored session must open in its own window."""
from aiwm.adapters.claude.launch import WT_WINDOW, wt_new_tab_argv


def test_default_window_is_new_so_each_session_gets_its_own_window():
    assert WT_WINDOW == "new"
    argv = wt_new_tab_argv("wt.exe", "C:/p", "proj - title", ["claude", "--resume", "x"])
    assert argv[:3] == ["wt.exe", "-w", "new"]
    assert argv[3] == "new-tab"


def test_title_is_sanitised_for_wt_subcommand_separator():
    argv = wt_new_tab_argv("wt.exe", "C:/p", "a;b\"c", ["claude"])
    title = argv[argv.index("--title") + 1]
    assert ";" not in title and '"' not in title


def test_resume_argv_keeps_user_name_and_drops_placeholder():
    from aiwm.adapters.claude.launch import claude_resume_argv, is_placeholder_name
    sid = "74d91729-8864-4d4d-baa5-91af3c5a9e71"
    assert claude_resume_argv("claude", sid, name="cpdr-1-2-5-4c") == ["claude", "--resume", sid, "--name", "cpdr-1-2-5-4c"]
    assert claude_resume_argv("claude", sid, name="Resuming previous session") == ["claude", "--resume", sid]
    assert claude_resume_argv("claude", sid) == ["claude", "--resume", sid]
    assert is_placeholder_name("Resuming previous conversation") and is_placeholder_name(None)
    assert not is_placeholder_name("ai-terminal-33")
