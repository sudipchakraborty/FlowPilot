"""! Local administration of accounts, workspace ownership and project transfers."""

import re
from html import escape

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFormLayout, QHBoxLayout, QHeaderView, QLayout, QLineEdit, QMessageBox,
    QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..background import BackgroundJob
from ..collaboration.accounts import ROLES
from ..collaboration.profile import MAX_DISPLAY_NAME
from ..controls import button, text_label
from ..core import WorkspaceError
from ..password_field import PasswordField
from .models import User


def _user_name(user: User):
    return f"{user.key.username} · {user.origin}"


def _wrappable(message):
    """! Permit line breaks inside long account names and addresses in read-only labels."""
    return re.sub(r"(\S{25})(?=\S)", r"\1" + "\u200b", message)


def _error(error):
    # Exceptions from the OS or mail subsystem can contain paths and credentials.
    return _wrappable(str(error)) if isinstance(error, WorkspaceError) else "Could not access the local library. Try again."


def _label(text="", role="muted"):
    label = text_label(_wrappable(text), role)
    label.setWordWrap(True)
    return label


def _action(title, callback, primary=False):
    control = button(title, primary=primary)
    control.setAutoDefault(False)
    control.clicked.connect(callback)
    return control


def _edit(name, length):
    field = QLineEdit()
    field.setAccessibleName(name)
    field.setMaxLength(length)
    return field


def _combo(name):
    field = QComboBox()
    field.setAccessibleName(name)
    field.setPlaceholderText(f"Choose {name.lower()}…")
    field.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    field.setMinimumContentsLength(12)
    return field


def _choices(field, choices, index=-1):
    """! Set a complete list before exposing any selection to dependent controls."""
    with QSignalBlocker(field):
        field.clear()
        for label, value in choices:
            field.addItem(label, value)
            field.setItemData(field.count() - 1, f"<span>{escape(label)}</span>", Qt.ToolTipRole)
        field.setCurrentIndex(index)


def _confirmed(parent, action, message):
    dialog = QMessageBox(parent)
    dialog.setWindowTitle(action)
    dialog.setTextFormat(Qt.TextFormat.PlainText)
    dialog.setText(_wrappable(message))
    cancel = dialog.addButton(QMessageBox.StandardButton.Cancel)
    confirm = dialog.addButton(action, QMessageBox.ButtonRole.AcceptRole)
    dialog.setDefaultButton(cancel)
    dialog.exec()
    return dialog.clickedButton() == confirm


class _AccountDialog(QDialog):
    """! Commit one add, edit or password reset against the selected identity."""

    def __init__(self, service, workspaces, user, parent, *, reset=False):
        super().__init__(parent)
        self._service = service
        self._user = user
        self._reset = reset
        creating = user is None
        self.setWindowTitle("Reset password" if reset else "Add user" if creating else "Edit user")
        self.resize(480, 1)
        layout = QVBoxLayout(self)
        layout.setSizeConstraints(QLayout.SizeConstraint.SetDefaultConstraint, QLayout.SizeConstraint.SetFixedSize)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        if reset:
            effect = ("You will need to sign in again." if user.is_superuser
                      else "Their active sessions will end.")
            layout.addWidget(_label(f"Set a new password for {_user_name(user)}. {effect}"))
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setSpacing(10)
        layout.addLayout(form)
        if not reset:
            self.origin = _combo("Original workspace")
            index = 0 if creating else next(i for i, w in enumerate(workspaces) if w.key == user.key.workspace)
            _choices(self.origin, ((w.name, w) for w in workspaces), index)
            self.origin.setEnabled(creating)
            self.username = _edit("Username", 80)
            self.username.setReadOnly(not creating)
            self.display_name = _edit("Display name", MAX_DISPLAY_NAME)
            self.display_name.setPlaceholderText("Optional")
            self.email = _edit("Recovery email", 254)
            self.email.setPlaceholderText("Optional")
            self.role = _combo("Workspace role")
            _choices(self.role, ((role.title(), role) for role in ROLES), ROLES.index("viewer"))
            if user:
                self.username.setText(user.key.username)
                self.display_name.setText(user.display_name)
                self.email.setText(user.email)
                self.role.setCurrentIndex(self.role.findData(user.role))
                self.role.setEnabled(not user.is_superuser and workspaces[index].owner != user.key)
                if not self.role.isEnabled():
                    self.role.setToolTip("Superusers and local workspace owners need the Admin role.")
            form.addRow("Original workspace", self.origin)
            form.addRow("Username", self.username)
            form.addRow("Display name", self.display_name)
            form.addRow("Recovery email", self.email)
            form.addRow("Workspace role", self.role)
        self._secrets = ()
        if creating or reset:
            self.password = PasswordField("New password")
            self.password.setPlaceholderText("10–256 characters")
            self.confirm = PasswordField("Confirm password")
            self._secrets = (self.password, self.confirm)
            form.addRow("New password", self.password)
            form.addRow("Confirm password", self.confirm)
        self.feedback = _label()
        self.feedback.setObjectName("errorText")
        self.feedback.hide()
        layout.addWidget(self.feedback)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(_action("Cancel", self.reject))
        self.submit = _action("Save changes" if user and not reset else self.windowTitle(), self._save, True)
        self.submit.setDefault(True)
        row.addWidget(self.submit)
        layout.addLayout(row)

    def _save(self):
        try:
            if self._secrets:
                if len(self.password.text()) < 10:
                    raise WorkspaceError("Use a password with 10–256 characters.")
                if self.password.text() != self.confirm.text():
                    raise WorkspaceError("The passwords do not match.")
            if self._reset:
                self._service.reset_password(self._user, self.password.text())
            else:
                profile = self.role.currentData(), self.display_name.text().strip(), self.email.text().strip()
                if self._user is None:
                    self._service.create_user(self.origin.currentData(), self.username.text().strip(),
                                              *profile, self.password.text())
                else:
                    self._service.update_user(self._user, *profile)
        except (WorkspaceError, OSError) as error:
            self.feedback.setText(_error(error))
            self.feedback.show()
            return
        self.accept()

    def done(self, result):
        """! Erase passwords and undo history on both acceptance and cancellation."""
        for field in self._secrets:
            field.setText("")
            field.mask()
        super().done(result)


