"""AI Workspace Manager desktop app (PySide6): dashboard, sessions, recovery center, projects, tray.

No business logic here — widgets call services (reconcile, restore, manage, queries, settings).
The monitor runs on its own QThread with its own SQLite connection; the UI thread reads and
performs user-initiated actions only.
"""
from __future__ import annotations

import html
import json
import os
import sys
import time
import traceback
from pathlib import Path
from functools import partial

from PySide6.QtCore import QMetaObject, QObject, Qt, QThread, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QAction, QDesktopServices, QFont, QGuiApplication, QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QInputDialog,
                               QLabel, QMainWindow, QMenu, QMessageBox, QPushButton, QSplitter, QStyle, QSystemTrayIcon,
                               QFrame, QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout, QWidget)

from .. import paths
from ..adapters.claude import hooks_config
from ..adapters.claude.discovery import claude_executable, list_live_sessions
from ..collector.spool import ingest_spool
from ..persistence.db import iso_to_ms, open_db, tx, utc_now
from ..platform import startup
from ..platform.eventlog import query_events
from ..platform.docker import compose_config
from ..platform.listening import port_open
from ..platform.terminal import LaunchError, launch_in_terminal
from ..platform.wintime import process_create_time
from ..services import manage as M
from ..services import starter_kit as SK
from ..services import queries as Q
from ..services import restore as R
from ..services import settings as S
from ..services.instance import AlreadyRunning, InstanceLock, register_instance, stop_instance
from ..services.project_info import ProjectInfo, collect_project_info
from ..services.reconcile import reconcile
from .dialogs import SettingsDialog
from .single_instance import ActivationServer, notify_running_instance
from .flow_layout import FlowLayout
from .widgets import (NEUTRAL, SERIES_BLUE, STATUS_CRITICAL, STATUS_GOOD, STATUS_WARNING, BarChart, NavRail, SectionHeading, StatCard)
from .project_panel import render_project_html
from .theme import apply_theme

NOTIFY_MIN_GAP_S = 10.0

ACTIVITY_LABEL = {
    "processing": "Working", "executing_tool": "Running tool", "compacting": "Compacting",
    "waiting_permission": "Needs approval", "waiting_input": "Waiting for you", "idle": "Idle",
    "interrupted": "Interrupted", "failed": "Failed", "unknown": "Unknown",
}
TERMINATION_LABEL = {
    "normal_exit_confirmed": "Exited normally", "exit_reason_unknown": "Exit reason unknown",
    "unexpected_termination_suspected": "Ended unexpectedly (suspected)",
    "system_shutdown_observed": "Windows shutdown/restart", "nonzero_exit_observed": "Exited with error",
}


def log_ui(msg: str) -> None:
    """Append to logs/ui.log (pythonw has no console: errors must not vanish)."""
    try:
        d = paths.log_dir()
        d.mkdir(parents=True, exist_ok=True)
        with open(d / "ui.log", "a", encoding="utf-8") as f:
            f.write(f"{utc_now()} {msg}\n")
    except OSError:
        pass


# --------------------------------------------------------------------------- monitor thread

class MonitorWorker(QObject):
    """Heartbeat: ingest spool + reconcile on a private DB connection."""
    ticked = Signal(dict)
    failed = Signal(str)

    def __init__(self, instance_id: str, interval_s: int) -> None:
        super().__init__()
        self._iid, self._interval = instance_id, interval_s
        self._conn = None
        self._timer: QTimer | None = None

    @Slot()
    def start(self) -> None:
        self._conn = open_db(paths.db_path())
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.tick)
        self._timer.start(self._interval * 1000)
        self.tick()

    @Slot(int)
    def set_interval(self, seconds: int) -> None:
        self._interval = seconds
        if self._timer:
            self._timer.start(seconds * 1000)

    @Slot()
    def tick(self) -> None:
        try:
            spool = ingest_spool(self._conn, paths.spool_dir())
            rep = reconcile(self._conn, list_live_sessions(), process_create_time, query_events, self._iid)
            with tx(self._conn):
                self._conn.execute("UPDATE app_instances SET last_seen_at=? WHERE id=?", (utc_now(), self._iid))
            self.ticked.emit({"lost": rep.lost, "discovered": rep.discovered, "bound": rep.bound,
                              "timeouts": rep.launch_timeouts, "spool_applied": spool["applied"], "spool_bad": spool["bad"]})
        except Exception as e:  # surface, never die silently
            log_ui("monitor tick failed: " + traceback.format_exc())
            self.failed.emit(f"{type(e).__name__}: {e}")

    @Slot()
    def stop(self) -> None:
        if self._timer:
            self._timer.stop()
        if self._conn:
            self._conn.close()


# --------------------------------------------------------------------------- helpers

