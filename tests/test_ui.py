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


def test_second_launch_activates_the_running_instance(qapp):
    """Real shape: the running app (this process) serves; a second launch (another process) asks."""
    import subprocess
    import sys
    import time
    import uuid

    from aiwm.ui.single_instance import ActivationServer
    name = "aiwm-test-" + uuid.uuid4().hex[:8]
    client = ("import sys; from PySide6.QtCore import QCoreApplication; app = QCoreApplication([]); "
              "from aiwm.ui.single_instance import notify_running_instance; "
              f"sys.exit(0 if notify_running_instance({name!r}) else 3)")
    env = {**os.environ, "PYTHONPATH": "src"}

    def ask() -> subprocess.Popen:
        return subprocess.Popen([sys.executable, "-c", client], env=env)

    nobody = ask()                                          # nobody listening: caller falls back
    assert nobody.wait(30) == 3
    server = ActivationServer(name)
    hits = []
    server.activate.connect(lambda: hits.append(1))
    proc = ask()
    deadline = time.time() + 30
    while (proc.poll() is None or not hits) and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    server.close()
    assert proc.returncode == 0 and hits == [1]


def test_activation_name_differs_per_data_folder(monkeypatch, tmp_path):
    from aiwm.ui.single_instance import server_name
    monkeypatch.setenv("AIWM_HOME", str(tmp_path / "a"))
    a = server_name()
    monkeypatch.setenv("AIWM_HOME", str(tmp_path / "b"))
    assert server_name() != a


def test_closing_the_window_hides_to_tray_and_says_so_once(env, qapp, monkeypatch):
    from types import SimpleNamespace

    from PySide6.QtWidgets import QSystemTrayIcon

    from aiwm.paths import db_path
    from aiwm.persistence.db import open_db
    from aiwm.ui.app import App, MainWindow
    conn = open_db(db_path())
    w = MainWindow(conn, "test-close")
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))
    emitted = []
    w.hidden_to_tray.connect(lambda: emitted.append(1))
    w.show()
    w.close()
    assert emitted == [1] and not w.isVisible()             # closed = hidden, app keeps running

    messages = []
    fake = SimpleNamespace(conn=conn, tray=SimpleNamespace(showMessage=lambda *a: messages.append(a[0])))
    App._on_hidden_to_tray(fake)
    App._on_hidden_to_tray(fake)
    assert messages == ["AI Workspace Manager is still running"]   # once, persisted


def _kit(root):
    kit = root / "my-kit"
    kit.mkdir()
    (kit / "CLAUDE.md").write_text("# rules", encoding="utf-8")
    return kit


def test_apply_without_a_kit_offers_to_locate_it_and_remembers(env, qapp, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QMessageBox

    from aiwm.paths import db_path
    from aiwm.persistence.db import open_db
    from aiwm.services import settings as S
    from aiwm.ui.app import MainWindow
    monkeypatch.setenv("AIWM_STARTER_KIT", "")  # no env override: the setting decides
    conn = open_db(db_path())
    project = tmp_path / "proj"
    project.mkdir()
    from aiwm.services import manage as M
    M.add_project(conn, str(project))
    S.set_value(conn, "starter_kit_dir", str(tmp_path / "nowhere"))
    w = MainWindow(conn, "test-instance")
    w.refresh()
    w.projects.selectRow(0)
    kit = _kit(tmp_path)
    asked: list[str] = []
    monkeypatch.setattr(w, "_ask_yes", lambda text: asked.append(text) or True)
    picks = iter([str(tmp_path), str(kit)])            # first a wrong folder, then the kit
    monkeypatch.setattr(w, "_pick_folder", lambda _title: next(picks))
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    w._apply_golden_rules()
    assert "nowhere" in asked[0]                         # told where it looked
    assert "does not contain a CLAUDE.md" in asked[1]    # wrong folder rejected, asked again
    assert S.get(conn, "starter_kit_dir") == str(kit)    # remembered
    assert (project / "CLAUDE.md").read_text(encoding="utf-8") == "# rules"


def test_cancelling_locate_changes_nothing(env, qapp, monkeypatch, tmp_path):
    from aiwm.paths import db_path
    from aiwm.persistence.db import open_db
    from aiwm.services import settings as S
    from aiwm.ui.app import MainWindow
    conn = open_db(db_path())
    w = MainWindow(conn, "test-instance")
    monkeypatch.setattr(w, "_ask_yes", lambda text: False)
    monkeypatch.setattr(w, "_pick_folder", lambda _t: pytest.fail("no picker after No"))
    assert w.locate_kit("missing") is None
    assert S.get(conn, "starter_kit_dir") == ""


def test_settings_dialog_shows_and_returns_the_kit_folder(env, qapp, tmp_path):
    from aiwm.adapters.claude import hooks_config
    from aiwm.paths import db_path
    from aiwm.persistence.db import open_db
    from aiwm.services import settings as S
    from aiwm.ui.dialogs import SettingsDialog
    conn = open_db(db_path())
    dlg = SettingsDialog(S.all_settings(conn), False, hooks_config.status())
    dlg.kit_dir.setText(str(tmp_path / "nowhere"))
    assert "No starter kit found" in dlg.kit_label.text()
    kit = _kit(tmp_path)
    dlg.kit_dir.setText(str(kit))
    assert "Using:" in dlg.kit_label.text()
    assert dlg.values()["starter_kit_dir"] == str(kit)
    S.set_value(conn, "starter_kit_dir", dlg.values()["starter_kit_dir"])
    with pytest.raises(S.SettingsError):
        S.set_value(conn, "starter_kit_dir", 5)
