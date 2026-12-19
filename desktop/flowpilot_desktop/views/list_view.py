"""Hierarchical native list with sibling insertion, nesting, and root move targets."""

from PySide6.QtCore import QDate, QEvent, QMimeData, QRect, Qt, Signal
from PySide6.QtGui import QDrag, QPainter, QPen, QTextCharFormat
from PySide6.QtWidgets import (
    QAbstractItemView, QCalendarWidget, QHBoxLayout, QHeaderView, QLabel, QMenu, QPushButton,
    QToolButton, QToolTip, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget, QWidgetAction,
)

from .shared import (
    ITEM_ID, TREE_DROP_HINT, configure_tree, decorate_row, displayed_sibling_ids, item_identity,
    item_menu, paint_tree_drop, status_icon, tree_drop_at,
)
from .view_model import PRIORITY_LABELS, arranged_rows, day_label

_LIST_MIME = "application/x-flowpilot-desktop-tree-item"
_EDIT_FIELDS = {1: "statusId", 2: "assigneeId", 3: "priority", 4: "dueDate"}


def _source_id(event):
    return bytes(event.mimeData().data(_LIST_MIME)).decode("utf-8", errors="replace")


def _date_picker(menu, item, commit):
    """Place a nullable due-date picker directly in the cell popup."""
    calendar = QCalendarWidget()
    calendar.setAccessibleName("Due date")
    calendar.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
    # Qt's default red weekends and black arrows have poor contrast on dark backgrounds.
    weekend = QTextCharFormat()
    weekend.setForeground(menu.palette().link())
    for day in (Qt.DayOfWeek.Saturday, Qt.DayOfWeek.Sunday):
        calendar.setWeekdayTextFormat(day, weekend)
    for name, previous in (("prev", True), ("next", False)):
        button = calendar.findChild(QToolButton, f"qt_calendar_{name}month")
        if button is not None:
            left = previous != menu.isRightToLeft()
            button.setArrowType(Qt.ArrowType.LeftArrow if left else Qt.ArrowType.RightArrow)
    start = QDate.fromString(item.get("startDate") or "", Qt.DateFormat.ISODate)
    due = QDate.fromString(item.get("dueDate") or "", Qt.DateFormat.ISODate)
    calendar.setDateRange(start if start.isValid() else QDate(1, 1, 1), QDate(9999, 12, 31))
    calendar.setSelectedDate(due if due.isValid() else QDate.currentDate())
    action = QWidgetAction(menu)
    action.setDefaultWidget(calendar)
    menu.addAction(action)
    menu.addAction("Clear due date", lambda: commit(None)).setEnabled(bool(item.get("dueDate")))

    def choose(day):
        menu.close()
        commit(day.toString(Qt.DateFormat.ISODate))

    calendar.clicked.connect(choose)
    calendar.activated.connect(choose)
    return calendar


