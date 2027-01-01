"""Reusable navigation, summary, and filter widgets for the desktop workspace."""

from html import escape

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QProgressBar,
    QPushButton, QToolButton, QVBoxLayout, QWidget,
)

from .selectors import due_soon
from .workspace_list import WorkspaceList


def text_label(text="", role=None):
    """Create a styled label that displays names and descriptions as plain text."""
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    if role:
        label.setProperty("role", role)
    return label


def button(text, *, primary=False, name=None):
    """Create a push button that fits the shared workspace theme."""
    control = QPushButton(text)
    if primary:
        control.setProperty("primary", True)
    if name:
        control.setObjectName(name)
    return control


class WorkspaceActivity(QFrame):
    """Show project sync and software check progress independently, then the result of a requested sync."""

    def __init__(self):
        super().__init__()
        self.setObjectName("workspaceActivity")
        self.setStyleSheet("QFrame#workspaceActivity { background: palette(highlight); }")
        self._update = self._sync = self._result = ""
        self._problem = False
        self._expiry = QTimer(self)
        self._expiry.setSingleShot(True)
        self._expiry.timeout.connect(self.clear_result)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(25, 8, 25, 8)
        layout.setSpacing(14)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedSize(110, 8)
        layout.addWidget(self.progress)
        self.label = text_label()
        self.label.setWordWrap(True)
        layout.addWidget(self.label, 1)
        self.dismiss = QPushButton("Dismiss")
        self.dismiss.clicked.connect(self.clear_result)
        layout.addWidget(self.dismiss)
        self.hide()

    def set_update(self, text):
        self._update = text
        self._refresh()

    def set_sync(self, text):
        self._sync = text
        if text:
            self.clear_result()  # A new transfer replaces the previous result.
        self._refresh()

    def show_result(self, text, succeeded):
        """Show a finished sync briefly. A problem stays until it is dismissed or resolved."""
        self._sync = ""
        self._result = f"{'✓' if succeeded else '⚠'}  {text}"
        self._problem = not succeeded
        self._expiry.stop()
        if succeeded:
            self._expiry.start(8000)
        self._refresh()

    def clear_result(self):
        self._expiry.stop()
        self._result = ""
        self._problem = False
        self._refresh()

    def clear_problem(self):
        """Remove an outdated failure after an automatic retry succeeds."""
        if self._problem:
            self.clear_result()

    def _refresh(self):
        message = "    ·    ".join(filter(None, (self._result, self._sync, self._update)))
        self.label.setText(message)
        self.progress.setAccessibleName(message)
        self.progress.setVisible(bool(self._sync or self._update))
        self.dismiss.setVisible(bool(self._result))
        self.setVisible(bool(message))


class ToolbarCaption(QLabel):
    """! Keep long navigation and account text clear of adjacent toolbar buttons."""

    def __init__(self):
        super().__init__()
        self._compact = ""
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setProperty("role", "caption")
        self.setMinimumWidth(88)

    def set_caption(self, text, compact=""):
        """! Prefer a compact label on narrow screens and retain the full tooltip."""
        self._compact = compact
        self.setText(text)
        self.setToolTip(f"<span>{escape(text)}</span>" if text else "")

    def paintEvent(self, event):
        area = self.contentsRect()
        if self.fontMetrics().horizontalAdvance(self.text()) <= area.width():
            return super().paintEvent(event)
        QFrame.paintEvent(self, event)
        with QPainter(self) as painter:
            painter.setPen(self.palette().windowText().color())
            short = self.fontMetrics().elidedText(self._compact or self.text(), Qt.TextElideMode.ElideRight, area.width())
            painter.drawText(area, self.alignment(), short)


