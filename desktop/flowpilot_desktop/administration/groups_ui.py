"""! Native group membership and per-workspace permissions with host-supplied persistence."""

from html import escape

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView,
    QLineEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..controls import button, text_label
from ..core import WorkspaceError
from ..group_access import LEVELS, effective_permissions
from .access import _hint


def _table(title, headers):
    table = QTreeWidget()
    table.setAccessibleName(title)
    table.setHeaderLabels(headers)
    table.setRootIsDecorated(False)
    table.setAlternatingRowColors(True)
    table.setUniformRowHeights(True)
    table.header().setStretchLastSection(False)
    table.header().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    return table


def _row(table, columns):
    item = QTreeWidgetItem(table, columns)
    item.setSizeHint(0, QSize(0, max(28, table.fontMetrics().height() + 10)))
    for column, text in enumerate(columns):
        item.setToolTip(column, f"<span>{escape(text)}</span>")
    return item


def _search(title, table):
    """! Hide unmatched rows without losing checked identities or permission choices."""
    field = QLineEdit()
    field.setClearButtonEnabled(True)
    field.setAccessibleName(title)
    field.setPlaceholderText(title)

    def filter_rows(text):
        query = text.strip().casefold()
        for index in range(table.topLevelItemCount()):
            item = table.topLevelItem(index)
            item.setHidden(not any(query in item.text(c).casefold() for c in range(table.columnCount())))

    field.textChanged.connect(filter_rows)
    return field


