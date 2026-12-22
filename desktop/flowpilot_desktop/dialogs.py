"""Workspace search and configuration dialogs."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QColorDialog, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLineEdit,
    QListWidget, QListWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from .controls import button, text_label
from .core import WorkspaceError
from .core.schema import MEMBER_DETAIL_FIELDS
from .selectors import parent_path, search_items


class SearchDialog(QDialog):
    """Find work across the workspace and return an item ID on acceptance."""

    def __init__(self, items, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Search workspace")
        self.resize(555, 390)
        self.selected_id = None
        self._items = items
        self._by_id = {entry["id"]: entry for entry in items}
        layout = QVBoxLayout(self)
        self.query = QLineEdit()
        self.query.setPlaceholderText("Search by name, key, or description")
        self.query.setAccessibleName("Search work items")
        self.query.textChanged.connect(self._update_results)
        self.query.returnPressed.connect(self._open_selected)
        layout.addWidget(self.query)
        self.message = text_label("Enter a name or key to find a work item.", "muted")
        layout.addWidget(self.message)
        self.results = QListWidget()
        self.results.setAccessibleName("Matching work items")
        self.results.itemActivated.connect(self._open_selected)
        layout.addWidget(self.results)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        self.open_button = button("Open item", primary=True)
        self.open_button.setEnabled(False)
        self.open_button.clicked.connect(self._open_selected)
        buttons.addButton(self.open_button, QDialogButtonBox.ButtonRole.ActionRole)
        layout.addWidget(buttons)
        self.query.setFocus()

    def _update_results(self, query):
        self.results.clear()
        matches = search_items(self._items, query)
        if query.strip():
            self.message.setText(f"{len(matches)} {'match' if len(matches) == 1 else 'matches'}")
        else:
            self.message.setText("Enter a name or key to find a work item.")
        for item in matches:
            location = parent_path(item, self._by_id) or item["kind"].capitalize()
            entry = QListWidgetItem(f"{item['key']}  {item['title']}   ·   {location}", self.results)
            entry.setData(Qt.ItemDataRole.UserRole, item["id"])
            entry.setToolTip(location)
        if matches:
            self.results.setCurrentRow(0)
        self.open_button.setEnabled(bool(matches))

    def _open_selected(self):
        entry = self.results.currentItem()
        if entry is not None:
            self.selected_id = entry.data(Qt.ItemDataRole.UserRole)
            self.accept()


class _LookupEditor(QDialog):
    """! Edit a lookup entry with optional additional text fields.

    @param extra_fields Ordered field keys, labels, and maximum lengths.
    """

    def __init__(self, label, entry, accept_changes, parent=None, *, extra_fields=()):
        super().__init__(parent)
        self.setWindowTitle(f"{'Edit' if entry else 'Add'} {label}")
        self.setMinimumWidth(350)
        self.accept_changes = accept_changes
        form = QFormLayout(self)
        self.name = QLineEdit(entry["name"] if entry else "")
        self.name.setMaxLength(100)
        form.addRow("Name", self.name)
        self.color = QLineEdit(entry["color"] if entry else "#6057E8")
        self.color.setMaxLength(7)
        color_row = QHBoxLayout()
        color_row.addWidget(self.color, 1)
        picker = button("Choose color")
        picker.clicked.connect(self._choose_color)
        color_row.addWidget(picker)
        form.addRow("Color", color_row)
        self.extra_inputs = {}
        for key, caption, length in extra_fields:
            field = QLineEdit(entry.get(key, "") if entry else "")
            field.setMaxLength(length)
            field.setAccessibleName(caption)
            self.extra_inputs[key] = field
            form.addRow(caption, field)
        self.message = text_label(role="muted")
        self.message.setWordWrap(True)
        form.addRow(self.message)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Save)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.name.setFocus()

    def _choose_color(self):
        original = QColor(self.color.text())
        selected = QColorDialog.getColor(original, self, "Choose a color")
        if selected.isValid():
            self.color.setText(selected.name().upper())

    def _save(self):
        values = {"name": self.name.text(), "color": self.color.text()}
        values.update({key: field.text() for key, field in self.extra_inputs.items()})
        try:
            self.accept_changes(values)
        except (ValueError, WorkspaceError) as error:
            self.message.setText(str(error))
            return
        self.accept()


class _LookupPane(QWidget):
    """Configure the colored status or assignee list through an injected action."""

    def __init__(self, label, entries, action, dispatch, parent=None, *, extra_fields=()):
        super().__init__(parent)
        self.label = label
        self.entries_key = entries
        self.action = action
        self.dispatch = dispatch
        self.extra_fields = extra_fields
        self.entries = {}
        column = QVBoxLayout(self)
        actions = QHBoxLayout()
        actions.addStretch()
        add = button(f"Add {label}", primary=True)
        add.clicked.connect(lambda: self._edit(None))
        actions.addWidget(add)
        self.edit_button = button(f"Edit {label}")
        self.edit_button.setEnabled(False)
        self.edit_button.clicked.connect(self._edit_selected)
        actions.addWidget(self.edit_button)
        column.addLayout(actions)
        self.list = QListWidget()
        self.list.setAccessibleName(f"{label.capitalize()} list")
        self.list.currentItemChanged.connect(lambda entry, _: self.edit_button.setEnabled(entry is not None))
        self.list.itemActivated.connect(self._edit_selected)
        column.addWidget(self.list)

    def refresh(self, snapshot):
        """Show the current lookup values."""
        self.list.clear()
        self.entries = {entry["id"]: entry for entry in snapshot[self.entries_key]}
        for entry in self.entries.values():
            swatch = QPixmap(14, 14)
            swatch.fill(QColor(entry["color"]))
            item = QListWidgetItem(QIcon(swatch), entry["name"], self.list)
            item.setData(Qt.ItemDataRole.UserRole, entry["id"])

    def _edit_selected(self):
        selected = self.list.currentItem()
        if selected is not None:
            self._edit(self.entries[selected.data(Qt.ItemDataRole.UserRole)])

    def _edit(self, entry):
        def save(values):
            action = {"type": self.action, **values}
            if entry is not None:
                action["id"] = entry["id"]
            self.refresh(self.dispatch(action))

        _LookupEditor(self.label, entry, save, self, extra_fields=self.extra_fields).exec()


class WorkspaceSettingsDialog(QDialog):
    """! Edit workspace settings, with optional commands supplied by the signed-in host.

    @param change_password Open the current user's password editor for this workspace.
    """

    def __init__(self, snapshot, dispatch, parent=None, *, extra_tabs=(), change_password=None):
        super().__init__(parent)
        self.setWindowTitle("Workspace settings")
        # Leave room for the host's email and collaboration tabs on scaled displays.
        available = (parent or self).screen().availableGeometry()
        width, height = (700, 590) if extra_tabs else (520, 415)
        self.resize(min(width, available.width() - 32), min(height, available.height() - 64))
        self.dispatch = dispatch
        column = QVBoxLayout(self)
        self.tabs = tabs = QTabWidget()
        column.addWidget(tabs)

        general = QWidget()
        form = QFormLayout(general)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.name = QLineEdit(snapshot["workspace"]["name"])
        self.name.setAccessibleName("Workspace name")
        self.name.setMaxLength(100)
        self.name.returnPressed.connect(self._save_name)
        name_row = QHBoxLayout()
        name_row.addWidget(self.name, 1)
        save = button("Save name", primary=True)
        save.clicked.connect(self._save_name)
        name_row.addWidget(save)
        self.change_password = None
        if change_password is not None:
            self.change_password = button("Change password…")
            self.change_password.setToolTip("Change your sign-in password for this workspace only.")
            self.change_password.setAutoDefault(False)
            self.change_password.clicked.connect(change_password)
            name_row.addWidget(self.change_password)
        form.addRow("Workspace name", name_row)
        self.message = text_label(role="muted")
        self.message.setWordWrap(True)
        form.addRow(self.message)
        tabs.addTab(general, "General")

        statuses = _LookupPane("status", "statuses", "saveStatus", dispatch)
        statuses.refresh(snapshot)
        tabs.addTab(statuses, "Statuses")
        members = _LookupPane("assignee", "members", "saveMember", dispatch, extra_fields=MEMBER_DETAIL_FIELDS)
        members.refresh(snapshot)
        tabs.addTab(members, "Assignees")
        for label, pane in extra_tabs:
            tabs.addTab(pane, label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        column.addWidget(buttons)

    def _save_name(self):
        try:
            snapshot = self.dispatch({"type": "updateWorkspace", "name": self.name.text()})
        except (ValueError, WorkspaceError) as error:
            self.message.setText(str(error))
        else:
            self.name.setText(snapshot["workspace"]["name"])
            self.message.setText("Workspace name saved.")
