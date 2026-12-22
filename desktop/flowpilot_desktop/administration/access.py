"""! Workspace access controls with explicit, host-supplied authorization and storage."""

from html import escape

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHeaderView, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..controls import button, text_label
from ..core import WorkspaceError


def _hint(text):
    label = text_label(text, "muted")
    label.setWordWrap(True)
    return label


class WorkspaceAccessPane(QWidget):
    """! Entry point for library administration, without reading account data before unlock.

    @param parent Optional settings host. Connect the buttons to its navigation actions.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(10)
        layout.addWidget(text_label("All workspaces in this library", "strong"))
        layout.addWidget(_hint("Confirm your password to manage groups, grant View, Read or Write access, "
                               "or transfer ownership. Save any changes before leaving settings."))
        self.manage = button("Manage access and ownership…", primary=True)
        self.manage.setAutoDefault(False)
        layout.addWidget(self.manage, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addSpacing(14)
        layout.addWidget(text_label("Accounts in this workspace", "strong"))
        layout.addWidget(_hint("Use Collaboration to add local accounts and choose their individual roles. "
                               "Group-only workspaces use the permissions set under Group access."))
        self.collaboration = button("Open Collaboration")
        self.collaboration.setAutoDefault(False)
        layout.addWidget(self.collaboration, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addStretch()


class WorkspacePermissionsDialog(QDialog):
    """! Choose allowed accounts for one workspace, preserving protected logins.

    @param name Workspace label for display only.
    @param permissions Immutable rows for this selection, including disabled accounts.
    @param save Callable that rechecks authority and commits the selected login names.
    @param parent Owning administration window.
    @param restricted Group membership is also required for ordinary accounts.
    """

    def __init__(self, name, permissions, save, parent=None, *, restricted=False):
        super().__init__(parent)
        self._save = save
        self._original = {row.login for row in permissions if row.enabled}
        self.setWindowTitle("Manage access")
        self.resize(540, 420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        title = text_label(name, "strong")
        title.setWordWrap(True)
        title.setMinimumWidth(0)
        layout.addWidget(title)
        layout.addWidget(_hint(
            "Groups only. Checking an account allows group membership to take effect. "
            "Unchecking it blocks access. The stored role applies again if group restrictions are removed."
            if restricted else
            "Only checked accounts can see and open this workspace. Required accounts "
            "include the owner and, where listed, the library superuser."
        ))
        self.table = QTreeWidget()
        self.table.setAccessibleName("Permitted accounts")
        self.table.setRootIsDecorated(False)
        self.table.setAlternatingRowColors(True)
        self.table.setUniformRowHeights(True)
        self.table.setHeaderLabels(["Username", "Stored role" if restricted else "Role", "Access"])
        self._allowed = "By group" if restricted else "Allowed"
        self.table.header().setStretchLastSection(False)
        self.table.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        height = max(28, self.table.fontMetrics().height() + 10)
        for row in permissions:
            item = QTreeWidgetItem(self.table, [row.login, row.role.title()])
            item.setToolTip(0, f"<span>{escape(row.login)}</span>")
            item.setSizeHint(0, QSize(0, height))
            item.setCheckState(0, Qt.CheckState.Checked if row.enabled else Qt.CheckState.Unchecked)
            if row.protected:
                item.setFlags(item.flags() & ~(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled))
                item.setText(2, "Required")
            else:
                item.setText(2, self._allowed if row.enabled else "Blocked")
        self.table.itemChanged.connect(self._changed)
        layout.addWidget(self.table, 1)
        layout.addWidget(_hint("Use Group access → Preview access to see all permitted logins."
                               if restricted else
                               "Add accounts in Workspace settings → Collaboration for this workspace."))
        self.feedback = _hint("")
        self.feedback.setObjectName("errorText")
        self.feedback.hide()
        layout.addWidget(self.feedback)
        controls = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.save = button("Save access", primary=True)
        self.save.setEnabled(False)
        controls.addButton(self.save, QDialogButtonBox.ButtonRole.AcceptRole)
        controls.accepted.connect(self.accept)
        controls.rejected.connect(self.reject)
        layout.addWidget(controls)

    def _enabled(self):
        items = (self.table.topLevelItem(i) for i in range(self.table.topLevelItemCount()))
        return {item.text(0) for item in items if item.checkState(0) == Qt.CheckState.Checked}

    def _changed(self, item, column):
        if column == 0:
            item.setText(2, self._allowed if item.checkState(0) == Qt.CheckState.Checked else "Blocked")
            self.save.setEnabled(self._enabled() != self._original)

    def accept(self):
        """! Keep the selection visible on failure. Never display raw OS errors."""
        try:
            self._save(self._enabled())
        except (OSError, WorkspaceError) as error:
            self.feedback.setText(str(error) if isinstance(error, WorkspaceError) else "Could not save access.")
            self.feedback.show()
            return
        super().accept()
