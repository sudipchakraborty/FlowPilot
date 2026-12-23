"""! Native file-row selection, keeping link activation separate from selection gestures."""

from PySide6.QtCore import QItemSelection, QItemSelectionModel, Qt, Signal
from PySide6.QtWidgets import QApplication, QTableWidget


class DocumentTable(QTableWidget):
    """! Select visible rows and open names only on an unmodified, stationary left click.

    @signal name_clicked Row of the clicked filename in the first column.
    """

    name_clicked = Signal(int)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._press = None

    def select_rows(self, rows):
        """! Replace the selection with visible row ranges in ascending order."""
        selection = QItemSelection()
        start = end = None
        for row in rows:
            if self.isRowHidden(row):
                continue
            if start is None or row != end + 1:
                if start is not None:
                    selection.select(self.model().index(start, 0), self.model().index(end, 0))
                start = row
            end = row
        if start is not None:
            selection.select(self.model().index(start, 0), self.model().index(end, 0))
        flags = QItemSelectionModel.SelectionFlag
        self.selectionModel().select(selection, flags.ClearAndSelect | flags.Rows)

    def selectAll(self):
        """! Scope native Ctrl+A to the current search results."""
        self.select_rows(range(self.rowCount()))

    def mousePressEvent(self, event):
        self._press = None
        point = event.position().toPoint()
        if event.button() == Qt.MouseButton.RightButton:
            index = self.indexAt(point)
            if index.isValid() and not self.selectionModel().isSelected(index):
                self.selectRow(index.row())
            self.setFocus()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            self._press = point
            self._anchor = self.rowAt(point.y())
            self._dragged = False
        super().mousePressEvent(event)

    def _extend_drag(self, point):
        """! Qt stops extending a range in empty space below the last document."""
        if self._press is None:
            return
        self._dragged |= (point - self._press).manhattanLength() >= QApplication.startDragDistance()
        if not self._dragged:
            return
        end = self.rowAt(max(0, min(point.y(), self.viewport().height() - 1)))
        if (self._anchor < 0) != (end < 0):
            self.select_rows(range(max(self._anchor, end), self.rowCount()))

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._extend_drag(event.position().toPoint())

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            event.accept()
            return
        super().mouseReleaseEvent(event)
        point = event.position().toPoint()
        self._extend_drag(point)
        press, self._press = self._press, None
        if (press is not None and not self._dragged and self.columnAt(point.x()) == 0
                and event.button() == Qt.MouseButton.LeftButton
                and event.modifiers() == Qt.KeyboardModifier.NoModifier
                and self.indexAt(press) == self.indexAt(point)):
            self.name_clicked.emit(self.rowAt(point.y()))