class WorkspaceSidebar(QFrame):
    """! Display navigation for the workspace's main pages."""

    home_requested = Signal()
    activity_requested = Signal()
    projects_requested = Signal()
    settings_requested = Signal()

    def __init__(self, icon=None, parent=None):
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setFixedWidth(220)
        column = QVBoxLayout(self)
        column.setContentsMargins(14, 17, 14, 5)
        column.setSpacing(8)

        brand = QHBoxLayout()
        brand.setContentsMargins(5, 0, 0, 0)
        if icon and not icon.isNull():
            logo = QLabel()
            logo.setPixmap(icon.pixmap(34, 34))
            brand.addWidget(logo)
        brand.addWidget(text_label("FlowPilot", "brand"))
        brand.addStretch()
        column.addLayout(brand)
        column.addSpacing(10)

        self._identity = QFrame()
        self._identity.setObjectName("workspaceIdentity")
        identity_layout = QVBoxLayout(self._identity)
        identity_layout.setContentsMargins(11, 8, 9, 8)
        identity_layout.setSpacing(2)
        identity_layout.addWidget(text_label("Workspace", "caption"))
        self.workspace_name = text_label(role="strong")
        self.workspace_name.setWordWrap(True)
        identity_layout.addWidget(self.workspace_name)
        column.addWidget(self._identity)

        self._workspaces = QWidget()
        section = QVBoxLayout(self._workspaces)
        section.setContentsMargins(0, 0, 0, 0)
        section.setSpacing(4)
        header = QHBoxLayout()
        header.setContentsMargins(9, 0, 2, 0)
        header.addWidget(text_label("Workspaces", "caption"))
        header.addStretch()
        self._create_workspace = None
        self.create_workspace_button = QToolButton()
        self.create_workspace_button.setEnabled(False)
        self.create_workspace_button.setObjectName("sidebarCreateWorkspace")
        self.create_workspace_button.setText("+")
        self.create_workspace_button.setFixedSize(26, 26)
        self.create_workspace_button.setAccessibleName("Create workspace")
        self.create_workspace_button.setToolTip("Create workspace")
        self.create_workspace_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.create_workspace_button.clicked.connect(lambda: self._create_workspace())
        header.addWidget(self.create_workspace_button)
        section.addLayout(header)
        self.workspace_list = WorkspaceList()
        section.addWidget(self.workspace_list)
        self._workspaces.hide()
        column.addWidget(self._workspaces)
        column.addSpacing(9)

        self.home = self._nav_button("All work", self.home_requested, checkable=True)
        self.activity = self._nav_button("Activity", self.activity_requested, checkable=True)
        self.projects = self._nav_button("Projects", self.projects_requested, checkable=True)
        column.addWidget(self.home)
        column.addWidget(self.activity)
        column.addWidget(self.projects)
        column.addStretch(1)
        self.settings_button = self._nav_button("Workspace settings", self.settings_requested)
        column.addWidget(self.settings_button)

    @staticmethod
    def _nav_button(text, signal, *, checkable=False):
        control = button(text)
        control.setProperty("nav", True)
        control.setCheckable(checkable)
        control.clicked.connect(signal)
        return control

    def set_workspaces(self, choices, make_active, create_workspace):
        """! Bind a host-provided library or fall back to the single workspace label.

        @param choices Authorized (path, display name, is current) entries in display order.
        @param make_active Switch request callback accepting a path, or None for a single workspace.
        @param create_workspace Optional command for the plus button.
        """
        enabled = bool(choices) and make_active is not None
        self.workspace_list.set_choices(choices if enabled else [], make_active)
        self._create_workspace = create_workspace
        can_create = enabled and create_workspace is not None
        self.create_workspace_button.setEnabled(can_create)
        self.create_workspace_button.setVisible(can_create)
        self._identity.setVisible(not enabled)
        self._workspaces.setVisible(enabled)

    def refresh(self, workspace_name, active_page):
        """! Update the workspace label and select the active navigation entry."""
        self.workspace_name.setText(workspace_name)
        self.workspace_list.rename_active(workspace_name)
        self.home.setChecked(active_page == "home")
        self.activity.setChecked(active_page == "activity")
        self.projects.setChecked(active_page == "projects")


