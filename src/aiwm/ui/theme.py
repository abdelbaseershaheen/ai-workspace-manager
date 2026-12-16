"""Light / dark / system theme: an engineering-console look built from design tokens.

Dense layout, 3-4 px radii, hairline borders, monospace for identifiers and numbers, one
restrained accent. No gradients, no glow, no pill shapes.
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication

FONT_FAMILY = "Segoe UI, sans-serif"
MONO_FAMILY = "Cascadia Mono, Consolas, monospace"
FONT_SIZE_PT = 9
RADIUS_CARD = 4
RADIUS_CONTROL = 3


@dataclass(frozen=True)
class Tokens:
    """Colours of one appearance. Every stylesheet colour comes from here."""
    window: str       # app background
    card: str         # panels, tables, text panes
    card_alt: str     # alternating rows, hover, selected nav item
    border: str       # hairlines
    text: str         # primary text
    muted: str        # secondary text and labels
    accent: str       # selection, focus, active section
    accent_text: str  # text on accent
    danger: str


# Dark: graphite console (GitHub-dark family). Light: the same structure on paper-white.
DARK = Tokens(window="#0D1117", card="#161B22", card_alt="#1C2330", border="#2A313C", text="#E6EDF3",
              muted="#8B949E", accent="#58A6FF", accent_text="#0D1117", danger="#F85149")
LIGHT = Tokens(window="#F6F8FA", card="#FFFFFF", card_alt="#F6F8FA", border="#D0D7DE", text="#1F2328",
               muted="#59636E", accent="#0969DA", accent_text="#FFFFFF", danger="#CF222E")


def stylesheet(t: Tokens) -> str:
    """Application stylesheet for one token set: flat panels, hairline borders, compact controls."""
    return f"""
* {{ font-family: {FONT_FAMILY}; font-size: {FONT_SIZE_PT}pt; color: {t.text}; }}
QMainWindow, QDialog {{ background: {t.window}; }}
QGroupBox {{ background: {t.card}; border: 1px solid {t.border}; border-radius: {RADIUS_CARD}px;
            margin-top: 16px; padding: 12px 10px 10px 10px; font-weight: 600; }}
QGroupBox::title {{ subcontrol-origin: margin; subcontrol-position: top left; left: 10px; top: 1px; color: {t.muted};
                   font-size: 8pt; }}
QTabWidget::pane {{ background: {t.card}; border: 1px solid {t.border}; border-radius: {RADIUS_CARD}px; top: -1px; }}
QPushButton {{ background: {t.card}; border: 1px solid {t.border}; border-radius: {RADIUS_CONTROL}px; padding: 4px 10px;
              min-height: 16px; }}
QPushButton:hover {{ background: {t.card_alt}; border-color: {t.muted}; }}
QPushButton:pressed {{ background: {t.border}; }}
QPushButton:disabled {{ color: {t.muted}; }}
QPushButton:focus {{ border: 1px solid {t.accent}; }}
QPushButton::menu-indicator {{ width: 0px; }}
QComboBox, QSpinBox {{ background: {t.card}; border: 1px solid {t.border}; border-radius: {RADIUS_CONTROL}px; padding: 3px 8px;
                       min-height: 16px; }}
