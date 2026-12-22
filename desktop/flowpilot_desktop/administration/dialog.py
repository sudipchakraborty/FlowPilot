"""! Local administration of accounts, workspace ownership and project transfers."""

import re
from html import escape

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QHeaderView, QLayout, QLineEdit, QMessageBox,
    QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..background import BackgroundJob
from ..collaboration.accounts import ROLES
from ..collaboration.profile import MAX_DISPLAY_NAME
from ..controls import button, text_label
from ..core import WorkspaceError
from ..password_field import PasswordField
from .access import WorkspacePermissionsDialog
from .groups_ui import GroupAccessDialog, GroupEditor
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


def _confirmation(parent, action, message):
    """! Build a plain-text confirmation with cancellation as the safe default."""
    dialog = QMessageBox(parent)
    dialog.setWindowTitle(action)
    dialog.setTextFormat(Qt.TextFormat.PlainText)
    dialog.setText(_wrappable(message))
    cancel = dialog.addButton(QMessageBox.StandardButton.Cancel)
    confirm = dialog.addButton(action, QMessageBox.ButtonRole.AcceptRole)
    dialog.setDefaultButton(cancel)
    return dialog, confirm


def _confirmed(parent, action, message):
    dialog, confirm = _confirmation(parent, action, message)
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
            layout.addWidget(_label(f"Set a new password for {user.key.username} in {user.origin} only. "
                                    f"Other workspace passwords will stay the same. {effect}"))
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

    def select(self, matches):
        """! Keep a visible row selected by stable identity after a data refresh."""
        for index in range(self.table.topLevelItemCount()):
            item = self.table.topLevelItem(index)
            if not item.isHidden() and matches(item.data(0, Qt.UserRole)):
                self.table.setCurrentItem(item)
                break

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
    @param workspaces Open on the Workspaces tab when launched from Workspace settings.
    @note Check sign_in_required on return to end a session after its own password reset.
    """

    def __init__(self, service, parent=None, *, workspaces=False):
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
        self._build_groups()
        if workspaces:
            self.tabs.setCurrentWidget(self.workspaces)
            self.workspaces.search.setFocus()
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
        headers = ["Workspace", "Owner", "Owner’s workspace", "Projects", "Access"]
        self.workspaces = _Page("Workspaces", headers, {3: 88, 4: 135}, self._workspace_changed)
        self.tabs.addTab(self.workspaces, "Workspaces")
        self.manage_access = _action("Manage access…", self._manage_access)
        self.manage_access.setToolTip("Allow or block individual workspace accounts")
        self.workspaces.toolbar.addWidget(self.manage_access)
        self.group_access = _action("Group access…", self._group_access, True)
        self.workspaces.toolbar.addWidget(self.group_access)
        self.owner_hint = _label("Add another account on the Users tab to transfer ownership.")
        self.workspaces.layout_box.addWidget(self.owner_hint)
        row = QHBoxLayout()
        row.addWidget(text_label("New owner"))
        self.new_owner = _combo("New owner")
        self.new_owner.currentIndexChanged.connect(self._enable_workspace)
        row.addWidget(self.new_owner, 1)
        self.move_workspace = _action("Transfer ownership…", self._transfer_workspace)
        row.addWidget(self.move_workspace)
        self.workspaces.layout_box.addLayout(row)

    def _build_groups(self):
        self.groups = _Page("Groups", ["Group", "Members", "Workspace permissions"], {1: 100}, self._group_changed)
        self.tabs.addTab(self.groups, "Groups")
        self.add_group = _action("Create group…", lambda: self._edit_group(create=True), True)
        self.groups.toolbar.addWidget(self.add_group)
        self.groups.table.itemDoubleClicked.connect(lambda: self._edit_group())
        self.group_hint = _label()
        self.groups.layout_box.addWidget(self.group_hint)
        actions = QHBoxLayout()
        self.edit_group = _action("Edit group…", self._edit_group)
        self.delete_group = _action("Delete group…", self._delete_group)
        actions.addWidget(self.edit_group)
        actions.addStretch()
        actions.addWidget(self.delete_group)
        self.groups.layout_box.addLayout(actions)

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
        self._assignments = {group.id: [] for group in self.data.groups}
        for workspace in self.data.workspaces:
            for group_id, level in workspace.group_grants:
                if group_id in self._assignments:
                    self._assignments[group_id].append(f"{workspace.name} · {level.title()}")
        selected_group = self.groups.selected
        self.groups.empty.setText("No groups match this search." if self.data.groups else
                                  "Create a group to manage several users together.")
        self.groups.populate(
            (g, [g.name, str(len(g.members)), ", ".join(self._assignments[g.id]) or "Unassigned"],
             " ".join(_user_name(users[member]) for member in g.members if member in users))
            for g in self.data.groups
        )
        if selected_group:
            self.groups.select(lambda group: group.id == selected_group.id)
        self.users.populate(
            (u, [u.key.username, u.display_name or "—", u.origin,
                 "Superuser" if u.is_superuser else u.role.title(), str(u.owned)], u.email)
            for u in self.data.users
        )
        selection = self.workspaces.selected
        self.workspaces.populate(
            (w, [w.name, users[w.owner].key.username if w.owner in users else "Unassigned",
                 users[w.owner].origin if w.owner in users else "—", str(len(w.projects)),
                 f"Groups only ({len(w.group_grants)})" if w.group_grants else "Individual"], "")
            for w in self.data.workspaces
        )
        if selection:
            self.workspaces.select(lambda workspace: workspace.key == selection.key)
        _choices(self.source, [("All source workspaces", None), *((w.name, w) for w in self.data.workspaces)], 0)
        _choices(self.recipient, ((_user_name(user), user) for user in self.data.users))
        self._projects()
        self.feedback.setText(_wrappable(message or "Changes apply to this local library."))

    def _user_changed(self):
        user = self.users.selected
        grouped = user and any(user.key in group.members for group in self.data.groups)
        self.edit_user.setEnabled(user is not None)
        self.reset_password.setEnabled(user is not None)
        self.delete_user.setEnabled(bool(user and not user.is_superuser and not user.owned and not grouped))
        hint = ""
        if user and user.is_superuser:
            hint = "You cannot delete your superuser account or change its role."
        elif user and user.owned:
            hint = "Transfer this user’s workspaces before deleting their account."
        elif grouped:
            hint = "Remove this user from their groups before deleting their account."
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
        self.manage_access.setEnabled(workspace is not None)
        self.group_access.setEnabled(workspace is not None)
        _choices(self.new_owner, ((_user_name(u), u) for u in self.data.users if workspace and u.key != workspace.owner))
        self.new_owner.setEnabled(self.new_owner.count() > 0)
        self.owner_hint.setVisible(workspace is not None and not self.new_owner.count())
        self._enable_workspace()

    def _enable_workspace(self):
        self.move_workspace.setEnabled(self.new_owner.currentIndex() >= 0)

    def _manage_access(self):
        """! Send only the selected workspace, original permission rows and new allowlist."""
        workspace = self.workspaces.selected
        if workspace is None:
            return
        try:
            original = self.service.permissions(workspace)
        except (WorkspaceError, OSError) as error:
            self.feedback.setText(_error(error))
            return

        def save(enabled):
            self.service.set_permissions(workspace, original, enabled)

        dialog = WorkspacePermissionsDialog(_wrappable(workspace.name), original, save, self,
                                            restricted=bool(workspace.group_grants))
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.feedback.setText(_wrappable(f"Access saved for “{workspace.name}”."))
        finally:
            dialog.deleteLater()

    def _group_changed(self):
        group = self.groups.selected
        assigned = bool(group and self._assignments[group.id])
        self.edit_group.setEnabled(group is not None)
        self.delete_group.setEnabled(bool(group) and not assigned)
        self.group_hint.setText("Remove this group from its workspaces before deleting it." if assigned else
                                "Use Workspaces → Group access to assign this group to a workspace.")

    def _edit_group(self, *, create=False):
        group = None if create else self.groups.selected
        if not create and group is None:
            return
        dialog = GroupEditor(group, self.data.users, self.service.save_group, self,
                             assigned=len(self._assignments[group.id]) if group else 0)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            saved = dialog.result_group
        finally:
            dialog.deleteLater()
        self.groups.search.clear()
        self._reload("Group created. Choose Workspaces → Group access to assign permissions." if create else
                     "Group saved. Its permissions apply across all assigned workspaces.")
        self.groups.select(lambda entry: entry.id == saved.id)

    def _delete_group(self):
        group = self.groups.selected
        if not group or self._assignments[group.id]:
            return
        if not _confirmed(self, "Delete group", f"Delete “{group.name}” and its membership list? "
                          "User accounts and workspaces will remain. This cannot be undone."):
            return
        try:
            self.service.delete_group(group)
        except (OSError, WorkspaceError) as error:
            self.feedback.setText(_error(error))
            return
        self._reload("Group deleted.")

    def _group_access(self):
        """! Check the selection before opening, then submit the original snapshot on save."""
        workspace = self.workspaces.selected
        if workspace is None:
            return
        if not self.data.groups and not workspace.group_grants:
            self.tabs.setCurrentWidget(self.groups)
            self.add_group.setFocus()
            self.feedback.setText("Create a group first. Your workspace selection will be kept.")
            return
        try:
            policy = self.service.group_policy(workspace)
            if policy.grants != workspace.group_grants or self.service.groups() != self.data.groups:
                raise WorkspaceError("Group access changed. Refresh and try again.")
        except (OSError, WorkspaceError) as error:
            self.feedback.setText(_error(error))
            return

        def preview(target, grants):
            rows = self.service.group_logins(target, grants)
            if self.service.group_policy(target) != policy:
                raise WorkspaceError("Group access changed. Refresh and try again.")
            return rows

        dialog = GroupAccessDialog(workspace, self.data, policy, preview,
                                   self.service.set_group_policy, _confirmed, self)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self._reload(_wrappable(f"Access saved for “{workspace.name}”."))
        finally:
            dialog.deleteLater()

    def _transfer_workspace(self):
        workspace, user = self.workspaces.selected, self.new_owner.currentData()
        if not workspace or not user:
            return
        previous = next((account for account in self.data.users if account.key == workspace.owner), None)
        linked = workspace.owner and workspace.owner.workspace != workspace.key
        effect = ""
        if linked and workspace.group_grants:
            effect = "The previous owner loses administrator rights but keeps any group permissions. "
        elif linked:
            effect = "The previous linked owner loses access. "
        elif previous and previous.is_superuser:
            effect = "The library superuser keeps access. "
        elif previous:
            effect = f"The previous owner is {previous.key.username}. "
        message = (f"Transfer “{workspace.name}” to {_user_name(user)}?\n\n"
                   f"The new owner receives administrator rights. {effect}"
                   "Other accounts keep their existing permissions.")
        prompt, confirm = _confirmation(self, "Transfer ownership", message)
        if previous and not linked and not previous.is_superuser:
            revoke = QCheckBox("Remove the previous owner’s access")
            revoke.setChecked(True)
            prompt.setCheckBox(revoke)
        prompt.exec()
        if prompt.clickedButton() != confirm:
            return
        try:
            if prompt.checkBox() and prompt.checkBox().isChecked():
                login = self.service.transfer_workspace(workspace, user, revoke_previous=True)
            else:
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
