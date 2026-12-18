"""Native tree of projects and their work."""

from PySide6.QtCore import QMimeData, QRect, QSize, Qt, Signal
from PySide6.QtGui import QContextMenuEvent, QDrag, QPainter, QPen
from PySide6.QtWidgets import QAbstractItemView, QMenu, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

from ..controls import text_label
from .shared import (
    ITEM_ID, TREE_DROP_HINT, displayed_sibling_ids, item_identity, item_menu,
    kind_icon, paint_tree_drop, tree_drop_at, work_path,
)
from .view_model import project_rows


_PROJECT_TREE_MIME = "application/x-flowpilot-project"


def _source_id(event):
    return bytes(event.mimeData().data(_PROJECT_TREE_MIME)).decode("utf-8", errors="replace")


def _project_creation_menu(owner, event, create_project):
    """! Offer root-project creation from the blank Projects area."""
    point = event.globalPos()
    if event.reason() == QContextMenuEvent.Reason.Keyboard:
        point = owner.mapToGlobal(owner.rect().center())
    menu = QMenu(owner)
    create = menu.addAction("Create project")
    event.accept()
    chosen = menu.exec(point)
    menu.deleteLater()
    if chosen is create:
        create_project()


class _ProjectTree(QTreeWidget):
    """! Expand project branches and delegate work-item commands to the workspace."""

    open_requested = Signal(str)
    move_requested = Signal(str, object, object)
    child_requested = Signal(str)
    create_project_requested = Signal()

    def __init__(self):
        super().__init__()
        self.by_id = {}
        self._drop_rect = None
        self._drop_mode = None
        self.setHeaderHidden(True)
        self.setRootIsDecorated(True)
        self.setExpandsOnDoubleClick(False)
        self.setUniformRowHeights(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.editable = True
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setDropIndicatorShown(False)

    def mouseDoubleClickEvent(self, event):  # noqa: N802 -- Qt override.
        point = event.position().toPoint()
        row = self.itemAt(point)
        if event.button() == Qt.MouseButton.LeftButton and row is not None and self.visualItemRect(row).contains(point):
            event.accept()
            self.open_requested.emit(item_identity(row))
        else:
            super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):  # noqa: N802 -- Qt override.
        row = self.currentItem()
        if row is not None and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()
            self.open_requested.emit(item_identity(row))
        else:
            super().keyPressEvent(event)

    def drawBranches(self, painter, rect, index):  # noqa: N802 -- Qt override.
        """! Paint a plus or minus in the tree's native expansion hit area."""
        if not self.model().hasChildren(index):
            return
        half_indent = self.indentation() // 2
        x = rect.right() + 1 - half_indent
        if self.layoutDirection() == Qt.LayoutDirection.RightToLeft:
            x = rect.left() + half_indent
        y = rect.center().y()
        painter.save()
        color = self.palette().link().color()
        painter.setPen(color)
        painter.drawRoundedRect(QRect(x - 7, y - 7, 14, 14), 3, 3)
        painter.setPen(QPen(color, 2))
        painter.drawLine(x - 4, y, x + 4, y)
        if not self.isExpanded(index):
            painter.drawLine(x, y - 4, x, y + 4)
        painter.restore()

    def startDrag(self, supported_actions):  # noqa: N802 -- Qt override.
        """! Start a work-item drag without changing or removing a tree row."""
        row = self.currentItem()
        source_id = item_identity(row)
        if source_id not in self.by_id:
            return
        # Include Qt's item MIME so the native view can auto-scroll while dragging.
        mime = self.mimeData([row])
        if mime is None:
            mime = QMimeData()
        mime.setData(_PROJECT_TREE_MIME, source_id.encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.exec(Qt.DropAction.MoveAction)
        self._highlight_drop()
        drag.deleteLater()

    def _is_internal_drag(self, event):
        return event.source() is self and event.mimeData().hasFormat(_PROJECT_TREE_MIME)

    def dragEnterEvent(self, event):  # noqa: N802 -- Qt override.
        if self._is_internal_drag(event):
            super().dragEnterEvent(event)
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):  # noqa: N802 -- Qt override.
        if not self._is_internal_drag(event):
            self._highlight_drop()
            event.ignore()
            return
        super().dragMoveEvent(event)
        destination, rect, mode = tree_drop_at(self, event, _source_id(event), self.by_id)
        if destination is None:
            self._highlight_drop()
            event.ignore()
            return
        self._highlight_drop(rect, mode)
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()

    def dragLeaveEvent(self, event):  # noqa: N802 -- Qt override.
        super().dragLeaveEvent(event)
        self._highlight_drop()

    def dropEvent(self, event):  # noqa: N802 -- Qt override.
        """! Delegate reordering and nesting without applying Qt's default tree move."""
        self._highlight_drop()
        if not self._is_internal_drag(event):
            event.ignore()
            return
        source_id = _source_id(event)
        destination, _, _ = tree_drop_at(self, event, source_id, self.by_id)
        if destination is None:
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()
        self.move_requested.emit(source_id, *destination)

    def _highlight_drop(self, rect=None, mode=None):
        if rect != self._drop_rect or mode != self._drop_mode:
            self._drop_rect = rect
            self._drop_mode = mode
            self.viewport().update()

    def paintEvent(self, event):  # noqa: N802 -- Qt override.
        super().paintEvent(event)
        if self._drop_rect is not None:
            with QPainter(self.viewport()) as painter:
                paint_tree_drop(painter, self._drop_rect, self._drop_mode, self.palette().link().color())

    def contextMenuEvent(self, event):  # noqa: N802 -- Qt override.
        """! Show item commands on a row or project creation on blank space."""
        row = self.currentItem() if event.reason() == QContextMenuEvent.Reason.Keyboard else self.itemAt(event.pos())
        if row is None:
            if self.editable:
                _project_creation_menu(self, event, self.create_project_requested.emit)
            return
        item_id = item_identity(row)
        if item_id not in self.by_id:
            event.ignore()
            return
        self.setCurrentItem(row)
        point = event.globalPos()
        if event.reason() == QContextMenuEvent.Reason.Keyboard:
            point = self.viewport().mapToGlobal(self.visualItemRect(row).center())
        event.accept()
        item_menu(
            self, point, item_id, self.open_requested.emit,
            child_callback=self.child_requested.emit if self.editable else None,
            reorder_callback=self.move_requested.emit if self.editable else None, by_id=self.by_id,
            visible_ids=displayed_sibling_ids(self, row),
        )


