"""! Compact Qt workspace picker independent of storage and authentication."""

from html import escape

from PySide6.QtCore import QItemSelectionModel, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QListWidget, QListWidgetItem


def _marker(active):
    """! Keep a visible check next to the open workspace even during keyboard navigation."""
    image = QPixmap(48, 48)
    image.fill(Qt.GlobalColor.transparent)
    image.setDevicePixelRatio(3)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if active:
            painter.setBrush(QColor("#86dfcd"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QRectF(1, 1, 14, 14))
            painter.setPen(QPen(QColor("#173f43"), 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(4.6, 8), QPointF(7, 10.4))
            painter.drawLine(QPointF(7, 10.4), QPointF(11.5, 5.7))
        else:
            painter.setPen(QPen(QColor("#95b4c6"), 1.4))
            painter.drawEllipse(QRectF(2.5, 2.5, 11, 11))
    icon = QIcon(image)
    icon.addPixmap(image, QIcon.Mode.Selected)
    return icon


class WorkspaceList(QListWidget):
    """! Keep the open workspace selected until the host confirms a switch."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("workspaceList")
        self.setAccessibleName("Workspaces")
        self.setAccessibleDescription("Choose a workspace with a click or the arrow keys and Enter.")
        self.setIconSize(QSize(16, 16))
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.setUniformItemSizes(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        self._markers = (_marker(False), _marker(True))
        self._active_row = -1
        self._switch = None
        self.clicked.connect(self._request)

    @staticmethod
    def _name(item, name):
        item.setText(name)
        item.setToolTip(f"<span>{escape(name)}</span>")

    def set_choices(self, choices, make_active):
        """! Replace visible choices without dispatching an activation.

        @param choices Sequence of (identity, display name, is active) tuples.
        @param make_active Callback accepting the requested identity.
        """
        self.clear()
        self._active_row = -1
        self._switch = make_active
        height = max(34, self.fontMetrics().height() + 12)
        self.setMinimumHeight(height)
        self.setMaximumHeight(height * min(5, max(1, len(choices))))
        for row, (identity, name, active) in enumerate(choices):
            item = QListWidgetItem()
            self._name(item, name)
            item.setData(Qt.ItemDataRole.UserRole, identity)
            item.setIcon(self._markers[bool(active)])
            item.setSizeHint(QSize(1, height))
            if active:
                self._active_row = row
                item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, "Active workspace")
                font = item.font()
                font.setBold(True)
                item.setFont(font)
            self.addItem(item)
        self.setCurrentRow(self._active_row, QItemSelectionModel.SelectionFlag.ClearAndSelect)

    def rename_active(self, name):
        """! Reflect edits without disturbing the row currently browsed by keyboard."""
        if self._active_row >= 0 and self.item(self._active_row).text() != name:
            self._name(self.item(self._active_row), name)

    def selectionCommand(self, index, event=None):
        """! Let arrows move focus while retaining the confirmed selection."""
        return QItemSelectionModel.SelectionFlag.NoUpdate

    def keyPressEvent(self, event):
        """! Support keyboard activation without dispatching twice on a single click."""
        if event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return, Qt.Key.Key_Space):
            if not event.isAutoRepeat():
                self._request(self.currentIndex())
            event.accept()
            return
        super().keyPressEvent(event)

    def _request(self, index):
        if index.isValid() and index.row() != self._active_row and self._switch:
            self._switch(index.data(Qt.ItemDataRole.UserRole))
