"""Settings dialog. Layout only: values are read and written by the caller (see ``values()``)."""
from __future__ import annotations

import html
from collections.abc import Callable
from pathlib import Path

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QSpinBox, QVBoxLayout)

from .. import paths
from ..services.starter_kit import is_kit

RESTORE_LABELS = {"off": "Do nothing", "ask": "Ask me (open recovery center)", "interrupted": "Restore interrupted sessions",
                  "all": "Restore the whole previous workspace"}
TERMINAL_LABELS = {"wt": "Windows Terminal", "console": "Plain console window"}
MIN_WIDTH = 460
NOTE_STYLE = "color: gray"


def _kit_text(configured: str) -> str:
    """Which starter kit folder will be used, and whether it is there."""
    kit = paths.starter_kit_dir(configured)
    shown = html.escape(str(kit)).replace("\\", "\\\u200b").replace("/", "/\u200b")  # let a long path wrap at separators
    if is_kit(kit):
        return f"Using: {shown}"
    return (f"<span style='color:#c33'>No starter kit found at {shown}. Choose the folder that contains your kit's "
            "CLAUDE.md, or golden rules cannot be applied.</span>")


def _hooks_text(hooks_info: dict) -> str:
    """One readable line about the Claude Code hooks, never a raw dump."""
    if not hooks_info.get("installed_events"):
        return "<span style='color:#c33'>Not installed: sessions are not being tracked. Use Install below.</span>"
    if hooks_info.get("runtime_current") and not hooks_info.get("missing_events"):
        return "Installed and up to date."
    missing = len(hooks_info.get("missing_events") or [])
    if missing:
        return f"<span style='color:#c33'>{missing} hook event(s) missing. Use Install / update below.</span>"
    return "<span style='color:#c33'>Not up to date. Use Install / update below.</span>"