class ProjectsView(QWidget):
    """! Show projects and their children and signal commands by work-item ID."""

    project_open_requested = Signal(str)
    item_open_requested = Signal(str)
    item_move_requested = Signal(str, object, object)
    item_child_requested = Signal(str)
    create_project_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self._rows = {}
        self.drag_hint = text_label(TREE_DROP_HINT, "muted")
        self.drag_hint.setWordWrap(True)
        layout.addWidget(self.drag_hint)
        self.project_list = _ProjectTree()
        self.project_list.setAccessibleName("Projects")
        self.project_list.setAlternatingRowColors(True)
        self.project_list.setIconSize(QSize(20, 20))
        self.project_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.project_list.open_requested.connect(self._open_item)
        self.project_list.move_requested.connect(self._move_item)
        self.project_list.child_requested.connect(self._create_child)
        self.project_list.create_project_requested.connect(self.create_project_requested.emit)
        layout.addWidget(self.project_list, 1)

        self.empty_message = text_label("No projects yet.", "muted")
        self.empty_message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.empty_message, 1)
        self.project_list.hide()

    def contextMenuEvent(self, event):  # noqa: N802 -- Qt override.
        """! Allow project creation from the background, including an empty workspace."""
        if self.project_list.editable:
            _project_creation_menu(self, event, self.create_project_requested.emit)

    def set_editable(self, editable):
        """! Enable row movement and creation commands for editing sessions."""
        tree = self.project_list
        if tree.editable != editable:
            tree.editable = editable
            tree.setDragEnabled(editable)
            tree.setAcceptDrops(editable)

    def refresh(self, projects, by_id):
        """! Rebuild the project hierarchy while retaining expansion and selection.

        @param projects Project records in the order they should appear.
        @param by_id Complete workspace record lookup used to display project paths.
        """
        tree = self.project_list
        selected_id = item_identity(tree.currentItem())
        expanded_ids = {item_id for item_id, row in self._rows.items() if row.isExpanded()}
        scroll_bar = tree.verticalScrollBar()
        scroll_value = scroll_bar.value()
        tree.by_id = by_id
        self._rows.clear()
        tree.clear()
        for item, parent_id in project_rows(projects, by_id):
            parent = self._rows.get(parent_id, tree)
            row = QTreeWidgetItem(parent, [item["title"]])
            row.setData(0, ITEM_ID, item["id"])
            row.setSizeHint(0, QSize(0, 36))
            description = f"{work_path(item, by_id)} · {item['key']}"
            row.setToolTip(0, description)
            row.setData(0, Qt.ItemDataRole.AccessibleDescriptionRole, description)
            if item["kind"] != "project":
                row.setIcon(0, kind_icon(item["kind"]))
            self._rows[item["id"]] = row

        for item_id in expanded_ids & self._rows.keys():
            self._rows[item_id].setExpanded(True)
        if selected_id in self._rows:
            tree.setCurrentItem(self._rows[selected_id])
        scroll_bar.setValue(scroll_value)
        has_projects = tree.topLevelItemCount() > 0
        self.drag_hint.setVisible(has_projects and tree.editable)
        tree.setVisible(has_projects)
        self.empty_message.setVisible(not has_projects)

    def _open_item(self, item_id):
        if self.project_list.by_id[item_id]["kind"] == "project":
            self.project_open_requested.emit(item_id)
        else:
            self.item_open_requested.emit(item_id)

    def _move_item(self, source_id, target_id, before_id):
        self.item_move_requested.emit(source_id, target_id, before_id)
        # The workspace refresh supplies the new rows after the move commits.
        source = self._rows.get(source_id)
        target = self._rows.get(target_id)
        if source is not None and target is not None and source.parent() is target:
            target.setExpanded(True)
            self.project_list.scrollToItem(source)

    def _create_child(self, item_id):
        previous_count = self._rows[item_id].childCount()
        self.item_child_requested.emit(item_id)
        parent = self._rows.get(item_id)
        if parent is not None and parent.childCount() > previous_count:
            parent.setExpanded(True)