def _table(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.verticalHeader().setVisible(False)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
    t.horizontalHeader().setStretchLastSection(True)
    t.setAlternatingRowColors(True)
    return t


MIN_COLUMN_WIDTH = 90  # px; keeps headers readable when a table is empty
EMPTY_SESSIONS_HTML = ("<b>No sessions yet.</b><br>Start Claude Code in a project folder and it appears here. "
                       "To keep a folder grouped, add it under the Projects tab first.")
EMPTY_PROJECTS_HTML = ("<b>No projects yet.</b><br>Use <i>Add project…</i> to register a folder. "
                       "Sessions started in its subfolders are grouped under it.")


def _fit_columns(t: QTableWidget) -> None:
    """Size columns to their contents, but never narrower than MIN_COLUMN_WIDTH. The last column
    (always the free-text objective or evidence) takes the remaining width."""
    t.resizeColumnsToContents()
    for col in range(t.columnCount()):
        if t.columnWidth(col) < MIN_COLUMN_WIDTH:
            t.setColumnWidth(col, MIN_COLUMN_WIDTH)
    t.horizontalHeader().setStretchLastSection(True)


def _ago(ts: str | None) -> str:
    if not ts:
        return "—"
    s = max(0, int(time.time() - (iso_to_ms(ts) or 0) / 1000))
    if s < 90:
        return f"{s}s ago"
    if s < 5400:
        return f"{s // 60}m ago"
    if s < 172800:
        return f"{s // 3600}h ago"
    return f"{s // 86400}d ago"


def _mono_font() -> QFont:
    """Monospace font for identifiers and numbers (Cascadia Mono when installed, else the system mono)."""
    f = QFont("Cascadia Mono")
    f.setStyleHint(QFont.Monospace)
    f.setPointSize(9)
    return f


def fill_table(table: QTableWidget, rows: list[list], keys: list, checkable: bool = False, mono_cols: tuple[int, ...] = ()) -> None:
    """Replace rows, PRESERVING the selection and check marks by key (the monitor refreshes every
    few seconds; a refresh must never move the user's selection onto a different session)."""
    selected = set(selected_keys(table))
    checked = set(checked_keys(table)) if checkable else set()
    table.setUpdatesEnabled(False)
    table.clearSelection()
    table.setRowCount(len(rows))
    for i, row in enumerate(rows):
        for j, v in enumerate(row):
            it = QTableWidgetItem("" if v is None else str(v))
            if j in mono_cols:
                it.setFont(_mono_font())
            if j == 0:
                it.setData(Qt.UserRole, keys[i])
                if checkable:
                    it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                    it.setCheckState(Qt.Checked if keys[i] in checked else Qt.Unchecked)
            table.setItem(i, j, it)
    mode = table.selectionMode()
    table.setSelectionMode(QAbstractItemView.MultiSelection)
    for i, k in enumerate(keys):
        if k in selected:
            table.selectRow(i)
    table.setSelectionMode(mode)
    table.setUpdatesEnabled(True)


def kit_dir(conn) -> Path:
    """The starter kit folder: the one chosen in Settings, or the automatic default."""
    return paths.starter_kit_dir(S.get(conn, "starter_kit_dir"))


def selected_keys(table: QTableWidget) -> list:
    sm = table.selectionModel()
    if sm is None:
        return []
    return [table.item(r.row(), 0).data(Qt.UserRole) for r in sm.selectedRows() if table.item(r.row(), 0) is not None]


def checked_keys(table: QTableWidget) -> list:
    return [table.item(r, 0).data(Qt.UserRole) for r in range(table.rowCount())
            if table.item(r, 0) is not None and table.item(r, 0).checkState() == Qt.Checked]


def _wrapping_label(text: str) -> QLabel:
    """A label that wraps, so long explanatory text never sets the window's minimum width."""
    lab = QLabel(text)
    lab.setWordWrap(True)
    return lab


def _button(label: str, fn, tip: str | None = None) -> QPushButton:
    b = QPushButton(label)
    b.clicked.connect(fn)
    if tip:
        b.setToolTip(tip)
    return b


# --------------------------------------------------------------------------- main window

PREFERRED_WINDOW_SIZE = (1300, 760)
SCREEN_MARGIN = 40


def fit_window_size(available_w: int, available_h: int) -> tuple[int, int]:
    """Return the preferred window size, shrunk to fit inside the screen's available area.

    Args:
        available_w: Width of the usable screen area in pixels.
        available_h: Height of the usable screen area in pixels.

    Returns:
        ``(width, height)`` no larger than the preferred size and leaving a margin on each side.
    """
    pref_w, pref_h = PREFERRED_WINDOW_SIZE
    return min(pref_w, max(available_w - SCREEN_MARGIN, 0)), min(pref_h, max(available_h - SCREEN_MARGIN, 0))


class MainWindow(QMainWindow):
    def __init__(self, conn, instance_id: str) -> None:
        super().__init__()
        self.conn, self.iid, self.quitting = conn, instance_id, False
        self.setWindowTitle("AI Workspace Manager")
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            self.resize(*fit_window_size(avail.width(), avail.height()))
        else:
            self.resize(*PREFERRED_WINDOW_SIZE)
        root = QWidget()
        lay = QVBoxLayout(root)
        top = QHBoxLayout()
        self.stat_cards: dict[str, StatCard] = {}
        cards = QHBoxLayout()
        cards.setSpacing(10)
        for key, label, accent in (("projects", "Projects", SERIES_BLUE), ("running", "Running", STATUS_GOOD),
                                   ("waiting", "Waiting for you", STATUS_WARNING), ("recovery", "Need recovery", STATUS_CRITICAL),
                                   ("ops", "Ops to verify", STATUS_CRITICAL)):
            card = StatCard(label, accent)
            self.stat_cards[key] = card
            cards.addWidget(card)
        top.addLayout(cards, 1)
        top.addWidget(_button("Restore previous workspace", self.restore_previous))
        top.addWidget(_button("Settings", self.open_settings, "Settings (Ctrl+,)"))
        lay.addLayout(top)
        self.tabs = NavRail()
        lay.addWidget(self.tabs, 1)
        self.status_line = QLabel()
        self.status_line.setStyleSheet("color: gray")
        lay.addWidget(self.status_line)
        self.setCentralWidget(root)
        self._build_sessions()
        self._build_recovery()
        self._build_projects()
        self._shortcuts = []
        for keys, fn in (("Ctrl+,", self.open_settings), ("Ctrl+R", self._resume_selected),
                         ("Ctrl+N", self._new_session_from_selected), ("F5", self.refresh)):
            sc = QShortcut(QKeySequence(keys), self)
            sc.activated.connect(fn)
            self._shortcuts.append(sc)  # keep references alive
        self.refresh()

    # ---------------------------------------------------------------- build
    def _build_sessions(self) -> None:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setSpacing(10)
        chart_card = QFrame()
        chart_card.setObjectName("card")
        cc = QVBoxLayout(chart_card)
        cc.addWidget(SectionHeading("Sessions by activity", "Running conversations and what they are doing right now"))
        self.activity_chart = BarChart()
        cc.addWidget(self.activity_chart)
        v.addWidget(chart_card)
        bar = FlowLayout()
        for label, fn, tip in (("Resume", self._resume_selected, "Open the exact conversation in its project folder (Ctrl+R)"),
                               ("New session", self._new_session_from_selected, "New conversation in the selected session's project (Ctrl+N)"),
                               ("Rename", self._rename_selected, None), ("Archive", self._archive_selected, None),
                               ("Open folder", self._open_folder, None), ("Copy ID", self._copy_id, None)):
            bar.addWidget(_button(label, fn, tip))
        pref = QPushButton("Restore preference")
        m = QMenu(pref)
        for p in ("default", "always", "never"):
            m.addAction(p).triggered.connect(partial(self._set_pref, p))
        pref.setMenu(m)
        bar.addWidget(pref)
        self.project_filter = QComboBox()
        self.project_filter.setAccessibleName("Project filter")
        self.project_filter.setMinimumWidth(160)
        self.project_filter.setToolTip("Show only the sessions of one project")
        self.project_filter.currentIndexChanged.connect(self.refresh)
        bar.addWidget(QLabel("Project"))
        bar.addWidget(self.project_filter)
        self.show_all = QPushButton("Show history")
        self.show_all.setCheckable(True)
        self.show_all.toggled.connect(self.refresh)
        bar.addWidget(self.show_all)
        v.addLayout(bar)
        split = QSplitter(Qt.Horizontal)  # master-detail: sessions on the left, details on the right
        self.sessions = _table(["Project", "Session", "Title", "Process", "Activity", "Recovery", "Last activity", "Current objective"])
        self.sessions.setAccessibleName("Sessions")
        self.sessions.setContextMenuPolicy(Qt.CustomContextMenu)
        self.sessions.customContextMenuRequested.connect(self._session_menu)
        self.sessions.doubleClicked.connect(lambda _: self._resume_selected())
        self.sessions.itemSelectionChanged.connect(self._show_detail)
        self.detail = QTextBrowser()
        self.detail.setAccessibleName("Session details")
        self.detail.setOpenExternalLinks(False)
        split.addWidget(self.sessions)
        detail_box = QWidget()
        dv = QVBoxLayout(detail_box)
        dv.setContentsMargins(0, 0, 0, 0)
        dv.addWidget(SectionHeading("Details", "Objective, recovery state and evidence for the selected session"))
        dv.addWidget(self.detail)
        split.addWidget(detail_box)
        split.setStretchFactor(0, 3)  # the table takes most of the width
        split.setStretchFactor(1, 2)
        split.setSizes([700, 340])
        v.addWidget(split, 1)  # the master-detail area takes the spare height
        self.tabs.add_page("Sessions", w)

    def _build_recovery(self) -> None:
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(_wrapping_label("<b>Conversations needing attention</b> — restoring re-opens the exact conversation in its original "
                           "folder. Interrupted commands are never re-run; restoring never approves new actions."))
        self.recovery = _table(["", "Project", "Session", "Title", "How it ended", "Last seen", "Activity at loss", "Unverified ops", "Evidence"])
        self.recovery.setAccessibleName("Conversations needing attention")
        v.addWidget(self.recovery, 2)
        rb = FlowLayout()
        rb.addWidget(_button("Restore checked", self._restore_checked))
        rb.addWidget(_button("Restore previous workspace", self.restore_previous))
        rb.addWidget(_button("Dismiss checked", self._dismiss_checked, "No recovery needed (kept in history)"))
        v.addLayout(rb)
        v.addWidget(_wrapping_label("<b>Operations with unknown outcome</b> — started, but no completion was recorded. "
                           "Check them before repeating anything."))
        self.ops = _table(["Project", "Session", "Tool", "Command / file", "Started", "Side-effect risk"])
        self.ops.setAccessibleName("Operations with unknown outcome")
        v.addWidget(self.ops, 1)
        ob = FlowLayout()
        ob.addWidget(_button("Mark selected as verified", self._verify_ops))
        v.addLayout(ob)
        self.recovery_tab = self.tabs.add_page("Recovery center", w)

    def _build_projects(self) -> None:
        w = QWidget()
        v = QVBoxLayout(w)
        bar = FlowLayout()
        for label, fn, tip in (("Add project…", self._add_project, "Register a folder (sessions in its subfolders join it)"),
                               ("New session", self._new_session_in_project, None),
                               ("Favorite", partial(self._toggle_flag, "favorite"), None),
                               ("Category…", self._set_category, None),
                               ("Monitoring on/off", partial(self._toggle_flag, "monitoring"), "Off = record nothing for this project (confidential)"),
                               ("Privacy mode on/off", partial(self._toggle_flag, "privacy_mode"), "On = keep only metadata, never prompts/commands"),
                               ("Archive", partial(self._toggle_flag, "archived"), None),
                               ("Open folder", self._open_project_folder, None),
                               ("Apply golden rules", self._apply_golden_rules, "Copy the starter kit's rules into this project (adds missing files only, never overwrites)"),
                               ("Show sessions", self._show_project_sessions, None)):
            bar.addWidget(_button(label, fn, tip))
        v.addLayout(bar)
        self.projects = _table(["★", "Project", "Category", "Directory", "Conversations", "Running", "Recovery", "Monitoring", "Privacy", "Last activity", "Last objective"])
        self.projects.setAccessibleName("Projects")
        self.projects.doubleClicked.connect(lambda _: self._show_project_sessions())
        self.project_info = QTextBrowser()
        self.project_info.setOpenExternalLinks(False)
        self.project_info.setAccessibleName("Project details")
        self.run_btn = _button("Run project", self._run_project, "Start it in its own terminal window (command shown below)")
        self.open_ui_btn = _button("Open UI", self._open_project_ui, "Open the first local URL in the browser")
        ib = QHBoxLayout()
        ib.addWidget(self.run_btn)
        ib.addWidget(self.open_ui_btn)
        ib.addStretch(1)
        bottom = QWidget()
        bl = QVBoxLayout(bottom)
        bl.addLayout(ib)
        bl.addWidget(self.project_info)
        psplit = QSplitter(Qt.Vertical)
        psplit.addWidget(self.projects)
        psplit.addWidget(bottom)
        psplit.setSizes([300, 300])
        v.addWidget(psplit)
        self._project_info: ProjectInfo | None = None
        self._project_name = ""
        self.projects.itemSelectionChanged.connect(self._show_project_info)
        self.tabs.add_page("Projects", w)

    # ---------------------------------------------------------------- data
    def refresh(self) -> Q.Counters:
        c = Q.counters(self.conn)

        self.stat_cards["projects"].set_value(c.projects)
        self.stat_cards["running"].set_value(c.running)
        self.stat_cards["waiting"].set_value(c.waiting)
        self.stat_cards["recovery"].set_value(c.recovery_needed)
        self.stat_cards["ops"].set_value(c.ops_to_verify)
        self.activity_chart.set_rows([("Working", c.working, SERIES_BLUE), ("Waiting for you", c.waiting, STATUS_WARNING),
                                      ("Idle", c.idle, NEUTRAL), ("Need recovery", c.recovery_needed, STATUS_CRITICAL)])
        projects = Q.projects(self.conn)
        self._sync_project_filter(projects)
        pf = self.project_filter.currentData()
        rows = [r for r in Q.conversations(self.conn, open_only=not self.show_all.isChecked()) if pf is None or r.project == pf]
        fill_table(self.sessions, [[r.project, r.session_id[:8], r.title, r.process_state or "—", ACTIVITY_LABEL.get(r.activity, r.activity),
                                    r.recovery_state.replace("_", " "), _ago(r.last_activity_at), r.objective or ""] for r in rows],
                   [r.conversation_id for r in rows], mono_cols=(1,))
        rec = Q.recovery_candidates(self.conn)
        fill_table(self.recovery, [["", r.project, r.session_id[:8], r.title, TERMINATION_LABEL.get(r.termination or "", r.termination or "—"),
                                    _ago(r.last_seen_at), ACTIVITY_LABEL.get(r.activity, r.activity), r.unknown_ops, r.termination_evidence or ""] for r in rec],
                   [r.conversation_id for r in rec], checkable=True)
        ops = Q.operations_to_verify(self.conn)
        fill_table(self.ops, [[o.project, o.session_id[:8], o.tool_name, o.description, _ago(o.started_at), o.side_effect_risk] for o in ops],
                   [(o.session_id, o.description) for o in ops])
        fill_table(self.projects, [["★" if p.favorite else "", p.name, p.category or "", p.path, p.conversations, p.running, p.pending_recovery or "",
                                    "on" if p.monitoring else "OFF", "on" if p.privacy_mode else "", _ago(p.last_activity_at),
                                    ("" if p.privacy_mode else (p.last_objective or ""))[:120]] for p in projects],
                   [p.project_id for p in projects])
        for t in (self.sessions, self.recovery, self.ops, self.projects):
            _fit_columns(t)
        self.tabs.set_title(self.recovery_tab, f"Recovery center ({len(rec)})" if rec else "Recovery center")
        self._show_detail()
        return c

    def _sync_project_filter(self, projects: list[Q.ProjectRow]) -> None:
        names = [p.name for p in projects]
        current = [self.project_filter.itemData(i) for i in range(1, self.project_filter.count())]
        if names == current:
            return
        keep = self.project_filter.currentData()
        self.project_filter.blockSignals(True)
        self.project_filter.clear()
        self.project_filter.addItem("All projects", None)
        for n in names:
            self.project_filter.addItem(n, n)
        idx = self.project_filter.findData(keep) if keep else 0
        self.project_filter.setCurrentIndex(max(idx, 0))
        self.project_filter.blockSignals(False)

    def _show_detail(self) -> None:
        ids = selected_keys(self.sessions)
        if len(ids) != 1:
            if self.sessions.rowCount() == 0:
                self.detail.setHtml(EMPTY_SESSIONS_HTML)
            else:
                self.detail.setHtml("<i style='color:gray'>Select one session to see its details.</i>")
            return
        d = Q.conversation_detail(self.conn, ids[0])
        if not d:
            return
        c, e = d["conversation"], html.escape
        muted = self.detail.palette().color(QPalette.PlaceholderText).name()
        danger = "#F85149" if self.palette().window().color().lightness() < 128 else "#CF222E"  # readable on both surfaces
        mono = "font-family:'Cascadia Mono',Consolas,monospace"

        def row(k: str, val: object, use_mono: bool = False) -> str:
            v = e(str(val)) if val not in (None, "") else "—"
            if use_mono and val not in (None, ""):
                v = f"<span style='{mono}'>{v}</span>"
            return f"<tr><td style='color:{muted};padding:1px 18px 1px 0;white-space:nowrap'>{k}</td><td>{v}</td></tr>"

        def block(title: str, body: list[str], color: str | None = None) -> str:
            head = f"<p style='color:{color or muted};font-size:8pt;font-weight:700;margin:12px 0 3px 0'>{title.upper()}</p>"
            return head + "<table cellspacing='0' cellpadding='0'>" + "".join(body) + "</table>"

        def bullets(items: list[str]) -> list[str]:
            return [f"<tr><td style='color:{muted};padding-right:8px'>·</td><td>{x}</td></tr>" for x in items]

        ex = d["executions"][0] if d["executions"] else {}
        name = c["user_title"] or c["title"] or c["project"]
        parts = [f"<p style='font-size:12pt;font-weight:600;margin:0'>{e(name)}</p>",
                 f"<p style='color:{muted};{mono};margin:0 0 2px 0'>{e(c['session_id'])}</p>",
                 block("Identity", [row("Project", c["project"]), row("Directory", c["original_cwd"], True),
                                    row("Transcript", c["transcript_path"], True)]),
                 block("State", [row("Activity", ACTIVITY_LABEL.get(c["activity"], c["activity"])),
                                 row("Process", f"{ex.get('process_state')} (pid {ex.get('pid')})" if ex else None, True),
                                 row("Recovery", c["recovery_state"]), row("Last activity", c["last_activity_at"], True)]),
                 block("Objective", [row("Current", c["objective"])])]
        if ex.get("termination"):
            parts.append(block("Last exit", [row("Reason", TERMINATION_LABEL.get(ex["termination"], ex["termination"])),
                                             row("Evidence", ex.get("termination_evidence"))]))
        if d["open_ops"]:
            items = [f"{e(o['tool_name'] or '')}: {e(o['description'] or '')} "
                     f"<span style='color:{muted}'>({o['outcome']}, risk {o['side_effect_risk']})</span>" for o in d["open_ops"]]
            parts.append(block("Attention: operations without a recorded outcome", bullets(items), color=danger))
        if d["recent_ops"]:
            items = [f"<span style='{mono}'>{e(o['tool_name'] or '')}</span> {e((o['description'] or '')[:100])} "
                     f"<span style='color:{muted}'>{o['outcome']}</span>" for o in d["recent_ops"]]
            parts.append(block("Recent operations", bullets(items)))
        events = [f"<span style='color:{muted};{mono}'>{_ago(ev['received_at'])}</span> {ev['event']}"
                  f"{' (' + e(ev['subtype']) + ')' if ev['subtype'] else ''}" for ev in d["events"]]
        parts.append(block("Lifecycle events", bullets(events)))
        execs = [f"<span style='{mono}'>{x['started_at']}</span> {x['launch_method']} · {x['process_state']}"
                 f"{' · ' + TERMINATION_LABEL.get(x['termination'], x['termination']) if x['termination'] else ''}" for x in d["executions"]]
        parts.append(block("Executions", bullets(execs)))
        self.detail.setHtml("".join(parts))

    # ---------------------------------------------------------------- restore / launch
    def _launcher(self):
        return partial(_launch, S.get(self.conn, "terminal"))

    def restore_ids(self, conversation_ids: list[int], what: str, ask: bool = True) -> None:
        live = {s.session_id for s in list_live_sessions()}
        items = R.plan(self.conn, conversation_ids, live, claude_executable())
        if not items:
            QMessageBox.information(self, what, "Nothing to restore.")
            return
        ok = [i for i in items if i.ok]
        lines = [f"✔ {i.project} — {i.title}" + (f"  ({i.unknown_ops} unverified ops)" if i.unknown_ops else "") for i in ok]
        lines += [f"✖ {i.project} — {i.title}: {'; '.join(i.problems)}" for i in items if not i.ok]
        if not ok:
            QMessageBox.warning(self, what, "None can be restored:\n\n" + "\n".join(lines))
            return
        if ask and (len(ok) > 1 or len(ok) < len(items)) and S.get(self.conn, "confirm_restore"):
            msg = f"Open {len(ok)} terminal tab(s), each resuming its exact conversation?\n\n" + "\n".join(lines) + "\n\nNothing is re-executed automatically."
            if QMessageBox.question(self, what, msg) != QMessageBox.Yes:
                return
        results = R.execute(self.conn, items, self._launcher(), self.iid)
        failed = [f"{i.title}: {r}" for i, r in results if r.startswith("FAILED")]
        if failed:
            QMessageBox.warning(self, what, "Some launches failed:\n" + "\n".join(failed))
        self.refresh()

    def restore_previous(self) -> None:
        self.restore_ids(R.previous_workspace_ids(self.conn), "Restore previous workspace")

    def restore_interrupted(self) -> None:
        self.restore_ids(R.interrupted_ids(self.conn), "Restore interrupted sessions")

    def _restore_checked(self) -> None:
        self.restore_ids(checked_keys(self.recovery), "Restore checked")

    def _dismiss_checked(self) -> None:
        for cid in checked_keys(self.recovery):
            R.dismiss(self.conn, cid)
        self.refresh()

    def _resume_selected(self) -> None:
        ids = selected_keys(self.sessions)
        if ids:
            self.restore_ids(ids, "Resume conversation")

    def new_session(self, project_id: int) -> None:
        exe = claude_executable()
        if not exe:
            QMessageBox.warning(self, "New session", "claude executable not found on PATH.")
            return
        name, ok = QInputDialog.getText(self, "New session", "Session name (optional):")
        if not ok:
            return
        try:
            sid, argv, cwd = M.prepare_new_session(self.conn, project_id, exe, name or None, self.iid)
            self._launcher()(cwd, name or os.path.basename(cwd), argv)
            self.status_line.setText(f"started new session {sid[:8]} in {cwd}")
        except Exception as e:
            QMessageBox.warning(self, "New session", str(e))
        self.refresh()

    def _new_session_from_selected(self) -> None:
        ids = selected_keys(self.sessions)
        if not ids:
            self.tabs.setCurrentIndex(2)
            self.status_line.setText("select a project, then 'New session'")
            return
        pid = self.conn.execute("SELECT project_id FROM conversations WHERE id=?", (ids[0],)).fetchone()[0]
        self.new_session(pid)

    def _new_session_in_project(self) -> None:
        ids = selected_keys(self.projects)
        if ids:
            self.new_session(ids[0])

    # ---------------------------------------------------------------- session actions
    def _rename_selected(self) -> None:
        ids = selected_keys(self.sessions)
        if len(ids) != 1:
            return
        cur = self.conn.execute("SELECT COALESCE(user_title, title, '') FROM conversations WHERE id=?", (ids[0],)).fetchone()[0]
        name, ok = QInputDialog.getText(self, "Rename session", "Name (empty = use Claude's title):", text=cur)
        if ok:
            M.rename_conversation(self.conn, ids[0], name)
            self.refresh()

    def _archive_selected(self) -> None:
        for cid in selected_keys(self.sessions):
            M.set_conversation_archived(self.conn, cid, True)
        self.refresh()

    def _set_pref(self, pref: str) -> None:
        for cid in selected_keys(self.sessions):
            M.set_restore_pref(self.conn, cid, pref)
        self.refresh()

    def _open_folder(self) -> None:
        for cid in selected_keys(self.sessions):
            row = self.conn.execute("SELECT original_cwd FROM conversations WHERE id=?", (cid,)).fetchone()
            if row and os.path.isdir(row[0]):
                os.startfile(row[0])  # noqa: S606 — Explorer on a recorded directory

    def _copy_id(self) -> None:
        ids = selected_keys(self.sessions)
        sids = [self.conn.execute("SELECT session_id FROM conversations WHERE id=?", (i,)).fetchone()[0] for i in ids]
        if sids:
            QGuiApplication.clipboard().setText("\n".join(sids))
            self.status_line.setText(f"copied {len(sids)} session id(s)")

    def _verify_ops(self) -> None:
        with tx(self.conn):
            for sid, desc in selected_keys(self.ops):
                Q.mark_operation_verified(self.conn, sid, desc)
        self.refresh()

    def _session_menu(self, pos) -> None:
        m = QMenu(self)
        for label, fn in (("Resume exact conversation", self._resume_selected), ("New session in this project", self._new_session_from_selected),
                          ("Rename…", self._rename_selected), ("Archive", self._archive_selected),
                          ("Open folder", self._open_folder), ("Copy session ID", self._copy_id)):
            m.addAction(label).triggered.connect(fn)
        m.exec(self.sessions.viewport().mapToGlobal(pos))

    def select_session(self, session_id: str) -> None:
        """Bring a session into view (used by notification clicks)."""
        row = self.conn.execute("SELECT id FROM conversations WHERE session_id=?", (session_id,)).fetchone()
        if row is None:
            return
        self.tabs.setCurrentIndex(0)
        for i in range(self.sessions.rowCount()):
            if self.sessions.item(i, 0).data(Qt.UserRole) == row[0]:
                self.sessions.clearSelection()
                self.sessions.selectRow(i)
                return
        self.show_all.setChecked(True)

    def locate_kit(self, reason: str) -> Path | None:
        """Tell the user the starter kit is missing and let them pick its folder.

        The chosen folder must contain the kit's CLAUDE.md; it is saved as the ``starter_kit_dir``
        setting so the question is not asked again.

        Args:
            reason: first line of the message (what was not found, where).
        Returns:
            The kit folder, or None if the user cancelled.
        """
        if not self._ask_yes(f"{reason}\n\nGolden rules come from your starter kit folder (the one with its CLAUDE.md). "
                             "Do you want to locate it now?"):
            return None
        while True:
            folder = self._pick_folder("Select your starter kit folder")
            if not folder:
                return None
            kit = Path(folder)
            if SK.is_kit(kit):
                S.set_value(self.conn, "starter_kit_dir", str(kit))
                self.status_line.setText(f"starter kit set to {kit}")
                return kit
            if not self._ask_yes(f"{kit}\ndoes not contain a CLAUDE.md, so it is not a starter kit. Choose another folder?"):
                return None

    def _ask_yes(self, text: str) -> bool:
        """Yes/No question about the starter kit (separate so tests can answer it)."""
        return QMessageBox.question(self, "Starter kit not found", text) == QMessageBox.Yes

    def _pick_folder(self, title: str) -> str:
        """Folder picker (separate so tests can replace it)."""
        return QFileDialog.getExistingDirectory(self, title, str(Path.home()))

    def select_project(self, path: str) -> None:
        """Show the Projects page with this project selected (used by notification clicks)."""
        self.tabs.setCurrentIndex(2)
        row = self.conn.execute("SELECT id FROM projects WHERE path=?", (path,)).fetchone()
        if row is None:
            return
        for i in range(self.projects.rowCount()):
            if self.projects.item(i, 0).data(Qt.UserRole) == row[0]:
                self.projects.clearSelection()
                self.projects.selectRow(i)
                return

    # ---------------------------------------------------------------- project actions
    def _add_project(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Choose project folder")
        if not d:
            return
        try:
            M.add_project(self.conn, d)
        except M.ManageError as e:
            QMessageBox.warning(self, "Add project", str(e))
        self.refresh()

    def _toggle_flag(self, flag: str) -> None:
        for pid in selected_keys(self.projects):
            cur = self.conn.execute(f"SELECT {flag} FROM projects WHERE id=?", (pid,)).fetchone()[0]
            if flag == "monitoring" and cur and QMessageBox.question(
                    self, "Monitoring", "Stop recording this project? New Claude Code activity in it will be ignored completely.") != QMessageBox.Yes:
                continue
            M.set_project_flag(self.conn, pid, flag, not cur)
        self.refresh()

    def _set_category(self) -> None:
        ids = selected_keys(self.projects)
        if not ids:
            return
        cat, ok = QInputDialog.getItem(self, "Category", "Category:", ["(none)", *M.CATEGORIES], 0, False)
        if ok:
            for pid in ids:
                M.set_project_category(self.conn, pid, None if cat == "(none)" else cat)
            self.refresh()

    def _apply_golden_rules(self) -> None:
        """Copy the starter kit into the selected project and report what was added."""
        ids = selected_keys(self.projects)
        row = self.conn.execute("SELECT name, path FROM projects WHERE id=?", (ids[0],)).fetchone() if ids else None
        if row is None:
            self.status_line.setText("select a project first")
            return
        name, path = row[0], row[1]
        try:
            kit = kit_dir(self.conn)
            if not SK.is_kit(kit):
                kit = self.locate_kit(f"No starter kit was found at:\n{kit}")
                if kit is None:
                    return
            report = SK.apply(Path(path), kit)
        except SK.StarterKitError as exc:
            QMessageBox.warning(self, "Golden rules", str(exc))
            return
        added = "\n".join(report.created) if report.created else "Nothing to add: the project already has every file."
        QMessageBox.information(self, "Golden rules",
                                f"{name}: {len(report.created)} file(s) added, {len(report.skipped)} already present (kept).\n\n{added}\n\n"
                                "Fill the <<FILL>> blocks in CLAUDE.md for this project.")
        self.refresh()

    def _show_project_info(self) -> None:
        """Fill the detail pane for the selected project: ports, run command, Docker facts.

        Reads the compose configuration through the docker CLI, which can take a moment.
        """
        ids = selected_keys(self.projects)
        row = self.conn.execute("SELECT name, path FROM projects WHERE id=?", (ids[0],)).fetchone() if ids else None
        if row is None:
            self._project_info, self._project_name = None, ""
            empty = self.projects.rowCount() == 0
            self.project_info.setHtml(EMPTY_PROJECTS_HTML if empty else
                                      "<i>Select one project to see its ports, run command and Docker details.</i>")
            self.run_btn.setEnabled(False)
            self.open_ui_btn.setEnabled(False)
            return
        name, path = row[0], row[1]
        info = collect_project_info(path, compose_config)
        self._project_info, self._project_name = info, name
        status = {p.port: port_open(p.port) for p in info.ports}
        self.project_info.setHtml(render_project_html(name, info, status))
        self.run_btn.setEnabled(info.run is not None)
        self.open_ui_btn.setEnabled(bool(info.urls))

    def _run_project(self) -> None:
        info = self._project_info
        if info is None or info.run is None:
            return
        try:
            launch_in_terminal(info.run.cwd, self._project_name, info.run.argv)
        except LaunchError as e:
            QMessageBox.warning(self, "Run project", f"Could not start the terminal: {e}")

    def _open_project_ui(self) -> None:
        info = self._project_info
        if info is not None and info.urls:
            QDesktopServices.openUrl(QUrl(info.urls[0]))

    def _open_project_folder(self) -> None:
        for pid in selected_keys(self.projects):
            p = self.conn.execute("SELECT path FROM projects WHERE id=?", (pid,)).fetchone()
            if p and os.path.isdir(p[0]):
                os.startfile(p[0])  # noqa: S606

    def _show_project_sessions(self) -> None:
        ids = selected_keys(self.projects)
        if not ids:
            return
        name = self.conn.execute("SELECT name FROM projects WHERE id=?", (ids[0],)).fetchone()[0]
        self.show_all.setChecked(True)
        self.project_filter.setCurrentIndex(max(self.project_filter.findData(name), 0))
        self.tabs.setCurrentIndex(0)

    # ---------------------------------------------------------------- settings
    settings_changed = Signal()
    hidden_to_tray = Signal()  # the window was closed but the app keeps running in the tray

    def open_settings(self) -> None:
        dlg = SettingsDialog(S.all_settings(self.conn), startup.status() is not None, hooks_config.status(), self,
                             hooks_action=self.hooks_action)
        if dlg.exec() != SettingsDialog.Accepted:
            return
        try:
            for k, v in dlg.values().items():
                S.set_value(self.conn, k, v)
            want, have = dlg.startup_wanted(), startup.status() is not None
            if want and not have:
                startup.enable()
            elif have and not want:
                startup.disable()
        except Exception as e:
            QMessageBox.warning(self, "Settings", str(e))
        self.settings_changed.emit()

    def hooks_action(self, action: str) -> dict | None:
        """Install or remove this app's Claude Code hooks after explicit confirmation.

        Changes the user's global ``~/.claude/settings.json`` (hook entries only; a backup is made
        first). Returns the new hook status, or None if the user cancelled.
        """
        path = hooks_config.settings_path()
        if action == "install":
            msg = (f"Add this app's hook entries to\n{path}?\n\nOnly the \"hooks\" section changes; your other settings are "
                   "kept and a backup is saved first. Hooks only record session activity; they never block or change Claude.")
        else:
            msg = f"Remove this app's hook entries from\n{path}?\n\nOther hooks and settings are left untouched. Tracking stops."
        if QMessageBox.question(self, "Claude Code hooks", msg) != QMessageBox.Yes:
            return None
        try:
            if action == "install":
                backup = hooks_config.install()
                QMessageBox.information(self, "Claude Code hooks", "Installed. New and resumed Claude sessions are now tracked."
                                        + (f"\n\nBackup of the previous settings:\n{backup}" if backup else ""))
            else:
                hooks_config.uninstall()
        except Exception as e:  # report, never crash the dialog
            log_ui("hooks action failed: " + traceback.format_exc())
            QMessageBox.warning(self, "Claude Code hooks", f"{action} failed: {e}")
        return hooks_config.status()

    def closeEvent(self, ev) -> None:  # close = hide to tray; Quit (tray menu) stops monitoring
        if not self.quitting and QSystemTrayIcon.isSystemTrayAvailable():
            ev.ignore()
            self.hide()
            self.hidden_to_tray.emit()
        else:
            ev.accept()


def _launch(terminal: str, cwd: str, title: str, argv: list[str]) -> str:
    return launch_in_terminal(cwd, title, argv, prefer=terminal)


# --------------------------------------------------------------------------- app

class App(QObject):
    interval_changed = Signal(int)

    def __init__(self, qapp: QApplication, start_hidden: bool) -> None:
        super().__init__()
        self.qapp = qapp
        self.conn = open_db(paths.db_path())
        apply_theme(qapp, S.get(self.conn, "theme"))
        self.iid, _, self.crashed = register_instance(self.conn)
        self.win = MainWindow(self.conn, self.iid)
        self.win.settings_changed.connect(self.on_settings_changed)
        self.win.hidden_to_tray.connect(self._on_hidden_to_tray)
        self._last_notify = 0.0
        self._notify_target: str | None = None
        self._known_project_paths: set[str] | None = None  # None until the first tick sets the baseline
        self._kit_warned = False  # "starter kit not found" was already shown this run
        self._prev_activity: dict[str, str] = {}
        self._first_tick = True

        icon = qapp.style().standardIcon(QStyle.SP_ComputerIcon)
        qapp.setWindowIcon(icon)
        self.tray = QSystemTrayIcon(icon)
        self.menu = QMenu()
        self.tray.setContextMenu(self.menu)
        self._rebuild_tray_menu()
        self.tray.activated.connect(lambda r: self.show() if r == QSystemTrayIcon.Trigger else None)
        self.tray.messageClicked.connect(self._on_message_clicked)
        self.tray.show()

        self.thread = QThread()
        self.worker = MonitorWorker(self.iid, S.get(self.conn, "heartbeat_s"))
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.start)
        self.interval_changed.connect(self.worker.set_interval)
        self.worker.ticked.connect(self.on_tick)
        self.worker.failed.connect(self.on_fail)
        self.thread.start()
        if not start_hidden:
            self.show()

    # ---------------------------------------------------------------- tray
    def _rebuild_tray_menu(self) -> None:
        m = self.menu
        m.clear()
        m.addAction("Open dashboard").triggered.connect(self.show)
        m.addAction("Recovery center").triggered.connect(self.show_recovery)
        m.addAction("Restore previous workspace").triggered.connect(lambda: (self.show(), self.win.restore_previous()))
        fav = m.addMenu("New session in favorite")
        favs = [p for p in Q.projects(self.conn) if p.favorite]
        for p in favs[:12]:
            fav.addAction(p.name).triggered.connect(partial(self._new_session_tray, p.project_id))
        fav.setEnabled(bool(favs))
        rec = m.addMenu("Resume recent")
        recent = [r for r in Q.conversations(self.conn, limit=40) if r.process_state not in ("running", "starting", "closing", "unknown")][:10]
        for r in recent:
            rec.addAction(f"{r.project} — {r.title[:40]}").triggered.connect(partial(self.win.restore_ids, [r.conversation_id], "Resume conversation"))
        rec.setEnabled(bool(recent))
        m.addSeparator()
        m.addAction("Settings").triggered.connect(lambda: (self.show(), self.win.open_settings()))
        m.addAction("Quit (stop monitoring)").triggered.connect(self.quit)

    def _new_session_tray(self, project_id: int) -> None:
        self.show()
        self.win.new_session(project_id)

    def show(self) -> None:
        self.win.showNormal()
        self.win.raise_()
        self.win.activateWindow()

    def _on_hidden_to_tray(self) -> None:
        """Closing the window does not quit. Say so once, so the user is not surprised later."""
        if S.get(self.conn, "close_hint_shown"):
            return
        self.tray.showMessage("AI Workspace Manager is still running",
                              "Monitoring continues in the system tray. To stop it, right-click the tray icon and choose Quit.",
                              QSystemTrayIcon.Information, 10000)
        S.set_value(self.conn, "close_hint_shown", True)

    def show_recovery(self) -> None:
        self.win.tabs.setCurrentIndex(self.win.recovery_tab)
        self.show()

    def _kit_dir(self) -> Path:
        return kit_dir(self.conn)

    def _on_message_clicked(self) -> None:
        target = self._notify_target or "recovery"
        if target == "kit":
            self.show()
            self.win.locate_kit(f"No starter kit was found at:\n{self._kit_dir()}")
        elif target.startswith("project:"):
            self.show()
            self.win.select_project(target.removeprefix("project:"))
        elif target == "recovery":
            self.show_recovery()
        else:
            self.show()
            self.win.select_session(self._notify_target)

    # ---------------------------------------------------------------- monitor results
    @Slot(dict)
    def on_tick(self, rep: dict) -> None:
        try:
            self._handle_tick(rep)
        except Exception:
            log_ui("tick handling failed: " + traceback.format_exc())

    def _handle_tick(self, rep: dict) -> None:
        c = self.win.refresh()
        st = S.all_settings(self.conn)
        self.tray.setToolTip("AI Workspace Manager\n" + Q.tray_summary(c))
        self.win.status_line.setText(f"last check {time.strftime('%H:%M:%S')} · heartbeat {st['heartbeat_s']}s · db {paths.db_path()}"
                                     + (f" · {rep['spool_bad']} unreadable spooled events (see spool\\bad)" if rep.get("spool_bad") else ""))
        self._rebuild_tray_menu()
        self._announce_new_projects()
        if self._first_tick:
            self._first_tick = False
            if rep["lost"]:
                self._startup_recovery(st, len(rep["lost"]))
        elif rep["lost"] and st["notify_lost"]:
            self._notify("Session ended", f"{len(rep['lost'])} session(s) stopped without a normal exit.", target=rep["lost"][0]["session_id"])
        if rep["timeouts"]:
            self._notify("Restore failed", f"{len(rep['timeouts'])} restored session(s) never came up.", force=True, target="recovery")
        now_act = {r.session_id: (r.activity, r.title) for r in Q.conversations(self.conn, open_only=True)}
        waiting = [(s, t) for s, (a, t) in now_act.items() if a in ("waiting_permission", "waiting_input") and self._prev_activity.get(s) != a]
        finished = [(s, t) for s, (a, t) in now_act.items() if a == "idle" and self._prev_activity.get(s) in ("processing", "executing_tool")]
        if waiting and st["notify_waiting"]:
            s, t = waiting[0]
            self._notify("Claude needs you", f"{t}" + (f" (+{len(waiting) - 1} more)" if len(waiting) > 1 else ""), target=s)
        elif finished and st["notify_finished"]:
            s, t = finished[0]
            self._notify("Claude finished", f"{t}" + (f" (+{len(finished) - 1} more)" if len(finished) > 1 else ""), target=s)
        self._prev_activity = {s: a for s, (a, _) in now_act.items()}

    def _announce_new_projects(self) -> None:
        """Tell the user when a project appears that is missing the golden rules. Projects that already exist are a silent baseline."""
        current = {p.path for p in Q.projects(self.conn)}
        if self._known_project_paths is None:
            self._known_project_paths = current
            return
        kit = self._kit_dir()
        for new in sorted(current - self._known_project_paths):
            if not SK.is_kit(kit):
                log_ui(f"golden-rules check skipped: no starter kit at {kit}")
                if not self._kit_warned:  # say it once per run, not on every new project
                    self._kit_warned = True
                    self._notify("Starter kit not found", f"{Path(new).name} is new, but golden rules cannot be applied: "
                                 "no starter kit found. Click to locate it.", force=True, target="kit")
                break
            try:
                missing = SK.missing(Path(new), kit)
            except SK.StarterKitError as exc:
                log_ui(f"golden-rules check skipped: {exc}")
                break
            if missing:
                self._notify("New project", f"{Path(new).name}: golden rules not applied yet. Click, then Apply golden rules.",
                             target=f"project:{new}")
        self._known_project_paths = current

    def _startup_recovery(self, st: dict, n_lost: int) -> None:
        mode = st["startup_restore"]
        if mode == "off":
            return
        self._notify("Recovery available", f"{n_lost} session(s) were interrupted since the last run. Click to review.", force=True, target="recovery")
        if mode == "ask":
            self.show_recovery()
        elif mode == "interrupted":
            self.show_recovery()
            self.win.restore_ids(R.interrupted_ids(self.conn), "Restore interrupted sessions", ask=st["confirm_restore"])
        elif mode == "all":
            self.show_recovery()
            self.win.restore_ids(R.previous_workspace_ids(self.conn), "Restore previous workspace", ask=st["confirm_restore"])

    @Slot(str)
    def on_fail(self, msg: str) -> None:
        self.win.status_line.setText(f"<span style='color:#c33'>monitor error: {html.escape(msg)}</span>")
        self._notify("Monitoring problem", msg, force=True, icon=QSystemTrayIcon.Critical)

    def _notify(self, title: str, text: str, force: bool = False, icon=QSystemTrayIcon.Information, target: str | None = None) -> None:
        if not S.get(self.conn, "notify_enabled") and not force:
            return
        now = time.time()
        if not force and now - self._last_notify < NOTIFY_MIN_GAP_S:
            return
        self._last_notify = now
        self._notify_target = target
        self.tray.showMessage(title, text, icon, 8000)

    def on_settings_changed(self) -> None:
        apply_theme(self.qapp, S.get(self.conn, "theme"))
        self.interval_changed.emit(S.get(self.conn, "heartbeat_s"))
        self.win.refresh()

    def quit(self) -> None:
        self.win.quitting = True
        QMetaObject.invokeMethod(self.worker, "stop", Qt.BlockingQueuedConnection)  # timer lives on the monitor thread
        self.thread.quit()
        self.thread.wait(5000)
        stop_instance(self.conn, self.iid)
        self.tray.hide()
        self.qapp.quit()


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv if argv is None else argv
    sys.excepthook = lambda t, v, tb: log_ui("uncaught: " + "".join(traceback.format_exception(t, v, tb)))
    try:
        qapp = QApplication(argv)
        qapp.setApplicationName("AI Workspace Manager")
        qapp.setQuitOnLastWindowClosed(False)
        try:
            lock = InstanceLock(paths.aiwm_home() / "manager.lock")
        except AlreadyRunning:
            if "--minimized" in argv:  # started with Windows while already running: nothing to do
                return 0
            if notify_running_instance():  # the running copy brings its window to the front
                return 0
            QMessageBox.information(None, "AI Workspace Manager",  # an older running version without activation
                                    "AI Workspace Manager is already running.\n\nOpen it from its tray icon "
                                    "(click ^ at the bottom right of the taskbar if you don't see it).")
            return 1
        app = App(qapp, start_hidden="--minimized" in argv)
        try:
            activation = ActivationServer()
            activation.activate.connect(app.show)
        except OSError:
            log_ui("activation server unavailable: " + traceback.format_exc())
        log_ui(f"started pid={os.getpid()} instance={app.iid}")
        rc = qapp.exec()
        lock.release()
        log_ui(f"stopped rc={rc}")
        return rc
    except Exception:
        log_ui("fatal: " + traceback.format_exc())
        raise


if __name__ == "__main__":
    raise SystemExit(main())
