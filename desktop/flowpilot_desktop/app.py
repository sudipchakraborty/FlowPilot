"""Composition root for the FlowPilot desktop workspace."""

import json
import os
from functools import partial
from html import escape
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, QStandardPaths, Qt, QTimer, Slot
from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QFileDialog, QFrame, QHBoxLayout, QMainWindow, QMessageBox,
    QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

from .background import BackgroundJob
from .collaboration.accounts import authorize, permits
from .controls import FilterBar, ToolbarCaption, WorkspaceActivity, WorkspaceSidebar, WorkspaceSummary, button, text_label
from .core import JsonWorkspaceRepository, RevisionConflict, WorkspaceError, apply_action
from .core.note_entries import note_title
from .core.transfer import create_workspace_backup, export_workspace, read_workspace_export
from .creation_shortcuts import add_creation_shortcuts
from .dialogs import SearchDialog, WorkspaceSettingsDialog
from .editor import ItemDialog, MoveDialog
from .editor.confirmation import confirmed_delete
from .editor.model import CHILD_KINDS
from .mailing_list import MailingList, MailingListDialog
from .menus import WorkspaceMenuBar
from .offline.commands import parse_command
from .offline.widget import OfflineTools
from .operation_progress import OperationProgress
from .profile_controls import AvatarButton, profile_gear
from .profile_dialog import ProfileDialog
from .selectors import filter_items, scoped_records
from .theme import THEME_CHOICES, apply_theme
from .views import WorkspaceViews
from .views.progress_info import project_notes
from .views.projects_view import ProjectsView
from .workspace_transfer import WorkspaceTransfer


_PREFERENCES_KEY = "desktopPreferences"
_WORKSPACE_FILES = "FlowPilot workspace (*.json)"
_ROLE_LABELS = {"view": "View only", "viewer": "Viewer (Read)", "editor": "Editor (Write)", "admin": "Admin"}