class _Editor(QDialog):
    """! Shared form actions. Keep drafts intact when validation or a service write fails."""

    def __init__(self, title, parent):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(650, 480)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(18, 16, 18, 16)
        self.body.setSpacing(10)

    def actions(self, title, preview=None):
        self.feedback = _hint("")
        self.feedback.setObjectName("errorText")
        self.feedback.hide()
        self.body.addWidget(self.feedback)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        if preview:
            buttons.addButton(preview, QDialogButtonBox.ButtonRole.ActionRole)
        self.save = button(title, primary=True)
        buttons.addButton(self.save, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.body.addWidget(buttons)

    def show_error(self, error):
        self.feedback.setText(str(error) if isinstance(error, WorkspaceError) else "Could not access the local library.")
        self.feedback.show()


class GroupEditor(_Editor):
    """! Edit one group against its original snapshot, using identity keys rather than login names.

    @param group Existing group or None to create one.
    @param users Named library accounts, including their original workspaces.
    @param save Callback receiving the original group, new name and selected identities.
    @param assigned Number of workspaces already using this group.
    """

    def __init__(self, group, users, save, parent=None, *, assigned=0):
        super().__init__("Edit group" if group else "Create group", parent)
        self._original = group
        self._save = save
        self.result_group = None
        self.name = QLineEdit()
        self.name.setAccessibleName("Group name")
        self.name.setPlaceholderText("Group name")
        self.name.setMaxLength(80)
        if group:
            self.name.setText(group.name)
        self.body.addWidget(text_label("Group name", "strong"))
        self.body.addWidget(self.name)
        if assigned:
            scope = "1 workspace" if assigned == 1 else f"{assigned} workspaces"
            self.body.addWidget(_hint(f"Membership changes affect {scope}. Removed members may lose access immediately."))
        self.table = _table("Group members", ["Username", "Display name", "Original workspace"])
        row = QHBoxLayout()
        self.search = _search("Search by name or workspace", self.table)
        self.count = text_label("", "strong")
        row.addWidget(self.search, 1)
        row.addWidget(self.count)
        self.body.addLayout(row)
        self.body.addWidget(self.table, 1)
        self._rows = {}
        for user in users:
            member = _row(self.table, [user.key.username, user.display_name or "—", user.origin])
            checked = group and user.key in group.members
            member.setCheckState(0, Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
            self._rows[user.key] = member
        self.body.addWidget(_hint("Check the original workspace when usernames match. Filtering keeps your selections."))
        self.actions("Save changes" if group else "Create group")
        self.table.itemChanged.connect(self._changed)
        self.name.textChanged.connect(self._changed)
        self._changed()

    def _members(self):
        return {key for key, row in self._rows.items() if row.checkState(0) == Qt.CheckState.Checked}

    def _changed(self):
        members = self._members()
        name = self.name.text().strip()
        self.count.setText(f"{len(members)} selected")
        original = self._original
        self.save.setEnabled(bool(name) and (not original or name != original.name or members != original.members))
        self.feedback.hide()

    def accept(self):
        """! Commit only once the service has validated the original membership."""
        if not self.save.isEnabled():
            return
        try:
            self.result_group = self._save(self._original, self.name.text().strip(), self._members())
        except (OSError, WorkspaceError) as error:
            self.show_error(error)
            return
        super().accept()


class _Preview(QDialog):
    """! Show effective workspace logins, including aliases and protected administrators."""

    def __init__(self, rows, parent):
        super().__init__(parent)
        self.setWindowTitle("Preview access")
        self.resize(690, 420)
        layout = QVBoxLayout(self)
        self.table = _table("Effective access", ["Workspace login", "Original user", "Original workspace", "Permission"])
        layout.addWidget(_search("Search logins, workspaces or permissions", self.table))
        layout.addWidget(self.table, 1)
        for row in sorted(rows, key=lambda values: values[0].casefold()):
            _row(self.table, row)
        layout.addWidget(_hint("If usernames match, a member may need a suffix such as .2 to sign in here. "
                               "Use this workspace’s password if the member has a separate sign-in."))
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        layout.addWidget(close)


class GroupAccessDialog(_Editor):
    """! Choose group-only permissions for one workspace and preview the proposed result.

    @param workspace Selected library workspace.
    @param directory Snapshot of groups and people shown to this administrator.
    @param policy Original permission snapshot for stale-write detection.
    @param logins Service callback resolving identities and aliases for proposed grants.
    @param save Service callback accepting the original policy and new grants.
    @param confirm Prompt callback for restoring individual access or allowing only owners.
    """

    def __init__(self, workspace, directory, policy, logins, save, confirm, parent=None):
        super().__init__("Group access", parent)
        self.resize(660, 500)
        self._workspace = workspace
        self._directory = directory
        self._policy = policy
        self._logins = logins
        self._save = save
        self._confirm = confirm
        self._original = dict(policy.grants)
        heading = text_label(workspace.name, "strong")
        heading.setWordWrap(True)
        heading.setMinimumWidth(0)
        self.body.addWidget(heading)
        self.restricted = QCheckBox("Restrict this workspace to selected groups")
        self.restricted.setChecked(bool(self._original))
        self.body.addWidget(self.restricted)
        self.hint = _hint("")
        self.body.addWidget(self.hint)
        self.table = _table("Group permissions", ["Group", "Members", "Permission"])
        for column, width in ((1, 100), (2, 158)):
            self.table.header().setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
            self.table.setColumnWidth(column, width)
        self.search = _search("Search groups", self.table)
        self.body.addWidget(self.search)
        self.body.addWidget(self.table, 1)
        self.levels = {}
        for group in directory.groups:
            item = _row(self.table, [group.name, str(len(group.members))])
            choice = QComboBox()
            choice.setAccessibleName(f"Permission for {group.name}")
            for level in ("", *LEVELS):
                choice.addItem(level.title() or "No grant", level)
            choice.setCurrentIndex(choice.findData(self._original.get(group.id, "")))
            cell = QWidget()
            layout = QHBoxLayout(cell)
            layout.setContentsMargins(2, 3, 6, 3)
            layout.addWidget(choice)
            self.table.setItemWidget(item, 2, cell)
            item.setSizeHint(0, QSize(0, cell.sizeHint().height()))
            self.levels[group.id] = choice
            choice.currentIndexChanged.connect(self._changed)
        self.body.addWidget(_hint("View shows the workspace on screen. Read adds document access and exports. "
                                  "Write also allows edits. The highest permission applies."))
        self.preview = button("Preview access…")
        self.preview.setAutoDefault(False)
        self.preview.clicked.connect(self._preview)
        self.actions("Save access", self.preview)
        self.restricted.toggled.connect(self._changed)
        self._changed()

    def _grants(self):
        if not self.restricted.isChecked():
            return {}
        return {key: field.currentData() for key, field in self.levels.items() if field.currentData()}

    def _changed(self):
        grants = self._grants()
        restricted = self.restricted.isChecked()
        self.table.setEnabled(restricted)
        self.search.setEnabled(restricted)
        self.save.setEnabled(grants != self._original and (not restricted or bool(grants)))
        self.preview.setEnabled(bool(grants))
        self.feedback.hide()
        if restricted:
            protect = ("The owner keeps Admin access." if self._workspace.key else
                       "The owner and library superuser keep Admin access.")
            if self._original.keys() - self.levels.keys():
                self.hint.setText("A group is missing. Saving removes missing grants. Choose a replacement group "
                                  "or turn off the restriction to restore individual access. " + protect)
            else:
                self.hint.setText("Choose at least one group. Individual roles are suspended. "
                                  "Blocked local users stay blocked. " + protect)
        elif self._original:
            self.hint.setText("Saving will restore individual roles and remove this workspace’s group permissions.")
        else:
            self.hint.setText("Individual account permissions apply. Turn on the restriction to choose groups.")

    def _rows(self, grants):
        levels = effective_permissions(self._directory.groups, grants)
        users = {user.key: user for user in self._directory.users}
        rows = []
        for identity, login in self._logins(self._workspace, grants).items():
            user = users.get(identity)
            protected = identity == self._workspace.owner or (user and user.is_superuser and not self._workspace.key)
            if not user or (not protected and identity not in levels):
                raise WorkspaceError("The directory changed. Refresh and try again.")
            level = "Admin" if protected else levels[identity].title()
            rows.append([login, identity.username, user.origin, level])
        return rows

    def _preview(self):
        try:
            dialog = _Preview(self._rows(self._grants()), self)
        except (WorkspaceError, OSError) as error:
            self.show_error(error)
            return
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def accept(self):
        """! Confirm broad access changes and avoid accidental owner-only restrictions."""
        if not self.save.isEnabled():
            return
        grants = self._grants()
        try:
            if not grants:
                if not self._confirm(self, "Restore individual access",
                                     "Remove all group permissions for this workspace? "
                                     "Previously allowed individual accounts will regain their assigned roles."):
                    return
            elif not any(row[3] != "Admin" for row in self._rows(grants)):
                if not self._confirm(self, "Restrict access",
                                     "No other members qualify. Only the required administrators will have access."):
                    return
            self._save(self._workspace, self._policy, grants)
        except (WorkspaceError, OSError) as error:
            self.show_error(error)
            return
        super().accept()