class FilterBar(QWidget):
    """Filter items by workflow status, assignee, priority, or upcoming due date."""

    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(7)
        self.status = QComboBox()
        self.assignee = QComboBox()
        self.priority = QComboBox()
        self.priority.addItem("Any priority", None)
        for priority in ("low", "medium", "high", "urgent"):
            self.priority.addItem(priority.capitalize(), priority)
        for combo, name in ((self.status, "Status filter"), (self.assignee, "Assignee filter"), (self.priority, "Priority filter")):
            combo.setAccessibleName(name)
            combo.currentIndexChanged.connect(self.changed)
            row.addWidget(combo)
        self.upcoming = QCheckBox("Due in 7 days")
        self.upcoming.toggled.connect(self.changed)
        row.addWidget(self.upcoming)
        self.clear_filters = button("Clear")
        self.clear_filters.setAccessibleName("Clear filters")
        self.clear_filters.clicked.connect(self.reset)
        row.addWidget(self.clear_filters)
        row.addStretch()
        self.count = text_label(role="caption")
        row.addWidget(self.count)

    @staticmethod
    def _populate(combo, choices):
        had_selection = combo.currentIndex() >= 0
        value = combo.currentData()
        with QSignalBlocker(combo):
            combo.clear()
            for title, key in choices:
                combo.addItem(title, key)
            index = combo.findData(value) if had_selection else 0
            combo.setCurrentIndex(max(0, index))

    def refresh_choices(self, snapshot):
        """Keep active filters when their underlying entries are still available."""
        self._populate(self.status, [("Any status", None)] + [(entry["name"], entry["id"]) for entry in snapshot["statuses"]])
        self._populate(self.assignee, [("Anyone", "any"), ("Unassigned", None)] + [(entry["name"], entry["id"]) for entry in snapshot["members"]])

    def values(self):
        """Return current filter criteria in workspace query order."""
        return self.status.currentData(), self.assignee.currentData(), self.priority.currentData(), self.upcoming.isChecked()

    def set_values(self, status, assignee, priority, upcoming):
        """! Restore filter values, falling back to defaults for missing choices.

        Call refresh_choices first with the workspace that owns the saved filters.
        """
        for combo, value in ((self.status, status), (self.assignee, assignee), (self.priority, priority)):
            with QSignalBlocker(combo):
                combo.setCurrentIndex(max(0, combo.findData(value)))
        with QSignalBlocker(self.upcoming):
            self.upcoming.setChecked(upcoming)

    def reset(self, *, notify=True):
        """Reset all filters and optionally notify the owning view once."""
        self.set_values(None, "any", None, False)
        if notify:
            self.changed.emit()

    def show_counts(self, visible, total):
        """Display the number of matches and whether filters can be cleared."""
        active = self.values() != (None, "any", None, False)
        self.clear_filters.setEnabled(active)
        prefix = f"{visible} of {total}" if active else str(total)
        self.count.setText(f"{prefix} {'item' if total == 1 else 'items'}")


class WorkspaceSummary(QWidget):
    """Show the live sizes of the current project and common workflow groups."""

    def __init__(self, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self.cards = []
        for marker, title in (("#", "Total items"), ("●", "In progress"), ("✓", "Done"), ("◷", "Due in 7 days")):
            card = QFrame()
            card.setObjectName("summaryCard")
            box = QHBoxLayout(card)
            box.setContentsMargins(13, 10, 12, 9)
            badge = text_label(marker, "statMarker")
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            badge.setFixedSize(33, 33)
            badge.setAccessibleName("")
            box.addWidget(badge)
            info = QVBoxLayout()
            info.setSpacing(0)
            label = text_label(title, "caption")
            count = text_label("0", "statNumber")
            info.addWidget(label)
            info.addWidget(count)
            box.addLayout(info, 1)
            row.addWidget(card, 1)
            self.cards.append((card, label, count))

    def refresh(self, items, statuses):
        """Refresh counts from the unfiltered items in the selected scope."""
        names = {entry["id"]: entry["name"] for entry in statuses}
        values = (
            ("Total items", len(items)),
            (names.get("in-progress"), sum(item["statusId"] == "in-progress" for item in items)),
            (names.get("done"), sum(item["statusId"] == "done" for item in items)),
            ("Due in 7 days", sum(due_soon(item) for item in items)),
        )
        for (card, label, count), (title, value) in zip(self.cards, values):
            card.setVisible(title is not None)
            if title is not None:
                label.setText(title)
                count.setText(str(value))