QComboBox:focus, QSpinBox:focus {{ border: 1px solid {t.accent}; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox QAbstractItemView {{ background: {t.card}; border: 1px solid {t.border}; border-radius: {RADIUS_CONTROL}px;
                              selection-background-color: {t.accent}; selection-color: {t.accent_text}; padding: 2px; }}
QCheckBox {{ spacing: 6px; }}
QCheckBox::indicator {{ width: 14px; height: 14px; border-radius: 2px; border: 1px solid {t.border}; background: {t.card}; }}
QCheckBox::indicator:checked {{ background: {t.accent}; border: 1px solid {t.accent}; }}
QCheckBox:disabled {{ color: {t.muted}; }}
QTableWidget, QTableView {{ background: {t.card}; alternate-background-color: {t.card_alt}; border: 1px solid {t.border};
                           border-radius: {RADIUS_CARD}px; gridline-color: transparent; selection-background-color: {t.accent};
                           selection-color: {t.accent_text}; outline: none; }}
QTableWidget::item {{ padding: 2px 8px; }}
QHeaderView::section {{ background: {t.card}; color: {t.muted}; border: none; border-bottom: 1px solid {t.border};
                       padding: 4px 8px; font-size: 8pt; font-weight: 600; }}
QTextBrowser, QTextEdit {{ background: {t.card}; border: 1px solid {t.border}; border-radius: {RADIUS_CARD}px; padding: 8px; }}
QSplitter::handle {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {t.border}; border-radius: 3px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0px; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QToolTip {{ background: {t.card_alt}; color: {t.text}; border: 1px solid {t.border}; border-radius: {RADIUS_CONTROL}px; padding: 4px; }}
QMenu {{ background: {t.card}; border: 1px solid {t.border}; border-radius: {RADIUS_CONTROL}px; padding: 4px; }}
QMenu::item {{ padding: 4px 16px; border-radius: 2px; }}
QMenu::item:selected {{ background: {t.accent}; color: {t.accent_text}; }}
QMessageBox {{ background: {t.card}; }}
QFrame#card {{ background: {t.card}; border: 1px solid {t.border}; border-radius: {RADIUS_CARD}px; }}
QFrame#statCard {{ background: {t.card}; border: 1px solid {t.border}; border-radius: {RADIUS_CARD}px; }}
QLabel#statNumber {{ font-family: {MONO_FAMILY}; font-size: 18pt; font-weight: 600; color: {t.text}; }}
QLabel#statCaption {{ color: {t.muted}; font-size: 8pt; font-weight: 600; }}
QLabel#sectionTitle {{ font-size: 8pt; font-weight: 700; color: {t.muted}; }}
QLabel#sectionSubtitle {{ color: {t.muted}; font-size: 8pt; }}
QMainWindow {{ background: {t.window}; }}
QFrame#navRail {{ background: {t.card}; border: 1px solid {t.border}; border-radius: {RADIUS_CARD}px; }}
QPushButton#navItem {{ text-align: left; padding: 6px 10px; border: none; border-left: 2px solid transparent;
                      border-radius: 0px; background: transparent; color: {t.muted}; font-weight: 500; }}
QPushButton#navItem:hover {{ color: {t.text}; background: {t.card_alt}; }}
QPushButton#navItem:checked {{ color: {t.text}; background: {t.card_alt}; border-left: 2px solid {t.accent}; font-weight: 600; }}
"""


def _dark_palette() -> QPalette:
    p = QPalette()
    for role, c in ((QPalette.Window, DARK.card), (QPalette.WindowText, DARK.text), (QPalette.Base, DARK.card),
                    (QPalette.AlternateBase, DARK.card_alt), (QPalette.ToolTipBase, DARK.card_alt), (QPalette.ToolTipText, DARK.text),
                    (QPalette.Text, DARK.text), (QPalette.Button, DARK.card), (QPalette.ButtonText, DARK.text),
                    (QPalette.Highlight, QColor(DARK.accent)), (QPalette.HighlightedText, QColor(DARK.accent_text)),
                    (QPalette.Link, QColor(DARK.accent)), (QPalette.PlaceholderText, QColor(DARK.muted))):
        p.setColor(role, QColor(c) if isinstance(c, str) else c)
    p.setColor(QPalette.Disabled, QPalette.Text, QColor(DARK.muted))
    p.setColor(QPalette.Disabled, QPalette.ButtonText, QColor(DARK.muted))
    return p


def system_is_dark() -> bool:
    try:
        return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except AttributeError:
        return False


def apply_theme(app: QApplication, theme: str) -> None:
    """Apply the palette and stylesheet. theme: system | light | dark."""
    app.setStyle("Fusion")
    dark = theme == "dark" or (theme == "system" and system_is_dark())
    if dark:
        app.setPalette(_dark_palette())
        app.setStyleSheet(stylesheet(DARK))
    else:
        app.setPalette(app.style().standardPalette())
        app.setStyleSheet(stylesheet(LIGHT))
