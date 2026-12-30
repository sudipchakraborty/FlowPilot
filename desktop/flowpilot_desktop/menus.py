"""Desktop menus backed by commands supplied by the host window."""

from PySide6.QtCore import Signal
from PySide6.QtGui import QAction, QActionGroup, QKeySequence
from PySide6.QtWidgets import QMenu, QMenuBar


class WorkspaceMenuBar(QMenuBar):
    """! List workspace commands and expose view and theme choices as signals.

    @param commands Callbacks for the actions in the File, Edit, View, Help, and Support menus.
    @param views Pairs of stable view names and display labels.
    @param themes Mapping of stable theme names to display labels.
    """

    view_selected = Signal(str)
    theme_selected = Signal(str)

    def __init__(self, commands, views, themes, parent=None):
        super().__init__(parent)
        file_menu = self._add_menu("&File")
        self._new_item = self._add_action(file_menu, "New item", commands["new_item"], "Ctrl+N")
        self.create_project_action = self._add_action(file_menu, "Create project", commands["new_project"], "Ctrl+Shift+N")
        file_menu.addSeparator()
        self.create_workspace_action = None
        self.switch_workspace_action = None
        if "create_workspace" in commands:
            self.create_workspace_action = self._add_action(file_menu, "Create workspace…", commands["create_workspace"])
        if "switch" in commands:
            self.switch_workspace_action = self._add_action(file_menu, "Switch workspace…", commands["switch"])
        if "workspace_choices" in commands:
            self._active_menu = QMenu("Make active", file_menu)
            self._active_action = file_menu.addMenu(self._active_menu)
            self._active_menu.aboutToShow.connect(lambda: self._workspace_choices(self._active_menu, commands))
        if self.create_workspace_action or self.switch_workspace_action:
            file_menu.addSeparator()
        self.import_workspace_action = None
        if "export_workspace" in commands and "import_workspace" in commands:
            self._export = self._add_action(file_menu, "Export workspace…", commands["export_workspace"])
            self._export.setStatusTip("Save the signed-in workspace. Switch workspace to choose another one.")
            self.import_workspace_action = self._add_action(file_menu, "Import workspace…", commands["import_workspace"])
            self.import_workspace_action.setStatusTip("Open a package or JSON export as a new local workspace")
            self._import = self._add_action(file_menu, "Replace active from JSON…", commands["import"])
            self._import.setStatusTip("Save a recovery copy, then replace the active workspace data and display settings")
        else:
            self._export = self._add_action(file_menu, "Export…", commands["export"])
            self._import = self._add_action(file_menu, "Import…", commands["import"])
        file_menu.addSeparator()
        if "sign_out" in commands:
            self._add_action(file_menu, "Sign out", commands["sign_out"])
        self._add_action(file_menu, "Exit", commands["exit"], "Ctrl+Q")

        self.edit_menu = edit_menu = self._add_menu("&Edit")
        self._edit_project = self._add_action(edit_menu, "Edit project", commands["edit_project"])
        self._search = self._add_action(edit_menu, "Search workspace", commands["search"], "Ctrl+K")
        self._mailing_list = self._add_action(edit_menu, "Mailing List…", commands["mailing_list"])
        self._settings = self._add_action(edit_menu, "Workspace settings", commands["settings"])
        self.superuser_action = None
        if "superuser" in commands:
            edit_menu.addSeparator()
            self.superuser_action = self._add_action(edit_menu, "Superuser…", commands["superuser"])

        view_menu = self._add_menu("&View")
        self._views = self._add_choices(view_menu, views, self.view_selected)
        view_menu.addSeparator()
        self._add_action(view_menu, "All work", commands["home"])
        self._add_action(view_menu, "Reload workspace", commands["reload"], "Ctrl+R")
        if "sidebar" in commands:
            self._add_action(view_menu, "Toggle sidebar", commands["sidebar"], "Ctrl+\\")
        if "console" in commands:
            self._add_action(view_menu, "Command console", commands["console"], "Ctrl+J")

        self._add_action(self, "&Help", commands["help"], "F1")
        # The Help window presents these actions alongside the updater's command.
        self.help_menu = help_menu = QMenu("Help", self)
        self._workspace_info = self._add_action(help_menu, "Workspace information", commands["workspace_info"])
        self._add_action(help_menu, "About FlowPilot", commands["about"])

        self._support = self._add_action(self, "&Support", commands["support"])

        theme_menu = self._add_menu("&Theme")
        self._themes = self._add_choices(theme_menu, themes.items(), self.theme_selected)

    def _add_menu(self, title):
        menu = QMenu(title, self)
        self.addMenu(menu)
        return menu

    def _workspace_choices(self, menu, commands):
        """! Refresh names and the check mark when the local workspace list opens."""
        menu.clear()
        for key, name, current in commands["workspace_choices"]():
            action = self._add_action(menu, name.replace("&", "&&"),
                                      lambda _checked=False, target=key: commands["make_active"](target))
            action.setCheckable(current)
            action.setChecked(current)
            action.setEnabled(not current)

    @staticmethod
    def _add_action(menu, title, callback, shortcut=None):
        action = QAction(title, menu)
        if shortcut is not None:
            action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(callback)
        menu.addAction(action)
        return action

    def _add_choices(self, menu, choices, signal):
        group = QActionGroup(menu)
        actions = {}
        for name, label in choices:
            action = self._add_action(menu, label, lambda _checked=False, key=name: signal.emit(key))
            action.setCheckable(True)
            group.addAction(action)
            actions[name] = action
        return actions

    def update_selection(self, view, theme, *, project_selected, can_edit=True, can_admin=True, can_import=True,
                         can_read=True, can_export=True):
        """! Sync menu checks and project commands with the visible workspace."""
        self._views[view].setChecked(True)
        self._themes[theme].setChecked(True)
        self._edit_project.setEnabled(project_selected and can_read)
        self._search.setEnabled(can_read)
        self._mailing_list.setEnabled(can_read)
        for key in ("progress", "pending", "documents"):
            if key in self._views:
                self._views[key].setVisible(project_selected and can_read)
        self._support.setEnabled(can_read)
        self._workspace_info.setEnabled(can_read)
        if hasattr(self, "_active_action"):
            self._active_action.setEnabled(can_read)
            if not can_read:
                self._active_menu.clear()
        self._export.setEnabled(can_read and can_export)
        self._new_item.setEnabled(can_edit)
        self.create_project_action.setEnabled(can_edit)
        if self.create_workspace_action is not None:
            self.create_workspace_action.setEnabled(can_read)
        self._settings.setEnabled(can_admin)
        if self.superuser_action is not None:
            self.superuser_action.setEnabled(can_admin and can_read)
        self._import.setEnabled(can_import)
        if self.import_workspace_action is not None:
            self.import_workspace_action.setEnabled(can_import)
