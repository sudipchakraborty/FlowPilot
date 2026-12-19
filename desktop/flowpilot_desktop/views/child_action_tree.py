"""! A reusable tree with an add-child action beside each row's expansion arrow."""

from PySide6.QtCore import QEvent, QRect, Qt, Signal
from PySide6.QtGui import QPen
from PySide6.QtWidgets import QHeaderView, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QToolTip, QTreeWidget


class _NameDelegate(QStyledItemDelegate):
    """! Reserve a separate space inside the name cell, leaving Qt's branch control intact."""

    def paint(self, painter, option, index):
        button = self.parent().child_button_rect(index, option.rect)
        if button.isEmpty():
            super().paint(painter, option, index)
            return
        content = QStyleOptionViewItem(option)
        if option.direction == Qt.LayoutDirection.RightToLeft:
            content.rect.setRight(button.left() - 1)
        else:
            content.rect.setLeft(button.right() + 1)
        super().paint(painter, content, index)
        painter.save()
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(button.left(), option.rect.top(), button.width(), option.rect.height(),
                             option.palette.highlight())
        painter.translate(button.toRectF().center())
        painter.setPen(QPen(option.palette.link().color(), 2))
        painter.drawLine(-4, 0, 4, 0)
        painter.drawLine(0, -4, 0, 4)
        painter.restore()


class ChildActionTree(QTreeWidget):
    """! Request a child for a specific row without interfering with expansion or dragging.

    @param id_role Data role containing a stable string identifier on column zero.
    @param link_columns Other columns that use a pointing hand for their own actions.
    @param parent Owning widget.
    """

    child_requested = Signal(str)

    def __init__(self, parent=None, *, id_role, link_columns=()):
        super().__init__(parent)
        self.editable = True
        self._id_role = id_role
        self._link_columns = link_columns
        self._pressed_parent = None
        self._minimum_name_width = 0
        self.setMouseTracking(True)
        self.setHorizontalScrollMode(QTreeWidget.ScrollMode.ScrollPerPixel)
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.header().sectionResized.connect(self._column_resized)
        self.setItemDelegateForColumn(0, _NameDelegate(self))

    def fit_name_column(self, rows):
        """! Reserve space for indentation, the plus, an icon and a readable label.

        @param rows Tree items in parent-before-child order, including collapsed branches.
        """
        depths = {}
        for row in rows:
            depths[row] = depths.get(row.parent(), 0) + 1
        self._minimum_name_width = (max(depths.values(), default=0) + 1) * self.indentation() + 100
        self._stretch_name()

    def _stretch_name(self):
        available = self.viewport().width() - sum(self.columnWidth(i) for i in range(1, self.columnCount()))
        self.setColumnWidth(0, max(self._minimum_name_width, available))

    def _column_resized(self, column, old_size, new_size):
        if column != 0:
            self._stretch_name()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._stretch_name()

    def child_button_rect(self, index, cell=None):
        """! Return the same viewport rectangle for painting, clicking and tooltips."""
        if not self.editable or index.column() != 0 or index.data(self._id_role) is None:
            return QRect()
        if cell is None:
            cell = self.visualRect(index)
        size = min(self.indentation(), cell.height())
        if cell.width() < size:
            return QRect()
        x = cell.right() + 1 - size if self.isRightToLeft() else cell.left()
        return QRect(x, cell.top() + (cell.height() - size) // 2, size, size)

    def _button_at(self, point):
        index = self.indexAt(point)
        return index if self.child_button_rect(index).contains(point) else None

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.ToolTip:
            button = self.child_button_rect(self.indexAt(event.pos()))
            if button.contains(event.pos()):
                QToolTip.showText(event.globalPos(), "Add child item or subproject", self.viewport(), button)
                return True
        if event.type() == QEvent.Type.MouseButtonDblClick and self._button_at(event.position().toPoint()) is not None:
            return True
        return super().viewportEvent(event)

    def mouseMoveEvent(self, event):
        point = event.position().toPoint()
        index = self.indexAt(point)
        if self.editable and (index.column() in self._link_columns or self.child_button_rect(index).contains(point)):
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.viewport().unsetCursor()
        if self._pressed_parent is None:
            super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            index = self._button_at(event.position().toPoint())
            if index is not None:
                self._pressed_parent = index.data(self._id_role)
                # Do not let Qt scroll the button away from the mouse before release.
                auto_scroll = self.hasAutoScroll()
                self.setAutoScroll(False)
                self.setCurrentIndex(index)
                self.setAutoScroll(auto_scroll)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._pressed_parent is not None:
            parent_id, self._pressed_parent = self._pressed_parent, None
            index = self._button_at(event.position().toPoint())
            event.accept()
            if index is not None and index.data(self._id_role) == parent_id:
                self.request_child(parent_id)
            return
        super().mouseReleaseEvent(event)

    def request_child(self, parent_id):
        """! Reveal a new child after a synchronous save, keeping cancelled branches closed."""
        parent = self.currentItem()
        if not self.editable or parent is None or parent.data(0, self._id_role) != parent_id:
            return
        previous_count = parent.childCount()
        self.child_requested.emit(parent_id)
        # Saving rebuilds the tree. Only use the replacement row after the signal returns.
        parent = self.currentItem()
        if (parent is not None and parent.data(0, self._id_role) == parent_id
                and parent.childCount() > previous_count):
            parent.setExpanded(True)
            self.scrollToItem(parent.child(parent.childCount() - 1))
