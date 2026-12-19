"""! Mouse reordering for grouped Qt lists."""

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QApplication, QListWidget


class ReorderableList(QListWidget):
    """! Preview a move and ask the owner to save it without mutating the list.

    @param group_for_row Callable returning a group key for a QListWidgetItem or
        None for a fixed row. Omit the callable to disable dragging.
    @param parent Owning widget.
    @signal move_requested Source and final row indices within the displayed list.
    """

    move_requested = Signal(int, int)

    def __init__(self, parent=None, *, group_for_row=None):
        super().__init__(parent)
        self._group_for_row = group_for_row
        self._source = None
        self._cancelled = False
        self._indicator = None
        self._scroll_timer = QTimer(self, interval=90)
        self._scroll_timer.timeout.connect(self._scroll_at_edge)
        self.model().modelAboutToBeReset.connect(self._cancel_drag)

    def mousePressEvent(self, event):
        """! Let Qt handle selection and checkboxes until a real drag begins."""
        self._cancel_drag()
        self._cancelled = False
        # Leave modified gestures to Qt for range and individual selection.
        if (self._group_for_row and event.button() == Qt.MouseButton.LeftButton
                and event.modifiers() == Qt.KeyboardModifier.NoModifier):
            self._press = event.position().toPoint()
            row = self.itemAt(self._press)
            if row is not None and self._group_for_row(row) is not None:
                self._source = row
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._cancelled and event.buttons() & Qt.MouseButton.LeftButton:
            event.accept()
            return
        if self._source is None or not event.buttons() & Qt.MouseButton.LeftButton:
            super().mouseMoveEvent(event)
            return
        self._pointer = event.position().toPoint()
        if not self._scroll_timer.isActive():
            if (self._pointer - self._press).manhattanLength() < QApplication.startDragDistance():
                return
            self._scroll_timer.start()
        self._preview()
        event.accept()

    def _target(self, point):
        """! Only other rows in the same group can receive the dragged row."""
        # Qt can resolve offscreen items even after the pointer leaves the list.
        if not self.viewport().rect().contains(point):
            return None
        target = self.itemAt(point)
        if (target is not None and target is not self._source
                and self._group_for_row(target) == self._group_for_row(self._source)):
            return target
        return None

    def _preview(self):
        target = self._target(self._pointer)
        self._indicator = None
        if target is not None:
            rect = self.visualItemRect(target)
            self._indicator = rect.top() if self.row(target) < self.row(self._source) else rect.bottom()
        self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor if target else Qt.CursorShape.ForbiddenCursor)
        self.viewport().update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._indicator is not None:
            with QPainter(self.viewport()) as painter:
                painter.setPen(QPen(self.palette().link().color(), 2))
                painter.drawLine(2, self._indicator, self.viewport().width() - 3, self._indicator)

    def _scroll_at_edge(self):
        """! Keep scrolling long lists while the mouse rests near an edge."""
        if not self.viewport().rect().contains(self._pointer):
            return
        y = self._pointer.y()
        margin = self.autoScrollMargin()
        bar = self.verticalScrollBar()
        if y < margin:
            bar.triggerAction(bar.SliderAction.SliderSingleStepSub)
        elif y >= self.viewport().height() - margin:
            bar.triggerAction(bar.SliderAction.SliderSingleStepAdd)

    def scrollContentsBy(self, dx, dy):
        """! Recheck the row under a stationary pointer after scrolling."""
        super().scrollContentsBy(dx, dy)
        if self._scroll_timer.isActive():
            self._preview()

    def _cancel_drag(self):
        if self._scroll_timer.isActive():
            self._scroll_timer.stop()
            self.viewport().unsetCursor()
            self._indicator = None
            self.viewport().update()
        self._source = None

    def hideEvent(self, event):
        self._cancel_drag()
        super().hideEvent(event)

    def keyPressEvent(self, event):
        if self._source is not None and event.key() == Qt.Key.Key_Escape:
            self._cancel_drag()
            self._cancelled = True
            event.accept()
            return
        super().keyPressEvent(event)

    def mouseReleaseEvent(self, event):
        """! Finish the gesture before a save can replace the displayed rows."""
        if event.button() == Qt.MouseButton.LeftButton and self._cancelled:
            # Qt treats a release over the original checkbox as a click, even after Escape.
            self._cancelled = False
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._scroll_timer.isActive():
            source = self.row(self._source)
            target = self._target(event.position().toPoint())
            self._cancel_drag()
            event.accept()
            if target is not None:
                self.move_requested.emit(source, self.row(target))
            return
        self._cancel_drag()
        super().mouseReleaseEvent(event)
