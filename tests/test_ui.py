"""Offscreen UI tests (no window appears). Skipped if PySide6 is not installed."""
import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from conftest import make_project, new_sid, payload  # noqa: E402

from aiwm.collector.ingest import EventContext, ingest  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication(["test"])


def test_refresh_preserves_selection_and_checks_when_rows_reorder(qapp):
    from aiwm.ui.app import _table, checked_keys, fill_table, selected_keys
    t = _table(["", "name"])
    fill_table(t, [["", "a"], ["", "b"], ["", "c"]], [1, 2, 3], checkable=True)
    from PySide6.QtCore import Qt
    t.item(1, 0).setCheckState(Qt.Checked)
    t.selectRow(2)  # key 3
    # monitor tick: order changes and a new row appears on top
    fill_table(t, [["", "d"], ["", "c"], ["", "a"], ["", "b"]], [4, 3, 1, 2], checkable=True)
    assert selected_keys(t) == [3]
    assert checked_keys(t) == [2]


def test_main_window_renders_and_actions_hit_services(env, qapp):
    from aiwm.paths import db_path
    from aiwm.persistence.db import open_db
    from aiwm.ui.app import MainWindow, selected_keys
    conn = open_db(db_path())
    cwd = make_project(env["tmp"], "proj")
    sid = new_sid()
    ingest(conn, json.dumps(payload("SessionStart", sid, cwd)).encode(), EventContext("2026-12-12T10:00:00.000Z", 1, 1, 0))
    ingest(conn, json.dumps(payload("UserPromptSubmit", sid, cwd, prompt="build the parser")).encode(), EventContext("2026-12-12T10:00:01.000Z", 1, 1, 0))
    w = MainWindow(conn, "test-instance")
    assert w.sessions.rowCount() == 1 and w.projects.rowCount() == 1
    w.sessions.selectRow(0)
    assert "build the parser" in w.detail.toPlainText()
    w.projects.selectRow(0)
    w._toggle_flag("favorite")
    assert conn.execute("SELECT favorite FROM projects").fetchone()[0] == 1
    assert selected_keys(w.projects)  # selection survived the refresh after the action
    w.grab()  # paints without error


def test_flow_layout_wraps_and_minimum_is_widest_item(qapp):
    from aiwm.ui.flow_layout import FlowLayout
    from PySide6.QtWidgets import QPushButton, QWidget
    host = QWidget()
    lay = FlowLayout(host, spacing=6)
    buttons = [QPushButton(f"Button {i} with a longer label") for i in range(6)]
    for b in buttons:
        lay.addWidget(b)
    widest = max(b.minimumSizeHint().width() for b in buttons)
    total = sum(b.sizeHint().width() for b in buttons)
    assert widest <= lay.minimumSize().width() < total  # min is at least the widest item, far below the row
    one_row = lay.heightForWidth(total + 100)
    many_rows = lay.heightForWidth(widest + 10)
    assert many_rows > one_row  # narrow width wraps onto more rows


def test_fit_window_size_shrinks_to_screen_and_keeps_preferred_size_on_large_screens():
    from aiwm.ui.app import PREFERRED_WINDOW_SIZE, fit_window_size
    assert fit_window_size(1920, 1080) == PREFERRED_WINDOW_SIZE
    w, h = fit_window_size(1536, 816)  # 1536x864 screen minus a taskbar
    assert w <= 1536 - 40 and h <= 816 - 40
    assert fit_window_size(0, 0) == (0, 0)


def test_main_window_minimum_width_fits_a_narrow_screen(env, qapp):
    from aiwm.paths import db_path
    from aiwm.persistence.db import open_db
    from aiwm.ui.app import MainWindow
    w = MainWindow(open_db(db_path()), "test-narrow")
    # A 1536-px-wide screen (125% scaling) must be able to fit the window.
    assert w.minimumSizeHint().width() <= 1000


def test_projects_tab_detail_pane_fills_on_selection(env, qapp, tmp_path):
    from aiwm.paths import db_path
    from aiwm.persistence.db import open_db
    from aiwm.ui.app import MainWindow
    (tmp_path / "package.json").write_text('{"scripts": {"dev": "vite --port 5999"}}', encoding="utf-8")
    conn = open_db(db_path())
    conn.execute("INSERT INTO projects(name, path, norm_path, created_at, provenance) VALUES (?,?,?,?,?)",
                 ("demo-web", str(tmp_path), str(tmp_path).lower(), "2026-12-13T00:00:00.000Z", "user"))
    conn.commit()
    w = MainWindow(conn, "test-projects-panel")
    rows = [r for r in range(w.projects.rowCount())]
    w.projects.selectRow(rows[0])
    text = w.project_info.toPlainText()
    assert "demo-web" in text and "npm run dev" in text and "5999" in text
    assert w.run_btn.isEnabled() and w.open_ui_btn.isEnabled()


def test_quick_wins_names_empty_states_and_shortcuts(env, qapp):
    from PySide6.QtGui import QKeySequence
    from aiwm.paths import db_path
    from aiwm.persistence.db import open_db
    from aiwm.ui.app import EMPTY_PROJECTS_HTML, EMPTY_SESSIONS_HTML, MainWindow
    w = MainWindow(open_db(db_path()), "test-quick-wins")
    for widget in (w.sessions, w.recovery, w.ops, w.projects, w.project_filter, w.detail, w.project_info):
        assert widget.accessibleName(), type(widget).__name__
    # empty database: the detail panes explain what to do next
    w.sessions.setRowCount(0)
    w._show_detail()
    assert "No sessions yet" in w.detail.toPlainText()
    assert EMPTY_SESSIONS_HTML.startswith("<b>No sessions yet.")
    assert EMPTY_PROJECTS_HTML.startswith("<b>No projects yet.")
    keys = {sc.key().toString() for sc in w._shortcuts}
    assert {QKeySequence("Ctrl+,").toString(), QKeySequence("Ctrl+R").toString(), QKeySequence("Ctrl+N").toString(), "F5"} <= keys


def test_settings_hook_buttons_install_and_remove_with_confirmation(env, qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from aiwm.adapters.claude import hooks_config
    from aiwm.paths import db_path
    from aiwm.persistence.db import open_db
    from aiwm.ui.app import MainWindow
    from aiwm.ui.dialogs import SettingsDialog
    from aiwm.services import settings as S
    conn = open_db(db_path())
    w = MainWindow(conn, "test-instance")
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
    assert w.hooks_action("install") is None                       # cancelled: nothing written
    assert not hooks_config.settings_path().exists()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    dlg = SettingsDialog(S.all_settings(conn), False, hooks_config.status(), w, hooks_action=w.hooks_action)
    assert "Not installed" in dlg.hooks_label.text()
    dlg._run_hooks_action(w.hooks_action, "install")
    assert len(hooks_config.status()["installed_events"]) == len(hooks_config.EVENTS)
    assert "up to date" in dlg.hooks_label.text()
    dlg._run_hooks_action(w.hooks_action, "uninstall")
    assert not hooks_config.status()["installed_events"]
