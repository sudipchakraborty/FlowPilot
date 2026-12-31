"""Native workspace views bound to app state through parameters and signals."""

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import QTabWidget

from ..attachments.folders import FolderSettings
from .activity_view import ActivityView
from .board_view import BoardView
from .documents import DocumentsView
from .list_view import ListView
from .pert_view import PertView
from .progress_info import ProgressInfoView
from .timeline_view import TimelineView

__all__ = ["WorkspaceViews"]


class WorkspaceViews(QTabWidget):
    """! Display workspace views with stable keys for saved preferences.

    The host owns selection scope, workspace state and mutations. View commands
    expose item identifiers so the same widgets can be used with other storage adapters.

    @param can_export Allow the report and note-copy commands for this session.
    @param can_open_files Build the document browser only for authorized sessions.
    """

    item_open_requested = Signal(str)
    move_dialog_requested = Signal(str)
    item_child_requested = Signal(str)
    item_update_requested = Signal(str, object)
    status_requested = Signal(str, str)
    move_requested = Signal(str, object, object)
    create_requested = Signal(object)

    def __init__(self, parent=None, *, items=lambda: (), write_progress=None,
                 attachment_service=None, write_documents=None, reload_documents=None, protected_paths=(),
                 document_settings=None, document_account="", document_access=lambda: True,
                 can_export=True, can_open_files=True):
        super().__init__(parent)
        self.setObjectName("workspaceViews")
        self.setDocumentMode(True)
        self.list_view = ListView(self)
        self.board_view = BoardView(self)
        self.timeline_view = TimelineView(self)
        self.activity_view = ActivityView(self)
        self.pert_view = PertView(self)
        self.progress_view = ProgressInfoView(items, write_progress, self, can_export=can_export)
        self.pending_view = ProgressInfoView(items, write_progress, self, can_export=can_export, field="pendingTasks")
        self.note_views = (self.progress_view, self.pending_view)
        self.documents_view = None
        tabs = (
            ("list", "List", self.list_view),
            ("board", "Board", self.board_view),
            ("timeline", "Gantt", self.timeline_view),
            ("activity", "Activity", self.activity_view),
            ("pert", "PERT", self.pert_view),
        )
        self.view_keys = tuple(key for key, _, _ in tabs) + ("progress", "pending")
        for _, caption, view in tabs:
            self.addTab(view, caption)
            view.item_open_requested.connect(self.item_open_requested.emit)
        for view in self.note_views:
            self.setTabVisible(self.addTab(view, view.title), False)
        # Omit the page and its key together. A saved Documents preference then
        # follows the host's normal fallback to List without loading any links.
        if can_open_files:
            self.documents_view = DocumentsView(
                attachment_service, can_edit=write_documents is not None, dispatch=write_documents,
                reload_workspace=reload_documents, folder_access=document_access,
                folder_settings=FolderSettings(document_settings, document_account),
                protected_paths=protected_paths, parent=self,
            )
            self.view_keys += ("documents",)
            self._documents_tab = self.addTab(self.documents_view, "Documents")
            self.setTabVisible(self._documents_tab, False)
        self.project_views = (*self.note_views, self.documents_view) if can_open_files else self.note_views
        self.list_view.move_dialog_requested.connect(self.move_dialog_requested.emit)
        self.list_view.item_child_requested.connect(self.item_child_requested.emit)
        self.list_view.item_update_requested.connect(self.item_update_requested.emit)
        self.list_view.move_requested.connect(self.move_requested.emit)
        self.board_view.move_dialog_requested.connect(self.move_dialog_requested.emit)
        self.board_view.item_child_requested.connect(self.item_child_requested.emit)
        self.board_view.status_requested.connect(self.status_requested.emit)
        self.board_view.create_requested.connect(self.create_requested.emit)

    def resizeEvent(self, event):
        """! Reduce tab padding on small displays to keep both note tabs and Documents in reach."""
        compact = event.size().width() < 700
        if compact != getattr(self, "_compact_tabs", False):
            self._compact_tabs = compact
            self.tabBar().setStyleSheet("QTabBar::tab { padding: 9px 7px; }" if compact else "")
        super().resizeEvent(event)

    def showEvent(self, event):
        """! Catch up on folder additions even if the project opens on another tab."""
        super().showEvent(event)
        if self.documents_view is not None:
            self.documents_view.set_tracking_active(True)

    def hideEvent(self, event):
        """! Drop pending directory results on sign-out, workspace change or close."""
        if self.documents_view is not None:
            self.documents_view.set_tracking_active(False)
        super().hideEvent(event)

    def set_project(self, project):
        """! Hide project-only controls on workspace pages and after a project is removed."""
        with QSignalBlocker(self):
            # Qt can select the first unhidden tab while restoring a saved project view.
            selected = self.currentWidget()
            if project is None and selected in self.project_views:
                selected = self.list_view
            for view in self.project_views:
                self.setTabVisible(self.indexOf(view), project is not None)
            self.setCurrentWidget(selected)
        if self.documents_view is not None:
            self.documents_view.load(project)
        # Avoid building a large history until the user opens the notes tab.
        for view in self.note_views:
            if self.currentWidget() is view or project is None:
                view.load(project)

    def refresh(self, snapshot, items=None, activity=None, *, project=None, pert_items=None):
        """! Refresh the visible view with the new snapshot and scoped results.

        Hidden views stay as they are. The host refreshes again whenever the tab changes.

        @param snapshot The workspace read model containing work, workflow, and assignees.
        @param items Work items visible after project and filter selection, or None for all work.
        @param activity Visible audit events, or None for all workspace activity.
        @param project Selected project to display as the List root above its filtered work.
        @param pert_items Project work before display filters, so prerequisite chains stay complete.
        """
        all_items = snapshot.get("items", [])
        statuses = snapshot.get("statuses", [])
        items = all_items if items is None else items
        activity = snapshot.get("activity", []) if activity is None else activity
        by_id = {item["id"]: item for item in all_items}
        status_by_id = {status["id"]: status for status in statuses}
        member_by_id = {member["id"]: member for member in snapshot.get("members", [])}
        view = self.currentWidget()
        if view is self.list_view:
            list_items = items if project is None else [project, *items]
            self.list_view.refresh(list_items, by_id, status_by_id, member_by_id)
        elif view is self.board_view:
            self.board_view.refresh(items, by_id, statuses, member_by_id)
        elif view is self.timeline_view:
            self.timeline_view.refresh(items, by_id, status_by_id)
        elif view is self.activity_view:
            self.activity_view.refresh(activity, by_id)
        elif view is self.pert_view:
            self.pert_view.refresh(items if pert_items is None else pert_items, by_id)
