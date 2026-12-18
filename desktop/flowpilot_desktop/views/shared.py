"""Shared presentation pieces for native work-item views."""

from functools import lru_cache

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QMenu

from .view_model import KIND_LABELS, ancestors, sibling_moves, tree_drop

ITEM_ID = int(Qt.ItemDataRole.UserRole)
TREE_DROP_HINT = "Drop on a sibling to reorder. Hold Shift to nest."

_KIND_COLORS = {
    "project": ("#EFECFF", "#5E4EC5", "P"),
    "epic": ("#F4EBFF", "#864CA9", "E"),
    "task": ("#E7F1FF", "#325DB5", "T"),
    "subtask": ("#E6F5EE", "#25714E", "S"),
}


def item_identity(row):
    """Read the item identifier of an openable work-tree row."""
    return row.data(0, ITEM_ID) if row is not None else None


def displayed_sibling_ids(tree, row):
    """! Return the row IDs at the same displayed level in a populated work tree."""
    parent = row.parent() or tree.invisibleRootItem()
    siblings = (parent.child(index) for index in range(parent.childCount()))
    return {item_identity(sibling) for sibling in siblings if not sibling.isHidden()}


def tree_drop_at(tree, event, source_id, by_id, *, allow_upper_edge=False):
    """! Resolve a row drop and the matching insertion or nesting indicator."""
    point = event.position().toPoint()
    target = tree.itemAt(point)
    if target is None:
        return None, None, None
    rect = tree.visualItemRect(target)
    destination, mode = tree_drop(
        source_id, item_identity(target), by_id,
        force_nest=bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier),
        insert_before=allow_upper_edge and point.y() - rect.top() <= rect.height() * 0.27,
    )
    if destination is None:
        return None, None, None

    last = target
    if mode == "after":
        while last.isExpanded() and last.childCount():
            last = last.child(last.childCount() - 1)
    bottom = tree.visualItemRect(last).bottom()
    left = max(2, rect.left())
    preview = QRect(left, rect.top(), max(0, tree.viewport().width() - left - 2), bottom - rect.top() + 1)
    return destination, preview, mode


def paint_tree_drop(painter, rect, mode, color):
    """! Draw an insertion line for reordering or an outline for nesting."""
    painter.setPen(QPen(color, 2))
    bounds = rect.adjusted(1, 1, -2, -1)
    if mode in ("before", "after"):
        y = bounds.top() if mode == "before" else bounds.bottom()
        painter.drawLine(bounds.left(), y, bounds.right(), y)
    else:
        painter.drawRoundedRect(bounds, 5, 5)


def work_path(item, by_id):
    """Build the path from workspace root to the supplied item for row tooltips."""
    parents = list(ancestors(item.get("parentId"), by_id))
    return " / ".join(record["title"] for record in [*reversed(parents), item])


def ui_color(value, fallback="#6157D9"):
    """Turn a workspace color into a valid Qt color with a neutral default."""
    color = QColor(value or fallback)
    return color if color.isValid() else QColor(fallback)


@lru_cache(maxsize=64)
def status_icon(value):
    """Use the status color as a swatch while keeping status text theme-readable."""
    pixmap = QPixmap(28, 28)
    pixmap.fill(Qt.GlobalColor.transparent)
    with QPainter(pixmap) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#7c88a0"), 2))
        painter.setBrush(ui_color(value))
        painter.drawEllipse(4, 4, 20, 20)
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)


@lru_cache(maxsize=4)
def kind_icon(kind):
    """Generate a compact native icon for project, epic, task, or subtask."""
    background, foreground, glyph = _KIND_COLORS.get(kind, _KIND_COLORS["task"])
    pixmap = QPixmap(40, 40)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(background))
    painter.drawRoundedRect(2, 2, 36, 36, 9, 9)
    font = QFont()
    font.setPixelSize(21)
    font.setBold(True)
    painter.setFont(font)
    painter.setPen(QColor(foreground))
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, glyph)
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)


def configure_tree(tree):
    """Configure consistent sizing and selection for the native work tables."""
    tree.setObjectName("workRows")
    tree.setAlternatingRowColors(True)
    tree.setUniformRowHeights(True)
    tree.setIconSize(QSize(20, 20))
    tree.setIndentation(22)
    tree.setAllColumnsShowFocus(True)
    tree.header().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    tree.header().setStretchLastSection(False)


def decorate_row(row, item, by_id, row_height=36):
    """Add a type icon, stable ID and complete path to a work tree row."""
    row.setData(0, ITEM_ID, item["id"])
    row.setIcon(0, kind_icon(item.get("kind")))
    row.setSizeHint(0, QSize(0, row_height))
    kind = KIND_LABELS.get(item.get("kind"), "Work item")
    row.setToolTip(0, f"{kind}: {work_path(item, by_id)}")


def item_menu(
    owner, global_point, item_id, open_callback=None, move_callback=None, *,
    child_callback=None, reorder_callback=None, by_id=None, visible_ids=None,
):
    """! Show work-item commands using the callbacks supplied by the view.

    @param by_id Complete records in saved order, used for sibling moves.
    @param visible_ids Row IDs displayed alongside the selected item.
    @param reorder_callback Receives the item ID, unchanged parent ID, and optional insertion anchor.
    """
    menu = QMenu(owner)
    if open_callback:
        open_action = menu.addAction("Open item")
        open_action.triggered.connect(lambda: open_callback(item_id))
    if move_callback:
        move_action = menu.addAction("Move item…")
        move_action.triggered.connect(lambda: move_callback(item_id))
    if child_callback:
        child_action = menu.addAction("Add child item")
        child_action.triggered.connect(lambda: child_callback(item_id))
    if reorder_callback is not None:
        menu.addSeparator()
        destinations = sibling_moves(item_id, by_id, visible_ids=visible_ids)
        for title, destination in zip(("Move Up", "Move Down"), destinations):
            action = menu.addAction(title)
            action.setEnabled(destination is not None)
            if destination is not None:
                action.triggered.connect(lambda checked=False, target=destination: reorder_callback(item_id, *target))
    menu.exec(global_point)
    menu.deleteLater()