class _Page(QWidget):
    """! Searchable, single-selection table with actions supplied by the host."""

    def __init__(self, name, headers, widths, selection_changed):
        super().__init__()
        self._changed = selection_changed
        self.layout_box = QVBoxLayout(self)
        self.layout_box.setContentsMargins(14, 14, 14, 14)
        self.layout_box.setSpacing(10)
        self.toolbar = QHBoxLayout()
        self.layout_box.addLayout(self.toolbar)
        self.search = _edit(f"Search {name.lower()}", 256)
        self.search.setPlaceholderText(self.search.accessibleName())
        self.search.setClearButtonEnabled(True)
        self.toolbar.addWidget(self.search, 1)
        self.table = QTreeWidget()
        self.table.setAccessibleName(name)
        self.table.setHeaderLabels(headers)
        self.table.setRootIsDecorated(False)
        self.table.setAlternatingRowColors(True)
        self.table.setUniformRowHeights(True)
        self.table.header().setStretchLastSection(False)
        self.table.header().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for column, width in widths.items():
            self.table.header().setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
            self.table.setColumnWidth(column, width)
        self.layout_box.addWidget(self.table, 1)
        self.empty = _label(f"No {name.lower()} match this selection.")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.layout_box.addWidget(self.empty, 1)
        self.search.textChanged.connect(self._filter)
        self.table.currentItemChanged.connect(selection_changed)

    @property
    def selected(self):
        item = self.table.currentItem()
        return item.data(0, Qt.UserRole) if item and not item.isHidden() else None

    def populate(self, rows):
        """! Bind each row to an immutable identity, never to a display name."""
        with QSignalBlocker(self.table):
            self.table.clear()
            for value, columns, extra in rows:
                row = QTreeWidgetItem(self.table, columns)
                row.setData(0, Qt.UserRole, value)
                row.setData(0, Qt.UserRole + 1, " ".join((*columns, extra)).casefold())
                for index, text in enumerate(columns):
                    row.setToolTip(index, f"<span>{escape(text)}</span>")
        self._filter()

    def _filter(self):
        query = self.search.text().strip().casefold()
        first = None
        with QSignalBlocker(self.table):
            for index in range(self.table.topLevelItemCount()):
                item = self.table.topLevelItem(index)
                item.setHidden(query not in item.data(0, Qt.UserRole + 1))
                if first is None and not item.isHidden():
                    first = item
            if self.selected is None:
                self.table.setCurrentItem(first)
        self.table.setVisible(first is not None)
        self.empty.setVisible(first is None)
        self._changed()


