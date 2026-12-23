"""! Local Ctrl+wheel text sizing for Qt scroll areas."""

from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtWidgets import QAbstractItemView


class TextZoom(QObject):
    """! Resize related text views together without changing the application font.

    @param parent Owner of this zoom state.
    @param views Scroll areas to resize. Lists should use per-pixel vertical scrolling.
    @param minimum Smallest font size in points.
    @param maximum Largest font size in points.
    """

    def __init__(self, parent, *views, minimum=7, maximum=26):
        super().__init__(parent)
        self._views = views
        self._minimum = minimum
        self._maximum = maximum
        self._remainder = 0
        for view in views:
            self.watch(view.viewport())

    def watch(self, widget):
        """! Route wheel input from a viewport or a temporary child editor."""
        widget.installEventFilter(self)

    def eventFilter(self, widget, event):
        """! Accumulate small wheel movements and leave ordinary scrolling to Qt."""
        if event.type() != QEvent.Type.Wheel or not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            return False
        delta = event.angleDelta().y() or event.pixelDelta().y() * 3
        if not delta:
            return False
        self._remainder += delta
        steps = int(self._remainder / 120)
        self._remainder -= steps * 120
        if steps:
            for view in self._views:
                font = view.font()
                size = font.pointSizeF()
                target = max(self._minimum, min(self._maximum, size + steps))
                if target == size:
                    continue
                font.setPointSizeF(target)
                if isinstance(view, QAbstractItemView):
                    self._resize_list(view, font, event.globalPosition().toPoint())
                else:
                    view.setFont(font)
        event.accept()
        return True

    @staticmethod
    def _resize_list(view, font, global_point):
        """! Keep the same part of the row under the pointer as wrapped text reflows."""
        viewport = view.viewport()
        point = viewport.mapFromGlobal(global_point)
        if not viewport.rect().contains(point):
            point = QPoint(1, 1)
        index = view.indexAt(point)
        before = view.visualRect(index)
        view.setFont(font)
        view.doItemsLayout()
        if index.isValid() and before.height():
            after = view.visualRect(index)
            fraction = (point.y() - before.top()) / before.height()
            offset = after.top() + round(fraction * after.height()) - point.y()
            bar = view.verticalScrollBar()
            bar.setValue(bar.value() + offset)
