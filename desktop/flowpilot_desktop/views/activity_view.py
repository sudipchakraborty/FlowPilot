"""Workspace events with recorded details and links to existing work items."""

from datetime import datetime

from PySide6.QtCore import QSize, Signal
from PySide6.QtWidgets import QHeaderView, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

from .shared import ITEM_ID, configure_tree, item_identity

_ACTIONS = {
    "created": "Created",
    "updated": "Updated",
    "moved": "Moved",
    "deleted": "Deleted",
    "commented": "Commented",
    "workspaceUpdated": "Workspace updated",
    "statusCreated": "Status added",
    "statusUpdated": "Status updated",
    "memberCreated": "Assignee added",
    "memberUpdated": "Assignee updated",
}


def _local_time(value):
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone().strftime("%d %b %Y, %H:%M")
    except (AttributeError, ValueError, OverflowError, OSError):
        return value or ""


class ActivityView(QWidget):
    """Display audit events and open referenced items that still exist."""

    item_open_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tree = QTreeWidget()
        self.tree.setAccessibleName("Workspace activity")
        configure_tree(self.tree)
        self.tree.setRootIsDecorated(False)
        self.tree.setHeaderLabels(["Activity", "Work item", "Details", "By", "When"])
        self.tree.setColumnWidth(0, 145)
        self.tree.setColumnWidth(1, 166)
        self.tree.setColumnWidth(3, 102)
        self.tree.setColumnWidth(4, 152)
        self.tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.tree.itemActivated.connect(self._open)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.addWidget(self.tree)

    def refresh(self, activity, by_id):
        """Set the visible audit records in the order provided by the workspace."""
        self.tree.setUpdatesEnabled(False)
        try:
            self.tree.clear()
            rows = []
            for event in activity:
                action = event.get("action", "")
                detail = event.get("detail", "")
                event_title = event.get("itemTitle") or "Workspace"
                row = QTreeWidgetItem([
                    _ACTIONS.get(action, action), event_title, detail, event.get("actor", ""), _local_time(event.get("createdAt")),
                ])
                row.setSizeHint(0, QSize(0, 36))
                row.setToolTip(2, detail)
                if event.get("itemId") in by_id:
                    row.setData(0, ITEM_ID, event["itemId"])
                    row.setToolTip(1, f"Open {event_title}")
                rows.append(row)
            self.tree.addTopLevelItems(rows)
        finally:
            self.tree.setUpdatesEnabled(True)

    def _open(self, row, column):
        if item_id := item_identity(row):
            self.item_open_requested.emit(item_id)