class SuperuserDialog(QDialog):
    """! Manage the entire local library through an authorized service.

    @param service Directory provider that revalidates permission on each operation.
    @param parent Window owning the currently authenticated local session.
    @note Check sign_in_required on return to end a session after its own password reset.
    """

    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.service = service
        self.sign_in_required = False
        self.job = BackgroundJob(self)
        self.job.finished.connect(self._project_moved)
        self.setWindowTitle("Superuser")
        self.resize(840, 550)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 12, 18, 12)
        outer.setSpacing(10)
        top = QHBoxLayout()
        top.addWidget(text_label("Library administration", "heading"))
        top.addStretch()
        self.refresh = _action("Refresh", self._reload)
        top.addWidget(self.refresh)
        outer.addLayout(top)
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs, 1)
        self._build_users()
        self._build_workspaces()
        self._build_projects()
        bottom = QHBoxLayout()
        self.feedback = _label()
        bottom.addWidget(self.feedback, 1)
        self.close_button = _action("Close", self.reject)
        bottom.addWidget(self.close_button)
        outer.addLayout(bottom)
        self._reload()

    def _build_users(self):
        headers = ["Username", "Display name", "Original workspace", "Role", "Owned"]
        self.users = _Page("Users", headers, {3: 105, 4: 76}, self._user_changed)
        self.tabs.addTab(self.users, "Users")
        self.add_user = _action("Add user…", lambda: self._account(create=True))
        self.users.toolbar.addWidget(self.add_user)
        self.users.table.itemDoubleClicked.connect(lambda: self._account())
        self.edit_user = _action("Edit user…", self._account, True)
        self.reset_password = _action("Reset password…", lambda: self._account(reset=True))
        self.delete_user = _action("Delete user…", self._delete)
        self.user_hint = _label()
        self.users.layout_box.addWidget(self.user_hint)
        buttons = QHBoxLayout()
        buttons.addWidget(self.edit_user)
        buttons.addWidget(self.reset_password)
        buttons.addStretch()
        buttons.addWidget(self.delete_user)
        self.users.layout_box.addLayout(buttons)

    def _build_workspaces(self):
        headers = ["Workspace", "Owner", "Owner’s original workspace", "Projects"]
        self.workspaces = _Page("Workspaces", headers, {3: 88}, self._workspace_changed)
        self.tabs.addTab(self.workspaces, "Workspaces")
        row = QHBoxLayout()
        row.addWidget(text_label("New owner"))
        self.new_owner = _combo("New owner")
        self.new_owner.currentIndexChanged.connect(self._enable_workspace)
        row.addWidget(self.new_owner, 1)
        self.move_workspace = _action("Transfer ownership…", self._transfer_workspace, True)
        row.addWidget(self.move_workspace)
        self.workspaces.layout_box.addLayout(row)

    def _build_projects(self):
        self.projects = _Page("Projects", ["Key", "Project", "Source workspace", "Items"],
                              {0: 94, 3: 75}, self._project_changed)
        self.tabs.addTab(self.projects, "Projects")
        self.source = _combo("Source workspace")
        self.source.currentIndexChanged.connect(self._projects)
        self.projects.toolbar.insertWidget(0, self.source, 1)
        self.recipient = _combo("Recipient")
        self.recipient.currentIndexChanged.connect(self._destinations)
        self.destination = _combo("Destination workspace")
        self.destination.setPlaceholderText("Choose destination…")
        self.destination.currentIndexChanged.connect(self._destination_changed)
        self.new_name = _edit("New workspace name", 80)
        self.new_name.setPlaceholderText("New workspace name")
        self.new_name.textChanged.connect(self._enable_project)
        self.move_project = _action("Move project…", self._transfer_project, True)
        details = QHBoxLayout()
        details.addWidget(text_label("Move to"))
        details.addWidget(self.recipient, 1)
        details.addWidget(self.destination, 1)
        self.projects.layout_box.addLayout(details)
        action = QHBoxLayout()
        action.addWidget(self.new_name, 1)
        action.addStretch()
        action.addWidget(self.move_project)
        self.projects.layout_box.addLayout(action)

    def _reload(self, message=""):
        try:
            self.data = self.service.directory()
        except (WorkspaceError, OSError) as error:
            self.tabs.setEnabled(False)
            self.feedback.setText(_error(error))
            return
        self.tabs.setEnabled(True)
        users = {u.key: u for u in self.data.users}
        self.users.populate(
            (u, [u.key.username, u.display_name or "—", u.origin,
                 "Superuser" if u.is_superuser else u.role.title(), str(u.owned)], u.email)
            for u in self.data.users
        )
        self.workspaces.populate(
            (w, [w.name, users[w.owner].key.username if w.owner in users else "Unassigned",
                 users[w.owner].origin if w.owner in users else "—", str(len(w.projects))], "")
            for w in self.data.workspaces
        )
        _choices(self.source, [("All source workspaces", None), *((w.name, w) for w in self.data.workspaces)], 0)
        _choices(self.recipient, ((_user_name(user), user) for user in self.data.users))
        self._projects()
        self.feedback.setText(_wrappable(message or "Changes apply to this local library."))

    def _user_changed(self):
        user = self.users.selected
        self.edit_user.setEnabled(user is not None)
        self.reset_password.setEnabled(user is not None)
        self.delete_user.setEnabled(bool(user and not user.is_superuser and not user.owned))
        hint = ""
        if user and user.is_superuser:
            hint = "You cannot delete your superuser account or change its role."
        elif user and user.owned:
            hint = "Transfer this user’s workspaces before deleting their account."
        elif user:
            hint = user.email or "No recovery email configured."
        self.user_hint.setText(_wrappable(hint))

    def _account(self, *, create=False, reset=False):
        user = None if create else self.users.selected
        if not create and user is None:
            return
        dialog = _AccountDialog(self.service, self.data.workspaces, user, self, reset=reset)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
        finally:
            dialog.deleteLater()
        if reset and user.is_superuser:
            self.sign_in_required = True
            self.accept()
        else:
            self._reload("Password reset." if reset else "User added." if create else "User updated.")

    def _delete(self):
        user = self.users.selected
        if user is None or user.owned or user.is_superuser:
            return
        if not _confirmed(self, "Delete user", f"Delete {_user_name(user)}?\n\n"
                          "Their sign-in will be removed and active sessions will end. "
                          "Existing projects will remain. This cannot be undone."):
            return
        try:
            self.service.delete_user(user)
        except (WorkspaceError, OSError) as error:
            self.feedback.setText(_error(error))
            return
        self._reload("User deleted.")

    def _workspace_changed(self):
        workspace = self.workspaces.selected
        _choices(self.new_owner, ((_user_name(u), u) for u in self.data.users if workspace and u.key != workspace.owner))
        self.new_owner.setEnabled(self.new_owner.count() > 0)
        self._enable_workspace()

    def _enable_workspace(self):
        self.move_workspace.setEnabled(self.new_owner.currentIndex() >= 0)

    def _transfer_workspace(self):
        workspace, user = self.workspaces.selected, self.new_owner.currentData()
        if not workspace or not user:
            return
        previous = ("The previous linked owner loses access. "
                    if workspace.owner and workspace.owner.workspace != workspace.key else "")
        message = (f"Transfer “{workspace.name}” to {_user_name(user)}?\n\n"
                   f"The new owner receives administrator rights. {previous}"
                   "Other local accounts keep their roles.")
        if not _confirmed(self, "Transfer ownership", message):
            return
        try:
            login = self.service.transfer_workspace(workspace, user)
        except (WorkspaceError, OSError) as error:
            self.feedback.setText(_error(error))
            return
        notice = "Workspace ownership transferred."
        if login != user.key.username:
            notice += (f" The new owner can sign in to “{workspace.name}” as {login} "
                       f"or switch from their original workspace “{user.origin}”.")
        self._reload(notice)

    def _projects(self):
        source = self.source.currentData()
        self.projects.populate(
            ((w, p), [p.key, p.title, w.name, str(p.count)], "")
            for w in self.data.workspaces if source is None or source.key == w.key for p in w.projects
        )

    def _project_changed(self):
        self.recipient.setCurrentIndex(-1)
        self.recipient.setEnabled(bool(self.projects.selected))
        self._destinations()

    def _destinations(self):
        user = self.recipient.currentData()
        choices = []
        if user and self.projects.selected:
            source, _ = self.projects.selected
            choices = [(w.name, w) for w in self.data.workspaces if w.key != source.key and w.owner == user.key]
            choices.append(("Create new workspace…", None))
        _choices(self.destination, choices)
        self.destination.setEnabled(bool(choices))
        self._destination_changed()

    def _destination_changed(self):
        self.new_name.clear()
        self.new_name.setVisible(self.destination.currentIndex() >= 0 and self.destination.currentData() is None)
        self._enable_project()

    def _enable_project(self):
        ready = self.destination.currentData() is not None or bool(self.new_name.text().strip())
        self.move_project.setEnabled(self.destination.currentIndex() >= 0 and ready)

    def _transfer_project(self):
        source, project = self.projects.selected
        user, target = self.recipient.currentData(), self.destination.currentData()
        name = self.new_name.text().strip()
        size = "1 item" if project.count == 1 else f"{project.count} items"
        destination = f"“{target.name}”" if target else f"new workspace “{name}”"
        message = (f"Move {project.key} · {project.title} ({size}) from “{source.name}” "
                   f"to {destination} for {_user_name(user)}?\n\n"
                   "The project, its children, comments and attachments will leave the source workspace. "
                   "Everyone in the destination can see these items and their assignee details.")
        if not _confirmed(self, "Move project", message):
            return
        self.setEnabled(False)
        self.feedback.setText("Moving project and attachments…")
        self.job.start(self.service.transfer_project, source, project, user, target, name)

    def _project_moved(self, count, error):
        self.setEnabled(True)
        if error:
            self.feedback.setText(_error(error))
        else:
            self._reload("Moved 1 item." if count == 1 else f"Moved {count} items.")

    def reject(self):
        """! Keep the transfer alive until both workspaces have been saved."""
        if not self.job.running:
            super().reject()