class WorkspaceWindow(QMainWindow):
    """! Native workspace navigation, views, and commands over a supplied repository.

    @param repository A local or remote workspace adapter supplying read and write operations.
    @param icon The optional application logo.
    @param settings Optional QSettings scoped to this workspace.
    @param protected_paths Additional project files that exports cannot replace.
    @param switch_workspace Optional callback for signing in with different credentials.
    @param sign_out Optional callback ending the current session and reopening sign-in.
    @param workspace_actions Optional provider of create_workspace, workspace_choices and make_active.
    @param on_password_changed Optional handler for a saved sign-in at this destination.
    @param owner_mail_settings Optional provider of the linked account's original email settings.
    @param initial_theme Appearance for a new workspace without saved preferences.
    @param superuser Optional local library command accepting workspaces=True to open access controls.
    @param initial_snapshot Workspace already read by the startup worker, when available.
    @param document_account Stable opaque identity for this account's local folder choices.
    """

    def __init__(self, repository, *, icon=None, settings=None, protected_paths=(), notifications=None,
                 connection_settings=None, connection_label=None, switch_workspace=None, sign_out=None, workspace_actions=None,
                 sync_ms=0, on_password_changed=None, owner_mail_settings=None, initial_theme="system",
                 superuser=None, initial_snapshot=None, document_account=None, parent=None):
        super().__init__(parent)
        self.repository = repository
        self.snapshot = repository.read() if initial_snapshot is None else initial_snapshot
        self._signed_account = getattr(repository, "account", None)
        self._password_changed = on_password_changed
        self._owner_mail_settings = owner_mail_settings
        self._superuser = superuser
        self._session_invalid = False
        self.project_sync = None
        self._close_progress = None
        self.notifications = notifications
        self.attachments = getattr(repository, "attachments", None) if self._can_open_files else None
        if self._can_open_files and self.attachments is None and isinstance(repository, JsonWorkspaceRepository):
            from .git_sync.snapshot import LocalAttachments
            self.attachments = LocalAttachments(repository)
        self._connection_settings = connection_settings
        self._connection_label = connection_label
        self._switch_workspace = switch_workspace
        self._sign_out = sign_out
        self._connection_problem = ""
        self.settings = settings
        username = getattr(self._signed_account, "username", "")
        self._document_account = document_account or username
        # Group aliases may be reassigned. Keep recipients on the stable identity
        # and preserve existing lists for accounts that use permanent logins.
        if getattr(self._signed_account, "is_group_alias", False):
            self.mailing_list = MailingList(settings if document_account else None, account_id=f"group:{document_account}")
        else:
            self.mailing_list = MailingList(settings, account_id=username)
        self.workspace_path = getattr(repository, "data_path", None)
        seed_path = getattr(repository, "seed_path", None)
        if self.workspace_path is not None:
            self.workspace_path = Path(self.workspace_path)
            protected_paths = (*protected_paths, self.workspace_path.with_suffix(self.workspace_path.suffix + ".lock"))
        self._protected_paths = tuple(
            Path(path) for path in (*protected_paths, self.workspace_path, seed_path) if path is not None
        )
        self._saved_preferences = self._load_preferences()
        self.theme = "system"
        self.project_id = None
        self._projects_open = False
        self.setWindowTitle("FlowPilot")
        self.setMinimumSize(820, 560)
        self.resize(1320, 810)
        if icon is not None:
            self.setWindowIcon(icon)
        self._build_window(icon)
        self._build_menus(workspace_actions)
        self._restore_preferences(self._saved_preferences or {"theme": initial_theme})
        self._sync_timer = QTimer(self)
        self._choices_timer = QTimer(self)
        if sync_ms:
            self._sync_job = BackgroundJob(self)
            self._sync_job.finished.connect(self._accept_sync)
            self._sync_timer.timeout.connect(self._poll_workspace)
            self._sync_timer.start(sync_ms)

    @property
    def _role(self):
        if self._session_invalid:
            return "viewer"
        return self._signed_account.role if self._signed_account is not None else "admin"

    @property
    def _can_edit(self):
        return self._role in ("admin", "editor")

    @property
    def _can_export(self):
        """! Keep screen-only access separate from exporting or copying workspace data."""
        return not self._session_invalid and permits(self._role, "export")

    @property
    def _can_open_files(self):
        """! Apply one policy to stored copies, external shortcuts and item attachments."""
        return not self._session_invalid and permits(self._role, "attachmentDownload")

    @property
    def _can_import(self):
        return (self._role == "admin" and callable(getattr(self.repository, "transact", None))
                and not getattr(self.repository, "is_remote", False))

    def _build_window(self, icon):
        self.shell_pages = QStackedWidget()
        self.setCentralWidget(self.shell_pages)
        shell = QWidget()
        outer = QHBoxLayout(shell)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.shell_pages.addWidget(shell)
        self.signed_out_page = QWidget()
        retry = QVBoxLayout(self.signed_out_page)
        retry.setAlignment(Qt.AlignmentFlag.AlignCenter)
        retry.addWidget(text_label("Sign in again", "heading"), alignment=Qt.AlignmentFlag.AlignHCenter)
        retry.addWidget(text_label("Your FlowPilot session has expired.", "muted"))
        if self._sign_out is not None or self._switch_workspace is not None:
            sign_in = button("Open sign-in", primary=True)
            sign_in.clicked.connect(self._sign_out or self._switch_workspace)
            retry.addWidget(sign_in, alignment=Qt.AlignmentFlag.AlignHCenter)
        self.shell_pages.addWidget(self.signed_out_page)

        self.sidebar = WorkspaceSidebar(icon)
        self.sidebar.home_requested.connect(self.open_home)
        self.sidebar.activity_requested.connect(self.open_activity)
        self.sidebar.projects_requested.connect(self.open_projects)
        self.sidebar.settings_requested.connect(self.open_settings)
        outer.addWidget(self.sidebar)

        content = QWidget()
        main_layout = QVBoxLayout(content)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        outer.addWidget(content, 1)

        topbar = QFrame()
        topbar.setObjectName("topbar")
        top = QHBoxLayout(topbar)
        top.setContentsMargins(25, 9, 25, 9)
        self.sidebar_toggle = button("☰")
        self.sidebar_toggle.setFixedWidth(38)
        self.sidebar_toggle.setToolTip("Toggle sidebar")
        self.sidebar_toggle.setAccessibleName("Toggle sidebar")
        self.sidebar_toggle.clicked.connect(self._toggle_sidebar)
        top.addWidget(self.sidebar_toggle)
        self.location = ToolbarCaption()
        top.addWidget(self.location, 1)
        self.creation_shortcuts = QHBoxLayout()
        top.addLayout(self.creation_shortcuts)
        top.addStretch()
        self.connection_badge = ToolbarCaption()
        self.connection_badge.setObjectName("connectionBadge")
        top.addWidget(self.connection_badge)
        search = button("Search workspace    Ctrl+K", name="searchButton")
        search.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        search.setAccessibleName("Search workspace")
        search.clicked.connect(self.open_search)
        top.addWidget(search)
        self.avatar_button = self.profile_button = None
        if (self._signed_account is not None and callable(getattr(self.repository, "read_profile", None))
                and callable(getattr(self.repository, "save_profile", None))):
            self.avatar_button = AvatarButton(self.open_profile)
            self.profile_button = profile_gear(self.open_profile)
            top.addWidget(self.avatar_button)
            self._set_profile(self._signed_account)
        main_layout.addWidget(topbar)
        self.activity = WorkspaceActivity()
        main_layout.addWidget(self.activity)

        page = QWidget()
        page.setObjectName("workPage")
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(24, 19, 24, 15)
        page_layout.setSpacing(13)
        main_layout.addWidget(page, 1)

        header = QHBoxLayout()
        title_block = QVBoxLayout()
        title_block.setSpacing(2)
        self.heading = text_label(role="title")
        self.heading.setWordWrap(True)
        self.compact_heading = ToolbarCaption()
        self.compact_heading.setProperty("role", "heading")
        self.subtitle = text_label(role="muted")
        self.subtitle.setWordWrap(True)
        self.subtitle.setMaximumHeight(54)
        title_block.addWidget(self.heading)
        title_block.addWidget(self.compact_heading)
        title_block.addWidget(self.subtitle)
        header.addLayout(title_block, 1)
        self.edit_project = button("Edit project")
        self.edit_project.clicked.connect(self._edit_current_project)
        header.addWidget(self.edit_project, alignment=Qt.AlignmentFlag.AlignTop)
        self.new_item = button("New item", primary=True, name="newItem")
        self.new_item.clicked.connect(lambda: self.create_item())
        header.addWidget(self.new_item, alignment=Qt.AlignmentFlag.AlignTop)
        self.new_project = button("Create project", primary=True, name="newProject")
        self.new_project.clicked.connect(self.create_project)
        header.addWidget(self.new_project, alignment=Qt.AlignmentFlag.AlignTop)
        page_layout.addLayout(header)

        self.summary = WorkspaceSummary()
        page_layout.addWidget(self.summary)
        self.filters = FilterBar()
        self.filters.changed.connect(self.refresh)
        page_layout.addWidget(self.filters)

        self.work_surface = QStackedWidget()
        self.views = WorkspaceViews(items=lambda: self.snapshot["items"],
                                    can_export=self._can_export, can_open_files=self._can_open_files,
                                    write_progress=self._write_progress if self._can_edit else None,
                                    attachment_service=self.attachments, reload_documents=self.reload,
                                    write_documents=self.dispatch if self._can_edit else None,
                                    document_settings=self._document_settings(), document_account=self._document_account,
                                    document_access=lambda: self._can_edit and self._close_progress is None,
                                    protected_paths=self._protected_paths)
        self.views.item_open_requested.connect(self.open_item)
        self.views.move_dialog_requested.connect(self.open_move)
        self.views.item_child_requested.connect(self.create_child_item)
        self.views.item_update_requested.connect(self._update_item)
        self.views.status_requested.connect(self._change_status)
        self.views.move_requested.connect(self._move_item)
        self.views.create_requested.connect(self.create_item)
        for view in self.views.note_views:
            view.export_requested.connect(partial(self._export_progress, field=view.field))
            view.send_requested.connect(partial(self._send_progress, field=view.field))
        self.views.currentChanged.connect(lambda _: self.refresh())
        self.work_surface.addWidget(self.views)
        self.first_project = self._first_project_panel()
        self.work_surface.addWidget(self.first_project)
        self.projects_view = ProjectsView()
        self.projects_view.project_open_requested.connect(self.open_project)
        self.projects_view.item_open_requested.connect(self.open_item)
        self.projects_view.item_move_requested.connect(self._move_item)
        self.projects_view.item_child_requested.connect(self.create_child_item)
        self.projects_view.create_project_requested.connect(self.create_project)
        self.work_surface.addWidget(self.projects_view)
        page_layout.addWidget(self.work_surface, 1)
        self.tools = OfflineTools(
            self._run_command, lambda: (self.snapshot, self.project_id),
            model=os.environ.get("FLOWPILOT_OLLAMA_MODEL", "").strip(),
        )
        main_layout.addWidget(self.tools)

    def _document_settings(self):
        """! Persist folder permissions only with a stable account on the current LAN host."""
        if getattr(self.repository, "is_remote", False) and not getattr(self.repository, "document_scope", None):
            return None
        return self.settings

    def _first_project_panel(self):
        panel = QFrame()
        panel.setObjectName("firstProject")
        body = QVBoxLayout(panel)
        body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        body.setContentsMargins(22, 22, 22, 22)
        body.setSpacing(10)
        title = text_label("Start with a project", "heading")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        body.addWidget(title)
        description = text_label("Find your new project under Projects to add epics and tasks.", "muted")
        description.setAlignment(Qt.AlignmentFlag.AlignCenter)
        description.setWordWrap(True)
        body.addWidget(description)
        self.first_project_button = button("Create project", primary=True, name="createFirstProject")
        self.first_project_button.clicked.connect(self.create_project)
        body.addWidget(self.first_project_button, alignment=Qt.AlignmentFlag.AlignHCenter)
        return panel

    def _build_menus(self, workspace_actions):
        labels = tuple(self.views.tabText(index) for index in range(self.views.count()))
        self._view_names = self.views.view_keys
        commands = {
            "new_item": lambda: self.create_item(), "new_project": self.create_project, "exit": self.close,
            "export": self.export_configuration, "import": self.import_configuration,
            "edit_project": self._edit_current_project, "search": self.open_search,
            "settings": self.open_settings, "home": self.open_home, "reload": self.reload,
            "help": self._show_help, "about": self._show_about, "workspace_info": self._show_workspace_info,
            "support": self._open_support, "mailing_list": self.open_mailing_list,
            "sidebar": self._toggle_sidebar, "console": lambda: self.tools.toggle(0),
        }
        if self._switch_workspace is not None:
            commands["switch"] = self._switch_workspace
        if self._sign_out is not None:
            commands["sign_out"] = self._sign_out
        if self._superuser is not None:
            commands["superuser"] = self._superuser
        if workspace_actions is not None:
            if not getattr(self.repository, "is_remote", False):
                commands["create_workspace"] = workspace_actions.create_workspace
                commands.update(workspace_choices=workspace_actions.workspace_choices,
                                make_active=workspace_actions.make_active)
            if hasattr(workspace_actions, "activate_import"):
                self._transfer = WorkspaceTransfer(
                    self, workspace_actions.library, workspace_actions.activate_import, workspace_actions._can_leave,
                )
                commands.update(export_workspace=self._transfer.export_workspace,
                                import_workspace=self._transfer.import_workspace)
        choices = [*zip(self._view_names, labels), ("projects", "Projects")]
        self.workspace_menu = WorkspaceMenuBar(commands, choices, THEME_CHOICES, self)
        self.switch_button = None
        if self.workspace_menu.switch_workspace_action is not None:
            action = self.workspace_menu.switch_workspace_action
            self.switch_button = button(action.text().rstrip("…"), name="switchWorkspace")
            self.switch_button.setToolTip("Choose another workspace on this computer or join one on the LAN")
            self.switch_button.clicked.connect(action.trigger)
        self.account_controls = None
        if self.profile_button or self.switch_button:
            self.account_controls = QWidget()
            row = QHBoxLayout(self.account_controls)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(6)
            if self.profile_button:
                row.addWidget(self.profile_button)
            if self.switch_button:
                row.addWidget(self.switch_button)
            else:
                row.addStretch()
        add_creation_shortcuts(self.creation_shortcuts, self.workspace_menu.create_workspace_action,
                               self.workspace_menu.create_project_action)
        self.workspace_menu.view_selected.connect(self._choose_view)
        self.workspace_menu.theme_selected.connect(self._set_theme)
        self.setMenuBar(self.workspace_menu)

    def _load_preferences(self):
        if self.settings is None:
            return {}
        try:
            stored = json.loads(self.settings.value(_PREFERENCES_KEY, "{}", type=str))
        except (ValueError, TypeError, RecursionError):
            return {}
        return stored if isinstance(stored, dict) else {}

    def _preferences(self):
        status, assignee, priority, upcoming = self.filters.values()
        return {
            "theme": self.theme,
            "projectId": self.project_id,
            "view": "projects" if self._projects_open else self._view_names[self.views.currentIndex()],
            "filters": {"status": status, "assignee": assignee, "priority": priority, "upcoming": upcoming},
            "sidebarCollapsed": self.sidebar.isHidden(),
        }

    def _restore_preferences(self, preferences):
        theme = preferences.get("theme")
        self.theme = theme if isinstance(theme, str) and theme in THEME_CHOICES else "system"
        apply_theme(QApplication.instance(), self.theme)
        self._set_sidebar_visible(preferences.get("sidebarCollapsed") is not True)
        project_id = preferences.get("projectId")
        self.project_id = project_id if isinstance(project_id, str) else None
        self._set_view(preferences.get("view"))

        filters = preferences.get("filters")
        filters = filters if isinstance(filters, dict) else {}
        status, assignee, priority = (filters.get("status"), filters.get("assignee", "any"), filters.get("priority"))
        self.filters.refresh_choices(self.snapshot)
        self.filters.set_values(
            status if isinstance(status, str) else None,
            assignee if assignee is None or isinstance(assignee, str) else "any",
            priority if isinstance(priority, str) else None,
            filters.get("upcoming") is True,
        )
        self.refresh()

    def _sync_menu_preferences(self):
        preferences = self._preferences()
        self.workspace_menu.update_selection(
            preferences["view"], self.theme, project_selected=self.project_id is not None,
            can_edit=self._can_edit, can_admin=self._role == "admin", can_import=self._can_import,
            can_read=not self._session_invalid, can_export=self._can_export,
        )
        if self.settings is not None and preferences != self._saved_preferences:
            self.settings.setValue(_PREFERENCES_KEY, json.dumps(preferences))
            self.settings.sync()
            if self.settings.status() == self.settings.Status.NoError:
                self._saved_preferences = preferences

    def _set_theme(self, theme):
        self.theme = theme
        apply_theme(QApplication.instance(), theme)
        self._sync_menu_preferences()

    def _set_sidebar_visible(self, visible):
        """! Keep profile and workspace controls together in either layout."""
        self.sidebar.setVisible(visible)
        target = self.sidebar if visible else self.tools
        controls = self.account_controls
        if controls is None or controls.parentWidget() is target:
            return
        if visible:
            self.sidebar.layout().addWidget(controls)
        else:
            self.tools.prepend_control(controls)
        controls.show()

    def _toggle_sidebar(self):
        self._set_sidebar_visible(self.sidebar.isHidden())
        self._sync_menu_preferences()

    def _refresh_connection(self):
        label = self._connection_label() if self._connection_label is not None else ""
        account = self._signed_account
        name = getattr(account, "display_name", "") or getattr(account, "username", "")
        role = _ROLE_LABELS.get(account.role, account.role.title()) if account is not None else ""
        user = f"{name} · {role}" if account is not None else ""
        summary = " · ".join(filter(None, (self._connection_problem or label, user)))
        self.connection_badge.set_caption(summary, self._connection_problem or user)
        self.connection_badge.setVisible(bool(summary))

    def refresh(self):
        """Render the current snapshot, preserving view and filter selection."""
        if self._session_invalid:
            return
        snapshot = self.snapshot
        workspace_name = snapshot["workspace"]["name"]
        self.setWindowTitle(f"FlowPilot — {workspace_name}")
        projects = [item for item in snapshot["items"] if item["kind"] == "project"]
        project = next((entry for entry in projects if entry["id"] == self.project_id), None)
        self.project_id = project["id"] if project else None
        self.views.set_project(project)
        activity_view = not self._projects_open and self.views.currentWidget() is self.views.activity_view
        subtitle = ""
        if self._projects_open:
            title = "Projects"
        elif project:
            title = project["title"]
            subtitle = project["description"] or project["key"]
        elif activity_view:
            title = "Activity"
        else:
            title = "All work"
            subtitle = f"{len(projects)} {'project' if len(projects) == 1 else 'projects'} in {workspace_name}"
        self.location.set_caption(f"{workspace_name}   /   {title}")
        self.location.setMaximumWidth(max(208, self.location.sizeHint().width()))
        self.heading.setText(title)
        self.compact_heading.set_caption(title)
        self.subtitle.setText(subtitle)
        self._size_project_header()
        self.edit_project.setVisible(project is not None)
        self.edit_project.setText("Edit project" if self._can_edit else "Project details")
        active_page = "projects" if self._projects_open or project else ("activity" if activity_view else "home")
        self.sidebar.refresh(workspace_name, active_page)
        self.sidebar.settings_button.setVisible(self._role == "admin")
        self.new_project.setVisible(self._projects_open and self._can_edit)
        self.new_item.setVisible(not self._projects_open and self._can_edit)
        self.first_project_button.setVisible(self._can_edit)
        self.projects_view.set_editable(self._can_edit)
        self.views.list_view.set_editable(self._can_edit)
        self.views.board_view.set_editable(self._can_edit)
        self._refresh_connection()

        if self._projects_open:
            self.summary.hide()
            self.filters.hide()
            self.projects_view.refresh(projects, {item["id"]: item for item in snapshot["items"]})
            self.work_surface.setCurrentWidget(self.projects_view)
        else:
            self._refresh_work_views(project, activity_view)
        self._sync_menu_preferences()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "views") and self.views.currentWidget() in self.views.project_views:
            self._size_project_header()

    def _size_project_header(self):
        """! Reserve space for project notes and documents on short laptop displays."""
        project_tab = self.project_id is not None and self.views.currentWidget() in self.views.project_views
        compact = project_tab and self.height() < 720
        self.compact_heading.setVisible(compact)
        self.heading.setVisible(not compact)
        self.subtitle.setVisible(not compact and bool(self.subtitle.text()))
        if project_tab:
            self.summary.setVisible(not compact and self.views.currentWidget() in self.views.note_views)

    def _refresh_work_views(self, project, activity_view):
        snapshot = self.snapshot
        items, activity = scoped_records(snapshot, self.project_id)
        self.filters.refresh_choices(snapshot)
        visible = filter_items(items, *self.filters.values())
        self.filters.show_counts(len(visible), len(items))
        first_project = not snapshot["items"] and self.views.currentWidget() is self.views.list_view
        self.summary.refresh(items, snapshot["statuses"])
        if self.views.currentWidget() not in self.views.project_views:
            self.summary.setVisible(not activity_view and not first_project)
        self.filters.setVisible(not activity_view and not first_project and
                                self.views.currentWidget() not in (self.views.pert_view, *self.views.project_views))
        if self.new_item.property("primary") != (not first_project):
            self.new_item.setProperty("primary", not first_project)
            self.new_item.style().unpolish(self.new_item)
            self.new_item.style().polish(self.new_item)
        self.work_surface.setCurrentWidget(self.first_project if first_project else self.views)
        self.views.refresh(snapshot, visible, activity, project=project, pert_items=items)

    def _set_view(self, view):
        self._projects_open = view == "projects"
        if self._projects_open:
            self.project_id = None
        else:
            with QSignalBlocker(self.views):
                self.views.setCurrentIndex(self._view_names.index(view) if view in self._view_names else 0)

    def _choose_view(self, view):
        if view == "projects":
            self.open_projects()
        else:
            self._set_view(view)
            self.refresh()

    def _navigate(self, project_id, view):
        self.project_id = project_id
        self.filters.reset(notify=False)
        self._set_view(view)
        self.refresh()

    def open_home(self):
        """Switch to the workspace list."""
        self._navigate(None, "list")

    def open_activity(self):
        """Switch to the workspace-wide activity feed."""
        self._navigate(None, "activity")

    def open_projects(self):
        """! Open the workspace's project list."""
        self._navigate(None, "projects")

    def open_project(self, item_id):
        """! Open the selected project and its work in the List view."""
        self._navigate(item_id, "list")
        self.views.list_view.reveal_project(item_id)

    def reload(self):
        """Read the current on-disk workspace and refresh the views."""
        if self._session_invalid:
            return
        try:
            self.snapshot = self.repository.read()
        except (OSError, ValueError, WorkspaceError) as error:
            if not self._end_revoked_session(error):
                QMessageBox.warning(self, "Unable to reload workspace", str(error))
        else:
            self._connection_problem = ""
            self.refresh()
            self.statusBar().showMessage("Workspace reloaded", 2500)

    def _poll_workspace(self):
        read_if_changed = getattr(self.repository, "read_if_changed", None)
        if read_if_changed is not None:
            self._sync_job.start(read_if_changed, self.snapshot["revision"])
        else:
            self._sync_job.start(self.repository.read)

    def watch_workspace_choices(self, initial, read_choices, activate):
        """! Refresh the sidebar when a grant changes without a project revision.

        @param initial Authorized entries already loaded at startup.
        @param read_choices Background callback revalidating the current session.
        @param activate Command that checks access again before switching.
        """
        self._last_choices = None
        self._activate_choice = activate
        self._read_choices = read_choices
        self._choices_job = self._new_choices_job()
        self._choices_timer.timeout.connect(lambda: self._choices_job.start(self._read_choices))
        self._choices_timer.start(2500)
        self.show_workspace_choices(initial)

    def _new_choices_job(self):
        """! Bind each series of grant checks to the sign-in that requested it."""
        job = BackgroundJob(self)
        job.finished.connect(self._accept_choices)
        return job

    @Slot(object, object)
    def _accept_choices(self, choices, error):
        """! Ignore late results, including authorization failures for an old password."""
        if self.sender() is self._choices_job:
            self.show_workspace_choices(choices, error)

    @Slot(object, object)
    def show_workspace_choices(self, choices, error=None):
        """! Apply a fresh grant list on the GUI thread without resetting unchanged selections."""
        if self._session_invalid or not self._choices_timer.isActive():
            return
        if error is not None:
            if getattr(error, "status", None) == 401:
                self._accept_sync(None, error)
                return
            choices = []
        if self._last_choices != choices:
            self._last_choices = choices
            self.sidebar.set_workspaces(choices, self._activate_choice, self.workspace_menu.create_workspace_action.trigger)

    def _end_revoked_session(self, error):
        """! Close an invalid session on the first failed permission check, including manual reloads."""
        if getattr(error, "status", None) != 401 and getattr(error, "code", None) != "invalid_accounts":
            return False
        if self._session_invalid:
            return True
        self._session_invalid = True
        self._connection_problem = "Sign in again"
        self._sync_timer.stop()
        self._choices_timer.stop()
        self.views.setEnabled(False)
        self.views.set_project(None)
        self.shell_pages.setCurrentWidget(self.signed_out_page)
        self.setWindowTitle("FlowPilot — Sign in again")
        self.sidebar.set_workspaces([], None, None)
        self.statusBar().clearMessage()
        if self.project_sync:
            self.project_sync.revoke()
        if self.notifications is not None:
            self.notifications.stop()
        self._sync_menu_preferences()
        for dialog in reversed(self.findChildren(QDialog)):
            if dialog.isVisible():
                dialog.done(QDialog.DialogCode.Rejected)
        self._refresh_connection()
        return True

    def _accept_sync(self, snapshot, error):
        if self._close_progress is not None or self._session_invalid:
            return
        if error is not None:
            if not self._end_revoked_session(error):
                self._connection_problem = "Connection interrupted"
                self._refresh_connection()
            return
        self._connection_problem = ""
        if snapshot is not None and snapshot["revision"] > self.snapshot["revision"]:
            self.snapshot = snapshot
            self.refresh()
        self._refresh_connection()

    def attach_project_sync(self, controller):
        """Show the opening transfer above the workspace and later checks in the status bar."""
        self.project_sync = controller
        self._opening_sync = controller.busy
        controller.progress_changed.connect(self._sync_progress)
        controller.close_ready.connect(self._finish_close)
        self._sync_progress(controller.status.text())

    def _sync_progress(self, text):
        if self._close_progress is not None:
            if self.project_sync.busy:
                self._close_progress.set_stage(text)
        elif self._opening_sync:
            self._opening_sync = self.project_sync.busy
            self.activity.set_sync(text if self._opening_sync else "")

    def closeEvent(self, event):
        """Keep the event loop available for progress until the final comparison finishes."""
        self._sync_timer.stop()
        self._choices_timer.stop()
        if self.project_sync is not None and self.project_sync.begin_close():
            event.ignore()
            if self._close_progress is None:
                self.activity.set_sync("")
                self.activity.hide()
                self._close_progress = OperationProgress(
                    "Closing FlowPilot", self,
                    slow_message="Sync is taking longer than usual. Keep this computer on until FlowPilot closes.",
                )
                self._close_progress.set_stage(self.project_sync.status.text())
            return
        super().closeEvent(event)

    def _finish_close(self, warning):
        self._close_progress.hide()
        if not warning:
            self.close()
            return
        # Leave time to read an offline or conflict notice without holding up an unattended exit.
        notice = QMessageBox(QMessageBox.Icon.Warning, "Closing FlowPilot", warning,
                             QMessageBox.StandardButton.Close, self)
        notice.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        notice.finished.connect(self.close)
        timeout = QTimer(notice)
        timeout.setSingleShot(True)
        timeout.timeout.connect(notice.accept)
        timeout.start(6000)
        notice.open()

    def export_configuration(self):
        """! Save a portable copy of the current workspace and its display preferences."""
        if not self._can_export:
            return
        filename, _ = QFileDialog.getSaveFileName(
            self, "Export FlowPilot workspace", "FlowPilot-workspace.json", _WORKSPACE_FILES,
        )
        if not filename or not self._can_export:
            return
        try:
            path = Path(filename).resolve()
            if any(path == protected.resolve() or protected.resolve() in path.parents for protected in self._protected_paths):
                raise ValueError("Choose a separate export file to keep FlowPilot's workspace data and seed intact.")
            export_workspace(path, self.repository.read(), self._preferences())
        except (OSError, RuntimeError, ValueError, WorkspaceError) as error:
            if not self._end_revoked_session(error):
                self._show_message("Unable to export workspace", str(error), QMessageBox.Icon.Warning)
        else:
            self.statusBar().showMessage(f"Workspace exported to {path}", 8000)

    def import_configuration(self):
        """! Restore a portable workspace over the active one, after saving a recovery copy."""
        if not self._can_import:
            return
        revision = self.snapshot["revision"]
        name = self.snapshot["workspace"]["name"]
        filename, _ = QFileDialog.getOpenFileName(self, f"Replace {name} from JSON", "", f"{_WORKSPACE_FILES};;All files (*)")
        if not filename:
            return
        try:
            snapshot, preferences = read_workspace_export(Path(filename))
        except (OSError, ValueError, WorkspaceError) as error:
            self._show_message("Unable to import workspace", str(error), QMessageBox.Icon.Warning)
            return

        buttons = QMessageBox.StandardButton
        confirmed = QMessageBox.question(
            self, f"Replace {name}?",
            f"Import will replace all projects, work items, and settings in “{escape(name)}”. "
            "FlowPilot will save a recovery copy first.",
            buttons.Yes | buttons.No, buttons.No,
        )
        if confirmed != buttons.Yes:
            return

        previous_preferences = self._preferences()
        backup = None

        def replace_workspace(current):
            nonlocal backup
            backup_location = self.workspace_path
            if backup_location is None:
                data_directory = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
                if not data_directory:
                    raise WorkspaceError("FlowPilot could not locate a directory for the recovery copy.")
                directory = Path(data_directory)
                directory.mkdir(parents=True, exist_ok=True)
                backup_location = directory / "workspace.json"
            backup = create_workspace_backup(backup_location, current, previous_preferences)
            return snapshot

        try:
            self.snapshot = self.repository.transact(revision, replace_workspace)
        except RevisionConflict:
            self.reload()
            self._show_message(
                "Workspace changed", "The active workspace changed. Review it and retry the import.",
                QMessageBox.Icon.Warning,
            )
            return
        except (OSError, ValueError, WorkspaceError) as error:
            self._show_message("Unable to import workspace", str(error), QMessageBox.Icon.Warning)
            return

        self._saved_preferences = None
        for view in self.views.note_views:
            view.clear_drafts()
        self._restore_preferences(preferences)
        if self.settings is not None and self.settings.status() != self.settings.Status.NoError:
            self._show_message(
                "Workspace imported",
                f"The workspace was imported. FlowPilot could not save display preferences for the next launch.\n\n"
                f"Recovery copy: {backup}",
                QMessageBox.Icon.Warning,
            )
        else:
            self.statusBar().showMessage(f"Workspace imported. Recovery copy: {backup}", 12000)

    def _show_message(self, title, message, icon=QMessageBox.Icon.Information):
        dialog = QMessageBox(icon, title, "", QMessageBox.StandardButton.Ok, self)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(message)
        dialog.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        dialog.exec()

    def _show_help(self):
        self._show_message(
            "FlowPilot quick start",
            "Select + next to Workspaces to create one. Choose Use a separate workspace password "
            "for an independent login. Click a listed workspace to switch instantly.\n\n"
            "Select the gear at the bottom left or your picture at the top right to edit your profile. "
            "Changing your password affects only the open workspace. Administrators can also use "
            "Workspace settings → General → Change password.\n\n"
            "Choose Switch workspace and enter your username and password. The sidebar shows the workspaces "
            "available to that sign-in. For a network host, choose Join via LAN.\n\n"
            "To sign in from another PC, select Edit → Project sync → Allow sign-in from other PCs and "
            "Save and sync. On a new PC choose Open synced workspace at sign-in.\n\n"
            "Use File → Export workspace to copy the active workspace and File → Import workspace to open a separate copy.\n\n"
            "Choose Projects in the sidebar. Use the arrow to show children and + to add one. "
            "Double-click a project to open its work. Use Create project to start a new project.\n\n"
            "Double-click a work item to open its details. Choose Add child Item to add work under it.\n\n"
            "Open a project and use Gantt to view its dates or PERT to view its prerequisites. "
            "Set dates and scheduling details from the item editor. Press Ctrl+K to search.\n\n"
            "Save project updates in Progress Info and open tasks in Pending Teask. "
            "Export a PDF or use Send to choose an address "
            "from Edit → Mailing List. Choose GitHub to fetch and add selected comments.\n\n"
            "In Documents, use Upload to link files or Track folder to add links when files appear. "
            "FlowPilot checks that folder while the project is open and when you reopen it. "
            "Read or higher is required to see linked paths and open files.\n\n"
            "Open the Command console or Ask Prabha at the bottom.\n\n"
            "Use Workspace settings → Collaboration to add accounts or share on LAN. "
            "The library superuser can create groups in Edit → Superuser → Groups. "
            "In Workspaces → Group access, choose View, Read or Write for each group.\n\n"
            "Choose Support to send a question or report a problem with an optional screenshot.",
        )

    def open_mailing_list(self):
        """! Edit the signed-in user's recipients independently of workspace content."""
        if not self._session_invalid:
            dialog = MailingListDialog(self.mailing_list, self)
            dialog.exec()
            dialog.deleteLater()

    def _write_progress(self, action):
        """! Save against the displayed project and keep a failed draft available for retry."""
        if not self._can_edit or action["id"] != self.project_id:
            return False
        field = action.get("noteField", "comments")
        feedback = next(view.feedback for view in self.views.note_views if view.field == field)
        feedback.hide()
        try:
            self.dispatch(action)
        except (ValueError, WorkspaceError) as error:
            feedback.setText(str(error))
            feedback.show()
            return False
        return True

    def _export_progress(self, selected=None, date_range=None, *, field="comments"):
        """! Export the selected project's saved notes, excluding any unsaved draft."""
        from .progress_report import export_progress

        project = self._current_progress_project(field)
        if project and self._can_export:
            path = export_progress(self, project, self._read_for_report, self._protected_paths,
                                   selected=selected, date_range=date_range)
            if path:
                self.statusBar().showMessage(f"{note_title(field)} exported to {path}", 8000)

    def _read_for_report(self):
        """! Recheck the active session after closing a potentially long-lived save dialog."""
        if not self._can_export:
            raise WorkspaceError("Sign in again to export this report.", status=401)
        try:
            return self.repository.read()
        except WorkspaceError as error:
            self._end_revoked_session(error)
            raise

    def _current_progress_project(self, field="comments"):
        if self._session_invalid or self.project_id is None:
            return None
        return next((project_notes(item, field) for item in self.snapshot["items"]
                     if item["id"] == self.project_id and item["kind"] == "project" and item.get(field)), None)

    def _send_progress(self, *, field="comments"):
        """! Ask the user to select a single recipient for this project's report."""
        from .progress_report import SendProgressDialog

        project = self._current_progress_project(field)
        if not project or not self._can_edit:
            return
        setup = (lambda: self.open_settings(email=True)) if self._role == "admin" else None
        dialog = SendProgressDialog(project, self.mailing_list, self.notifications, self.repository.read,
                                    setup=setup, parent=self)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.statusBar().showMessage(f"{note_title(field)} sent to {dialog.recipient.currentText()}", 8000)
        finally:
            dialog.deleteLater()

    def _open_support(self):
        """! Let any active user contact support. Only local administrators can edit mail setup."""
        from .support_dialog import SupportDialog
        from .support_mail import SupportMail

        if self._session_invalid:
            return
        try:
            mail = SupportMail()
        except ValueError as error:
            self._show_message("Support email setup", str(error), QMessageBox.Icon.Warning)
            return
        local_admin = self._role == "admin" and not getattr(self.repository, "is_remote", False)
        dialog = SupportDialog(mail, name=getattr(self._signed_account, "display_name", ""),
                               authorize_setup=self._require_live_admin if local_admin else None, parent=self)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.statusBar().showMessage(f"Support request sent to {mail.receiver}", 8000)
        finally:
            dialog.deleteLater()

    def _show_about(self):
        from .updater.release import VERSION
        self._show_message("About FlowPilot", f"FlowPilot {VERSION}\nA native desktop workspace for planning and tracking projects.")

    def _show_workspace_info(self):
        if self._session_invalid:
            return
        location = str(self.workspace_path) if self.workspace_path is not None else "Managed by the workspace repository"
        self._show_message(
            "Workspace information",
            f"Workspace: {self.snapshot['workspace']['name']}\n"
            f"Saved at: {location}\n"
            f"Revision: {self.snapshot['revision']}",
        )

    def dispatch(self, action, expected_revision=None):
        """Commit an action and return the new snapshot to the calling dialog."""
        if self._session_invalid:
            raise WorkspaceError("Sign in again to continue.", status=401)
        if self._signed_account is not None:
            authorize(self._role, action.get("type") if isinstance(action, dict) else None)
        revision = self.snapshot["revision"] if expected_revision is None else expected_revision
        try:
            remote_action = getattr(self.repository, "apply_action", None)
            snapshot = (remote_action(action, revision) if remote_action is not None else
                        self.repository.transact(revision, lambda current: apply_action(current, action)))
        except RevisionConflict:
            self.reload()
            if expected_revision is None:
                raise ValueError("This workspace changed in another window. Review the latest changes and retry.") from None
            raise ValueError("This workspace changed in another window. Close the dialog and try again.") from None
        except WorkspaceError as error:
            self._end_revoked_session(error)
            raise
        except OSError as error:
            raise ValueError(f"The workspace could not be saved. {error}") from error
        self.snapshot = snapshot
        if self.notifications is not None:
            self.notifications.wake()
        self.refresh()
        self.statusBar().showMessage("Workspace saved", 2500)
        return snapshot

    def _dialog_dispatch(self):
        """Bind a dialog and its child dialogs to the revision they opened with."""
        revision = self.snapshot["revision"]

        def dispatch(action):
            nonlocal revision
            snapshot = self.dispatch(action, revision)
            revision = snapshot["revision"]
            return snapshot

        return dispatch

    def create_project(self):
        """Open the creation dialog for a workspace-root project."""
        self.create_item({"kind": "project", "parentId": None})

    def create_item(self, defaults=None, *, fixed_parent_id=None):
        """! Open a new item, optionally requiring a specific parent."""
        if not self._can_edit:
            return
        status, assignee, priority, _ = self.filters.values()
        initial = {
            "parentId": self.project_id if fixed_parent_id is None else fixed_parent_id,
            "kind": "task",
            "statusId": status or self.snapshot["statuses"][0]["id"],
            "assigneeId": None if assignee == "any" else assignee,
            "priority": priority or "medium",
        }
        initial.update(defaults or {})
        dialog = ItemDialog(
            self.snapshot, self._dialog_dispatch(), defaults=initial, fixed_parent_id=fixed_parent_id, parent=self,
        )
        if (dialog.exec() == QDialog.DialogCode.Accepted and self.project_id is not None
                and fixed_parent_id is not None and dialog.fields.kind.currentData() == "project"):
            # An open project's work list stops at subproject boundaries.
            self.statusBar().showMessage("Subproject created. Open Projects to see it in the tree.", 7000)

    def create_child_item(self, parent_id):
        """! Open the new-item form with the supplied parent fixed."""
        parent = next((item for item in self.snapshot["items"] if item["id"] == parent_id), None)
        if parent is not None:
            self.create_item({"kind": CHILD_KINDS[parent["kind"]]}, fixed_parent_id=parent_id)

    def open_item(self, item_id):
        """Open a work item editor if the item still exists."""
        if not self._session_invalid and any(item["id"] == item_id for item in self.snapshot["items"]):
            ItemDialog(
                self.snapshot, self._dialog_dispatch(), item_id=item_id, can_edit=self._can_edit,
                can_copy=self._can_export,
                attachment_service=self.attachments, protected_paths=self._protected_paths, parent=self,
            ).exec()

    def _edit_current_project(self):
        if self.project_id is not None:
            self.open_item(self.project_id)

    def open_move(self, item_id):
        """Open the explicit move dialog for a selected work item."""
        if self._can_edit and any(item["id"] == item_id for item in self.snapshot["items"]):
            MoveDialog(self.snapshot, self._dialog_dispatch(), item_id=item_id, parent=self).exec()

    def _apply_view_action(self, action):
        try:
            self.dispatch(action)
        except (ValueError, WorkspaceError) as error:
            self.refresh()
            QMessageBox.warning(self, "Workspace change incomplete", str(error))

    def _update_item(self, item_id, patch):
        if self._can_edit:
            self._apply_view_action({"type": "updateItem", "id": item_id, "patch": patch})

    def _change_status(self, item_id, status):
        self._update_item(item_id, {"statusId": status})

    def _move_item(self, item_id, parent_id, before_id=None):
        action = {"type": "moveItem", "id": item_id, "parentId": parent_id}
        if before_id is not None:
            action["beforeId"] = before_id
        self._apply_view_action(action)

    def open_search(self):
        """Search the entire workspace and open the chosen result."""
        if self._session_invalid:
            return
        dialog = SearchDialog(self.snapshot["items"], parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.selected_id is not None:
            self.open_item(dialog.selected_id)

    def _set_profile(self, account):
        self._signed_account = account
        self.avatar_button.set_profile(account.display_name or account.username, account.avatar_png)
        self._refresh_connection()

    def open_profile(self, *, change_password=False, parent=None):
        """! Edit the signed-in user independently of workspace administration.

        @param change_password Expand the password fields and focus the current password.
        @param parent Optional settings dialog that opened the profile.
        @return True when the password changed, so callers can retire old access controls.
        """
        if self._session_invalid or self.avatar_button is None:
            return False
        try:
            account = self.repository.read_profile()
        except (OSError, ValueError, WorkspaceError) as error:
            if not self._end_revoked_session(error):
                self._show_message("Unable to open profile", str(error), QMessageBox.Icon.Warning)
            return False
        self._set_profile(account)
        workspace_name = self.snapshot["workspace"]["name"]
        dialog = ProfileDialog(account, self.repository.save_profile, workspace_name=workspace_name,
                               on_password_changed=self._password_changed, parent=parent or self)
        if change_password:
            dialog.change_password.setChecked(True)
            dialog.current.setFocus()
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self._set_profile(dialog.account)
                if dialog.change_password.isChecked():
                    self._refresh_password_access()
                    self.statusBar().showMessage(f"Password changed for “{workspace_name}” only.", 5000)
                else:
                    self.statusBar().showMessage("Profile saved", 3500)
                if dialog.remember_failed:
                    self._show_message("Profile saved", "Windows could not update your saved sign-in. "
                                       "Enter your new password next time.", QMessageBox.Icon.Warning)
                return dialog.change_password.isChecked()
            return False
        finally:
            dialog.deleteLater()

    def _refresh_password_access(self):
        """! Retire previous login controls and revalidate workspace choices after a password change."""
        if self._choices_timer.isActive():
            # Hide other names immediately, even if the old poll is still reading the library.
            self._choices_job.deleteLater()
            self._choices_job = self._new_choices_job()
            self.show_workspace_choices([entry for entry in self._last_choices if entry[2]])
            self.workspace_menu._active_menu.clear()
            self._choices_job.start(self._read_choices)
        if getattr(self._signed_account, "separate_login", False):
            self._owner_mail_settings = None
            self._superuser = None
            action = self.workspace_menu.superuser_action
            if action is not None:
                action.setEnabled(False)
                self.workspace_menu.edit_menu.removeAction(action)
                self.workspace_menu.superuser_action = None
                action.deleteLater()

    def open_settings(self, *, email=False):
        """! Show workspace settings. Close the editor before a privileged transfer can replace this window."""
        if self._role != "admin":
            return
        tabs = []
        access = mail = None
        if self._superuser is not None and not getattr(self.repository, "is_remote", False):
            from .administration.access import WorkspaceAccessPane
            access = WorkspaceAccessPane()
            tabs.append(("Workspace access", access))
        if self.notifications is not None:
            from .notifications import NotificationSettingsPane
            mail = NotificationSettingsPane(
                self.notifications, self.snapshot, authorize=self._require_live_admin,
                open_owner_recovery=self._open_owner_recovery if self._owner_mail_settings else None,
            )
            tabs.append(("Email && notifications", mail))
        collaboration = self._connection_settings() if self._connection_settings is not None else None
        if collaboration is not None:
            tabs.append(("Collaboration", collaboration))

        def change_password():
            # A separate login may lose access to Superuser and the original mail relay.
            if self.open_profile(change_password=True, parent=dialog):
                dialog.reject()

        dialog = WorkspaceSettingsDialog(
            self.snapshot, self._dialog_dispatch(), parent=self, extra_tabs=tabs,
            change_password=change_password if self.avatar_button is not None else None,
        )
        if email and mail is not None:
            dialog.tabs.setCurrentWidget(mail)
        if access is not None:
            access.manage.clicked.connect(dialog.accept)
            if collaboration is not None:
                access.collaboration.clicked.connect(lambda: dialog.tabs.setCurrentWidget(collaboration))
            else:
                access.collaboration.hide()
        result = dialog.exec()
        dialog.deleteLater()
        self._refresh_connection()
        if access is not None and result == QDialog.DialogCode.Accepted and self._role == "admin":
            self._superuser(workspaces=True)

    def _open_owner_recovery(self):
        """! Configure the original sign-in's relay without switching the active workspace."""
        from .notifications import NotificationSettingsPane

        service, snapshot, authorize = self._owner_mail_settings()
        dialog = QDialog(self)
        dialog.setWindowTitle(f"Recovery email — {snapshot['workspace']['name']}")
        available = self.screen().availableGeometry()
        dialog.resize(min(660, available.width() - 32), min(570, available.height() - 64))
        column = QVBoxLayout(dialog)
        column.addWidget(NotificationSettingsPane(service, snapshot, authorize=authorize))
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dialog.reject)
        column.addWidget(close)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def _require_live_admin(self):
        account = getattr(self.repository, "account", None)
        if self._session_invalid or (account is not None and account.role != "admin"):
            raise WorkspaceError("Sign in as an administrator to change these settings.", status=403)
        if hasattr(self.repository, "authorize_mail_settings"):
            self.repository.authorize_mail_settings()

    def _run_command(self, text):
        if self._session_invalid:
            return "Sign in again to use the workspace console."
        try:
            result = parse_command(text, self.snapshot)
            if result.open_id:
                self.open_item(result.open_id)
                return "Opened item details."
            if result.action is None and result.delete_id is None:
                return result.output
            if not self._can_edit:
                if self._role == "view":
                    return "View only access allows browsing workspace data on screen."
                return "Viewer access allows reading workspace data."
            revision = self.snapshot["revision"]
            action = result.action
            if result.delete_id is not None:
                action = confirmed_delete(self, self.snapshot, result.delete_id)
                if action is None:
                    return "Deletion canceled."
            self.dispatch(action, revision)
            return "Workspace saved."
        except (ValueError, WorkspaceError) as error:
            return str(error)
