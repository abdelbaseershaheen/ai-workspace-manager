"""Small visual building blocks: stat cards, a bar chart, section headings. No business logic."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget

# Validated colours (dataviz reference palette): categorical slots for series, status steps for state.
SERIES_BLUE = "#257de0"
STATUS_WARNING = "#fbb315"
STATUS_CRITICAL = "#dc3c3d"
STATUS_GOOD = "#0aac23"
NEUTRAL = "#8e8e93"


class StatCard(QFrame):
    """One headline number with its label. The accent bar carries the status colour; the label carries the meaning."""

    def __init__(self, label: str, accent: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("statCard")
        self._accent = accent
        self.bar = QFrame()
        self.bar.setObjectName("statBar")
        self.bar.setFixedWidth(2)
        self.number = QLabel("0")
        self.number.setObjectName("statNumber")
        self.caption = QLabel(label)
        self.caption.setObjectName("statCaption")
        text = QVBoxLayout()
        text.setSpacing(0)
        text.addWidget(self.number)
        text.addWidget(self.caption)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 8, 12, 8)
        row.setSpacing(12)
        row.addWidget(self.bar)
        row.addLayout(text, 1)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.set_value(0)

    def set_value(self, n: int) -> None:
        """Show ``n``. A zero keeps full text contrast; only the accent bar goes quiet."""
        self.number.setText(str(n))
        bar = self._accent if n else NEUTRAL
        self.bar.setStyleSheet(f"QFrame#statBar {{ background: {bar}; border-radius: 2px; }}")


class BarChart(QWidget):
    """Horizontal bars with a value label and a name label on each bar. Labels carry meaning; colour only groups."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rows: list[tuple[str, int, str]] = []
        self.setMinimumHeight(96)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)

    def set_rows(self, rows: list[tuple[str, int, str]]) -> None:
        """Rows of (label, value, hex colour), drawn top to bottom in the order given."""
        self._rows = rows
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt override)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        width, row_h = self.width(), 24
        label_w, value_w = 150, 44
        bar_x = label_w + 8
        bar_max = max(width - bar_x - value_w - 12, 40)
        biggest = max((v for _, v, _ in self._rows), default=0) or 1
        f = QFont(self.font())
        f.setPointSize(10)
        p.setFont(f)
        for i, (label, value, color) in enumerate(self._rows):
            y = i * row_h + 4
            p.setPen(self.palette().text().color())
            p.drawText(QRectF(0, y, label_w, row_h - 8), Qt.AlignRight | Qt.AlignVCenter, label)
            track = QRectF(bar_x, y + 5, bar_max, row_h - 16)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(128, 128, 128, 40))
            p.drawRoundedRect(track, 4, 4)
            if value:
                w = max(track.width() * value / biggest, 6)
                p.setBrush(QColor(color))
                p.drawRoundedRect(QRectF(bar_x, y + 5, w, row_h - 16), 4, 4)
            p.setPen(QPen(self.palette().text().color()))
            p.drawText(QRectF(bar_x + bar_max + 8, y, value_w, row_h - 8), Qt.AlignLeft | Qt.AlignVCenter, str(value))
        p.end()


class SectionHeading(QWidget):
    """A visible heading with a muted one-line explanation, so each area reads as its own section."""

    def __init__(self, title: str, subtitle: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(2, 6, 2, 2)
        v.setSpacing(0)
        t = QLabel(title.upper())  # console-style section label
        t.setObjectName("sectionTitle")
        v.addWidget(t)
        if subtitle:
            s = QLabel(subtitle)
            s.setObjectName("sectionSubtitle")
            s.setWordWrap(True)  # never let subtitle length set the window's minimum width
            v.addWidget(s)


class NavRail(QWidget):
    """Left sidebar with one button per page, beside a stacked content area. Replaces the top tab bar.

    Pages are added with ``add_page``; the returned index is stable, so callers can switch to it later.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._buttons: list[QPushButton] = []
        self._titles: list[str] = []
        side = QVBoxLayout()
        side.setContentsMargins(8, 8, 8, 8)
        side.setSpacing(4)
        self._side_layout = side
        self._stack = QStackedWidget()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(14)
        rail = QFrame()
        rail.setObjectName("navRail")
        rail.setLayout(side)
        rail.setFixedWidth(184)
        row.addWidget(rail)
        row.addWidget(self._stack, 1)
        side.addStretch(1)

    def add_page(self, title: str, page: QWidget) -> int:
        """Append ``page`` with a sidebar entry labelled ``title``; return its index."""
        index = self._stack.addWidget(page)
        btn = QPushButton(title)
        btn.setObjectName("navItem")
        btn.setCheckable(True)
        btn.setAccessibleName(title)
        btn.clicked.connect(lambda _checked=False, i=index: self.setCurrentIndex(i))
        self._buttons.append(btn)
        self._titles.append(title)
        # insert above the trailing stretch
        self._side_layout.insertWidget(self._side_layout.count() - 1, btn)
        if index == 0:
            self.setCurrentIndex(0)
        return index

    def set_title(self, index: int, title: str) -> None:
        """Change the label of page ``index`` (e.g. to show a count)."""
        self._titles[index] = title
        self._buttons[index].setText(title)
        self._buttons[index].setAccessibleName(title)

    def setCurrentIndex(self, index: int) -> None:  # noqa: N802 (Qt-style name kept for callers)
        """Show page ``index`` and mark its sidebar entry as selected."""
        self._stack.setCurrentIndex(index)
        for i, btn in enumerate(self._buttons):
            btn.setChecked(i == index)

    def currentIndex(self) -> int:  # noqa: N802
        """Index of the visible page."""
        return self._stack.currentIndex()
