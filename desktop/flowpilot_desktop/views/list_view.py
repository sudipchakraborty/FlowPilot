"""Hierarchical native list with sibling insertion, nesting, and root move targets."""

from PySide6.QtCore import QMimeData, Qt, Signal
from PySide6.QtGui import QDrag, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

from .shared import (
    TREE_DROP_HINT, configure_tree, decorate_row, displayed_sibling_ids, item_identity,
    item_menu, paint_tree_drop, status_icon, tree_drop_at,
)
from .view_model import PRIORITY_LABELS, arranged_rows, day_label

_LIST_MIME = "application/x-flowpilot-desktop-tree-item"


def _source_id(event):
    return bytes(event.mimeData().data(_LIST_MIME)).decode("utf-8", errors="replace")


class _WorkTree(QTreeWidget):
    """Render drag previews while delegating actual changes to the workspace controller."""

    move_requested = Signal(str, object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.by_id = {}
        self._target_rect = None
        self._target_mode = None
        configure_tree(self)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setDropIndicatorShown(False)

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
    move_requested = Signal(str, object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.editable = True
        self.tree = _WorkTree()
        self.tree.setAccessibleName("Work item hierarchy")
        self.tree.setHeaderLabels(["Name", "Status", "Assignee", "Priority", "Due date", "Key"])
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in enumerate((121, 131, 88, 108, 72), start=1):
            self.tree.setColumnWidth(column, width)
        self.tree.itemActivated.connect(self._open)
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
        """! Toggle list relocation controls and drag-and-drop."""
        if self.editable != editable:
            self.editable = editable
            self.edit_controls.setVisible(editable)
            self.tree.setDragEnabled(editable)
            self.tree.setAcceptDrops(editable)

    def refresh(self, items, by_id, status_by_id, member_by_id):
        """Refresh the hierarchy after applying the workspace's view scope and filters."""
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
            rows = {}
            for item, visible_parent in arranged_rows(items, by_id):
                status = status_by_id.get(item.get("statusId"), {})
                member = member_by_id.get(item.get("assigneeId"), {})
                row = QTreeWidgetItem([
                    item["title"], status.get("name", ""), member.get("name", "Unassigned"),
                    PRIORITY_LABELS.get(item.get("priority"), ""), day_label(item.get("dueDate")), item.get("key", ""),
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
            item_menu(
                self.tree, self.tree.viewport().mapToGlobal(point), item_id,
                self.item_open_requested.emit, self.move_dialog_requested.emit if self.editable else None,
                child_callback=self.item_child_requested.emit if self.editable else None,
                reorder_callback=self.move_requested.emit if self.editable else None, by_id=self.tree.by_id,
                visible_ids=displayed_sibling_ids(self.tree, row),
            )