class _WorkTree(QTreeWidget):
    """Render drag previews while delegating actual changes to the workspace controller."""

    move_requested = Signal(str, object, object)
    child_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.by_id = {}
        self.editable = True
        self.leaf_ids = set()
        self._pressed_leaf = None
        self._target_rect = None
        self._target_mode = None
        configure_tree(self)
        self.setMouseTracking(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setDropIndicatorShown(False)

    def _child_button_rect(self, index):
        """Use only the last indentation slot, immediately beside the item icon."""
        if not self.editable or index.column() != 0 or index.data(ITEM_ID) not in self.leaf_ids:
            return QRect()
        cell = self.visualRect(index)
        size = self.indentation()
        x = cell.right() + 1 if self.isRightToLeft() else cell.left() - size
        return QRect(x, cell.top() + (cell.height() - size) // 2, size, size)

    def _child_button_at(self, point):
        index = self.indexAt(point)
        return index if self._child_button_rect(index).contains(point) else None

    def drawBranches(self, painter, rect, index):  # noqa: N802 -- Qt override.
        super().drawBranches(painter, rect, index)
        button = self._child_button_rect(index)
        if button.isEmpty():
            return
        painter.save()
        painter.translate(button.toRectF().center())
        painter.setPen(QPen(self.palette().link().color(), 2))
        painter.drawLine(-4, 0, 4, 0)
        painter.drawLine(0, -4, 0, 4)
        painter.restore()

    def viewportEvent(self, event):  # noqa: N802 -- Qt override.
        if event.type() == QEvent.Type.ToolTip:
            button = self._child_button_rect(self.indexAt(event.pos()))
            if button.contains(event.pos()):
                QToolTip.showText(event.globalPos(), "Add child item", self.viewport(), button)
                return True
        return super().viewportEvent(event)

    def mouseMoveEvent(self, event):  # noqa: N802 -- Qt override.
        point = event.position().toPoint()
        index = self.indexAt(point)
        if self.editable and (index.column() in _EDIT_FIELDS or self._child_button_rect(index).contains(point)):
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.viewport().unsetCursor()
        if self._pressed_leaf is None:
            super().mouseMoveEvent(event)

    def mousePressEvent(self, event):  # noqa: N802 -- Qt override.
        if event.button() == Qt.MouseButton.LeftButton:
            index = self._child_button_at(event.position().toPoint())
            if index is not None:
                self._pressed_leaf = index.data(ITEM_ID)
                self.setCurrentIndex(index)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):  # noqa: N802 -- Qt override.
        if event.button() == Qt.MouseButton.LeftButton and self._pressed_leaf is not None:
            parent_id, self._pressed_leaf = self._pressed_leaf, None
            index = self._child_button_at(event.position().toPoint())
            event.accept()
            if index is not None and index.data(ITEM_ID) == parent_id:
                self.child_requested.emit(parent_id)
            return
        super().mouseReleaseEvent(event)

    def startDrag(self, supported_actions):  # noqa: N802 -- Qt override.
        """Start a typed internal drag without handing the item model to Qt for mutation."""
        source = item_identity(self.currentItem())
        if source:
            mime = QMimeData()
            mime.setData(_LIST_MIME, source.encode("utf-8"))
            drag = QDrag(self)
            drag.setMimeData(mime)
            drag.exec(Qt.DropAction.MoveAction)
            self._preview()

    def dragEnterEvent(self, event):  # noqa: N802 -- Qt override.
        """Accept drags produced by the work tree."""
        if event.mimeData().hasFormat(_LIST_MIME):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):  # noqa: N802 -- Qt override.
        """Highlight a valid insertion or nesting target."""
        if not event.mimeData().hasFormat(_LIST_MIME):
            event.ignore()
            return
        destination, rect, mode = self._destination(event)
        if destination is None:
            self._preview()
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()
        self._preview(rect, mode)

    def dragLeaveEvent(self, event):  # noqa: N802 -- Qt override.
        """Clear the preview when leaving this tree."""
        super().dragLeaveEvent(event)
        self._preview()

    def dropEvent(self, event):  # noqa: N802 -- Qt override.
        """Submit one move command without editing the Qt tree model."""
        self._preview()
        if not event.mimeData().hasFormat(_LIST_MIME):
            event.ignore()
            return
        destination, _, _ = self._destination(event)
        if destination is None:
            event.ignore()
            return
        source_id = _source_id(event)
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()
        self.move_requested.emit(source_id, *destination)

    def paintEvent(self, event):  # noqa: N802 -- Qt override.
        """Draw a line for insertion or outlined row for nesting."""
        super().paintEvent(event)
        if self._target_rect is None:
            return
        with QPainter(self.viewport()) as painter:
            paint_tree_drop(painter, self._target_rect, self._target_mode, self.palette().link().color())

    def _destination(self, event):
        return tree_drop_at(self, event, _source_id(event), self.by_id, allow_upper_edge=True)

    def _preview(self, rect=None, mode=None):
        if rect != self._target_rect or mode != self._target_mode:
            self._target_rect = rect
            self._target_mode = mode
            self.viewport().update()


