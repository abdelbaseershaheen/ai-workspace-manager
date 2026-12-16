"""Flow layout: lays widgets out left to right and wraps to a new row when the width runs out.

Used for button bars so that a narrow window wraps the buttons instead of forcing the
window wider than the screen. Based on the standard Qt flow-layout pattern.
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QLayout, QLayoutItem, QWidget


class FlowLayout(QLayout):
    """Layout that places items in rows and wraps them when the available width is exceeded.

    Its minimum size is the largest single item, so a window using it can be made narrow
    without clipping any one button.
    """

    def __init__(self, parent: QWidget | None = None, spacing: int = 6) -> None:
        """Create the layout.

        Args:
            parent: Optional parent widget.
            spacing: Horizontal and vertical gap between items, in pixels.
        """
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._spacing = spacing

    def addItem(self, item: QLayoutItem) -> None:
        """Append an item (called by QLayout.addWidget)."""
        self._items.append(item)

    def count(self) -> int:
        """Return the number of items in the layout."""
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        """Return the item at ``index``, or None if out of range."""
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:
        """Remove and return the item at ``index``, or None if out of range."""
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:
        """Report that the layout does not want extra space in either direction."""
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        """Height depends on the width because items wrap."""
        return True

    def heightForWidth(self, width: int) -> int:
        """Return the total height needed to lay the items out in ``width`` pixels."""
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:
        """Place every item inside ``rect``, wrapping rows as needed."""
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        """Return the preferred size, which equals the minimum size."""
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        """Return the largest single item's minimum size plus the layout margins."""
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        return size + QSize(margins.left() + margins.right(), margins.top() + margins.bottom())

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        """Lay items out row by row; return the height used.

        Args:
            rect: Area available to the layout.
            test_only: If True, only compute the height without moving items.

        Returns:
            Height in pixels consumed by all rows, including the bottom margin.
        """
        margins = self.contentsMargins()
        area = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        x = area.x()
        y = area.y()
        row_height = 0
        for item in self._items:
            hint = item.sizeHint()
            next_x = x + hint.width() + self._spacing
            if next_x - self._spacing > area.right() and row_height > 0:
                x = area.x()
                y += row_height + self._spacing
                next_x = x + hint.width() + self._spacing
                row_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x = next_x
            row_height = max(row_height, hint.height())
        return y + row_height - rect.y() + margins.bottom()