class SettingsDialog(QDialog):
    """Grouped settings: General, After an abnormal shutdown, Notifications, Golden rules, Claude Code hooks."""

    def __init__(self, current: dict, startup_enabled: bool, hooks_info: dict, parent=None,
                 hooks_action: Callable[[str], dict | None] | None = None) -> None:
        """``hooks_action("install"|"uninstall")`` is supplied by the caller; it confirms with the
        user, performs the change, and returns the new hook status (None if cancelled)."""
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(MIN_WIDTH)

        self.theme = QComboBox()
        self.theme.addItems(["system", "light", "dark"])
        self.theme.setCurrentText(current["theme"])
        self.heartbeat = QSpinBox()
        self.heartbeat.setRange(5, 300)
        self.heartbeat.setSuffix(" s")
        self.heartbeat.setValue(current["heartbeat_s"])
        self.terminal = QComboBox()
        for key, label in TERMINAL_LABELS.items():
            self.terminal.addItem(label, key)
        self.terminal.setCurrentIndex(list(TERMINAL_LABELS).index(current["terminal"]))
        self.startup = QCheckBox("Start with Windows, minimized to the tray")
        self.startup.setChecked(startup_enabled)

        general = QGroupBox("General")
        gf = QFormLayout(general)
        gf.addRow("Theme", self.theme)
        gf.addRow("Heartbeat interval", self.heartbeat)
        gf.addRow("Terminal for restored sessions", self.terminal)
        gf.addRow("", self.startup)

        self.restore = QComboBox()
        for key, label in RESTORE_LABELS.items():
            self.restore.addItem(label, key)
        self.restore.setCurrentIndex(list(RESTORE_LABELS).index(current["startup_restore"]))
        self.confirm = QCheckBox("Ask before opening several restored windows")
        self.confirm.setChecked(current["confirm_restore"])
        restore_box = QGroupBox("After an abnormal shutdown")
        rf = QFormLayout(restore_box)
        rf.addRow("When Claude sessions were open", self.restore)
        rf.addRow("", self.confirm)
        rf.addRow("", QLabel("<span style='color:gray'>Restoring never re-runs an interrupted command or approves a new action.</span>"))

        self.n_enabled = QCheckBox("Show notifications")
        self.n_enabled.setChecked(current["notify_enabled"])
        self.n_waiting = QCheckBox("Claude needs approval or input")
        self.n_waiting.setChecked(current["notify_waiting"])
        self.n_lost = QCheckBox("A session ended without a normal exit")
        self.n_lost.setChecked(current["notify_lost"])
        self.n_finished = QCheckBox("Claude finished a response")
        self.n_finished.setChecked(current["notify_finished"])
        notify_box = QGroupBox("Notifications")
        nv = QVBoxLayout(notify_box)
        nv.addWidget(self.n_enabled)
        for sub in (self.n_waiting, self.n_lost, self.n_finished):
            sub.setContentsMargins(22, 0, 0, 0)  # indent under the master switch
            nv.addWidget(sub)
        self.n_enabled.toggled.connect(self._sync_notify_enabled)
        self._sync_notify_enabled(self.n_enabled.isChecked())

        self.kit_dir = QLineEdit(current["starter_kit_dir"])
        self.kit_dir.setPlaceholderText("Automatic (the kit shipped with the app)")
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_kit)
        self.kit_label = QLabel(_kit_text(self.kit_dir.text()))
        self.kit_label.setWordWrap(True)
        self.kit_dir.textChanged.connect(lambda t: self.kit_label.setText(_kit_text(t)))
        kit_box = QGroupBox("Golden rules (starter kit)")
        kv = QVBoxLayout(kit_box)
        kit_row = QHBoxLayout()
        kit_row.addWidget(self.kit_dir, 1)
        kit_row.addWidget(browse)
        kv.addLayout(kit_row)
        kv.addWidget(self.kit_label)

        hooks_box = QGroupBox("Claude Code hooks")
        hv = QVBoxLayout(hooks_box)
        self.hooks_label = QLabel(_hooks_text(hooks_info))
        self.hooks_label.setWordWrap(True)
        hv.addWidget(self.hooks_label)
        if hooks_action is not None:
            row = QHBoxLayout()
            for text, action in (("Install / update…", "install"), ("Remove…", "uninstall")):
                b = QPushButton(text)
                b.clicked.connect(lambda _=False, a=action: self._run_hooks_action(hooks_action, a))
                row.addWidget(b)
            row.addStretch(1)
            hv.addLayout(row)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        for widget, name in ((self.theme, "Theme"), (self.heartbeat, "Heartbeat interval"), (self.terminal, "Terminal for restored sessions"),
                             (self.startup, "Start with Windows"), (self.restore, "When Claude sessions were open"),
                             (self.confirm, "Ask before opening several restored windows"), (self.n_enabled, "Show notifications"),
                             (self.n_waiting, "Notify when Claude needs approval or input"), (self.n_lost, "Notify when a session ended without a normal exit"),
                             (self.n_finished, "Notify when Claude finished a response"), (self.kit_dir, "Starter kit folder")):
            widget.setAccessibleName(name)

        root = QVBoxLayout(self)
        root.setSpacing(12)
        for box in (general, restore_box, notify_box, kit_box, hooks_box):
            root.addWidget(box)
        root.addWidget(buttons)

    def _run_hooks_action(self, hooks_action: Callable[[str], dict | None], action: str) -> None:
        """Delegate to the caller and refresh the status line."""
        info = hooks_action(action)
        if info is not None:
            self.hooks_label.setText(_hooks_text(info))

    def _browse_kit(self) -> None:
        """Pick the starter kit folder."""
        start = self.kit_dir.text().strip() or str(Path.home())
        folder = QFileDialog.getExistingDirectory(self, "Starter kit folder", start)
        if folder:
            self.kit_dir.setText(str(Path(folder)))

    def _sync_notify_enabled(self, on: bool) -> None:
        """The sub-options only apply when notifications are on."""
        for sub in (self.n_waiting, self.n_lost, self.n_finished):
            sub.setEnabled(on)

    def values(self) -> dict:
        """Setting values in the keys ``services.settings`` uses."""
        return {"theme": self.theme.currentText(), "heartbeat_s": self.heartbeat.value(), "startup_restore": self.restore.currentData(),
                "confirm_restore": self.confirm.isChecked(), "terminal": self.terminal.currentData(),
                "notify_enabled": self.n_enabled.isChecked(), "notify_waiting": self.n_waiting.isChecked(),
                "notify_lost": self.n_lost.isChecked(), "notify_finished": self.n_finished.isChecked(),
                "starter_kit_dir": self.kit_dir.text().strip()}

    def startup_wanted(self) -> bool:
        """Whether the user wants the app to start with Windows."""
        return self.startup.isChecked()