class _RootDropTarget(QLabel):
    """A stable drag target for promotion to the workspace root."""

    promoted = Signal(str)

    def __init__(self, parent=None):
        super().__init__("Drop at workspace root", parent)
        self.setObjectName("moveDropZone")
        self.setAcceptDrops(True)
        self.setMargin(6)

    def dragEnterEvent(self, event):  # noqa: N802 -- Qt override.
        """Highlight the target for a work-item drag."""
        if event.mimeData().hasFormat(_LIST_MIME):
            self.setText("Release to move to workspace root")
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):  # noqa: N802 -- Qt override.
        """Reset the target label."""
        self.setText("Drop at workspace root")
        event.accept()

    def dragMoveEvent(self, event):  # noqa: N802 -- Qt override.
        """Keep the workspace root actionable throughout the hover."""
        if event.mimeData().hasFormat(_LIST_MIME):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):  # noqa: N802 -- Qt override.
        """Report the item identity and let the workspace validate its new position."""
        self.setText("Drop at workspace root")
        if not event.mimeData().hasFormat(_LIST_MIME):
            event.ignore()
            return
        event.acceptProposedAction()
        self.promoted.emit(_source_id(event))


class ListView(QWidget):
    """Display work items as a tree and expose accessible editing and move actions."""

    item_open_requested = Signal(str)
    move_dialog_requested = Signal(str)
    item_child_requested = Signal(str)
    item_update_requested = Signal(str, object)
    move_requested = Signal(str, object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._picker = None
        self.tree = _WorkTree()
        self.tree.setAccessibleName("Work item hierarchy")
        self.tree.setHeaderLabels(["Name", "Status", "Assignee", "Priority", "Due date", "Key"])
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in enumerate((121, 131, 88, 108, 72), start=1):
            self.tree.setColumnWidth(column, width)
        self.tree.itemActivated.connect(self._open)
        self.tree.itemClicked.connect(self._edit_cell)
        self.tree.child_requested.connect(self.item_child_requested.emit)
        self.tree.move_requested.connect(self.move_requested.emit)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)

        self.move_button = QPushButton("Move selected…")
        self.move_button.setEnabled(False)
        self.move_button.clicked.connect(self._move_selected)
        self.tree.itemSelectionChanged.connect(self._selection_changed)

        self.root_target = _RootDropTarget()
        self.root_target.promoted.connect(lambda item_id: self.move_requested.emit(item_id, None, None))
        hint = QLabel(TREE_DROP_HINT)
        hint.setProperty("role", "muted")
        hint.setWordWrap(True)
        actions = QHBoxLayout()
        actions.addWidget(self.move_button)
        actions.addWidget(hint, 1)
        actions.addWidget(self.root_target)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 10, 0, 0)
        self.edit_controls = QWidget()
        self.edit_controls.setLayout(actions)
        actions.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.edit_controls)
        layout.addWidget(self.tree, 1)

    def set_editable(self, editable):
        """! Toggle quick edits, relocation controls, and drag-and-drop."""
        if self.tree.editable != editable:
            self.tree.editable = editable
            self._close_picker()
            self.edit_controls.setVisible(editable)
            self.tree.setDragEnabled(editable)
            self.tree.setAcceptDrops(editable)
            self.tree.viewport().update()

    def refresh(self, items, by_id, status_by_id, member_by_id):
        """Refresh the hierarchy after applying the workspace's view scope and filters."""
        self._close_picker()
        previous = item_identity(self.tree.currentItem())
        collapsed = set()
        pending = [self.tree.topLevelItem(index) for index in range(self.tree.topLevelItemCount())]
        while pending:
            row = pending.pop()
            if row.childCount() and not row.isExpanded():
                collapsed.add(item_identity(row))
            pending.extend(row.child(index) for index in range(row.childCount()))

        scroll_position = self.tree.verticalScrollBar().value()
        self.tree.setUpdatesEnabled(False)
        try:
            self.tree.clear()
            self.tree.by_id = by_id
            self._statuses = status_by_id
            self._members = member_by_id
            # A filter can hide every child of a parent that still has work under it.
            self.tree.leaf_ids = by_id.keys() - {item.get("parentId") for item in by_id.values()}
            rows = {}
            for item, visible_parent in arranged_rows(items, by_id):
                status = status_by_id.get(item.get("statusId"), {})
                member = member_by_id.get(item.get("assigneeId"), {})
                due_date = day_label(item.get("dueDate")) or ("Set date" if self.tree.editable else "")
                row = QTreeWidgetItem([
                    item["title"], status.get("name", ""), member.get("name", "Unassigned"),
                    PRIORITY_LABELS.get(item.get("priority"), ""), due_date, item.get("key", ""),
                ])
                decorate_row(row, item, by_id)
                if status:
                    row.setIcon(1, status_icon(status.get("color")))
                if visible_parent in rows:
                    rows[visible_parent].addChild(row)
                else:
                    self.tree.addTopLevelItem(row)
                rows[item["id"]] = row

            for item_id, row in rows.items():
                if row.childCount():
                    row.setExpanded(item_id not in collapsed)
            if previous in rows:
                self.tree.setCurrentItem(rows[previous])
            self.tree.verticalScrollBar().setValue(scroll_position)
        finally:
            self.tree.setUpdatesEnabled(True)
        self._selection_changed()

    def reveal_project(self, project_id):
        """! Bring the selected project's root row and work into view."""
        root = self.tree.topLevelItem(0)
        if root is not None and item_identity(root) == project_id:
            root.setExpanded(True)
            self.tree.scrollToTop()

    def _open(self, row, column):
        if item_id := item_identity(row):
            self.item_open_requested.emit(item_id)

    def hideEvent(self, event):  # noqa: N802 -- Qt override.
        self._close_picker()
        super().hideEvent(event)

    def _close_picker(self):
        if self._picker is not None:
            self._picker.close()

    def _choices(self, field):
        if field == "statusId":
            return [(key, status["name"]) for key, status in self._statuses.items()]
        if field == "assigneeId":
            people = [(key, person["name"]) for key, person in self._members.items()]
            return [(None, "Unassigned"), *people]
        return PRIORITY_LABELS.items()

    def _edit_cell(self, row, column):
        """Open a picker under the clicked cell and save just that field."""
        field = _EDIT_FIELDS.get(column)
        item_id = item_identity(row)
        if not self.tree.editable or field is None or item_id not in self.tree.by_id:
            return
        item = self.tree.by_id[item_id]
        cell = self.tree.visualRect(self.tree.indexFromItem(row, column))
        self._close_picker()
        menu = self._picker = QMenu(self.tree)
        menu.setAccessibleName(f"{self.tree.headerItem().text(column)} for {item['title']}")
        menu.setMinimumWidth(cell.width())

        def dismiss():
            self._picker = None
            menu.deleteLater()

        menu.aboutToHide.connect(dismiss)

        def commit(value):
            if self.tree.editable and self.tree.by_id.get(item_id) is item and item.get(field) != value:
                self.item_update_requested.emit(item_id, {field: value})

        if field == "dueDate":
            calendar = _date_picker(menu, item, commit)
        else:
            for value, label in self._choices(field):
                action = menu.addAction(label.replace("&", "&&"))
                action.setCheckable(True)
                action.setChecked(item.get(field) == value)
                action.setData(value)
            menu.triggered.connect(lambda action: commit(action.data()))
        menu.popup(self.tree.viewport().mapToGlobal(cell.bottomLeft()))
        if field == "dueDate":
            calendar.setFocus(Qt.FocusReason.PopupFocusReason)

    def _selection_changed(self):
        self.move_button.setEnabled(bool(item_identity(self.tree.currentItem())))

    def _move_selected(self):
        if item_id := item_identity(self.tree.currentItem()):
            self.move_dialog_requested.emit(item_id)

    def _context_menu(self, point):
        row = self.tree.itemAt(point)
        item_id = item_identity(row)
        if item_id:
            self.tree.setCurrentItem(row)
            editable = self.tree.editable
            item_menu(
                self.tree, self.tree.viewport().mapToGlobal(point), item_id,
                self.item_open_requested.emit, self.move_dialog_requested.emit if editable else None,
                child_callback=self.item_child_requested.emit if editable else None,
                reorder_callback=self.move_requested.emit if editable else None, by_id=self.tree.by_id,
                visible_ids=displayed_sibling_ids(self.tree, row),
            )
