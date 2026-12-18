"""@file Accessible native hierarchy selection and item placement."""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QLabel, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout,
)

from ..core.errors import WorkspaceError
from ..selectors import descendants
from .fields import set_options
from .model import KIND_LABELS, item_path, next_sibling_id


class MoveDialog(QDialog):
    """Move an item to a parent or the workspace root, at a chosen sibling position."""

    def __init__(self, snapshot, dispatch, *, item_id, parent=None):
        """Accept a workspace snapshot and a synchronous action callback."""
        super().__init__(parent)
        self.snapshot = snapshot
        self._dispatch = dispatch
        self._items = snapshot['items']
        self._item = next(item for item in self._items if item['id'] == item_id)
        descendant_ids = descendants(self._items, item_id)
        by_id = {item['id']: item for item in self._items}
        self._destinations = {None: ('Workspace root', snapshot['workspace']['name'])}
        for item in self._items:
            candidate_id = item['id']
            if candidate_id != item_id and candidate_id not in descendant_ids:
                path = item_path(by_id, candidate_id)
                detail = f"{item['key']} | {KIND_LABELS[item['kind']]}"
                self._destinations[candidate_id] = (path, detail)

        self._parent_id = self._item['parentId']
        self._original_before = next_sibling_id(self._items, self._item)
        self.setWindowTitle('Move item')
        self.resize(610, 480)
        layout = QVBoxLayout(self)
        title = QLabel(f"{self._item['key']} | {self._item['title']}")
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setWordWrap(True)
        title.setProperty('role', 'heading')
        layout.addWidget(title)
        count = len(descendant_ids)
        if count:
            note = f'{count} descendant moves with this item.' if count == 1 else f'{count} descendants move with this item.'
            note_label = QLabel(note)
            note_label.setWordWrap(True)
            layout.addWidget(note_label)

        self.search = QLineEdit()
        self.search.setPlaceholderText('Search by name, path, type, or key')
        self.search.setAccessibleName('Search move destinations')
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)

        self.destinations = QListWidget()
        self.destinations.setAccessibleName('New parent')
        self.destinations.setAlternatingRowColors(True)
        layout.addWidget(self.destinations, 1)

        self.position_label = QLabel()
        self.position_label.setTextFormat(Qt.TextFormat.PlainText)
        self.position_label.setWordWrap(True)
        self.position = QComboBox()
        self.position.setAccessibleName('Sibling position')
        self.position_label.setBuddy(self.position)
        layout.addWidget(self.position_label)
        layout.addWidget(self.position)

        self.feedback = QLabel()
        self.feedback.setObjectName('errorText')
        self.feedback.setTextFormat(Qt.TextFormat.PlainText)
        self.feedback.setWordWrap(True)
        self.feedback.hide()
        layout.addWidget(self.feedback)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.move_button = buttons.addButton('Move item', QDialogButtonBox.ButtonRole.AcceptRole)
        self.move_button.setProperty('primary', True)
        self.move_button.setDefault(True)
        buttons.accepted.connect(self._submit)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.search.textChanged.connect(self._refresh_options)
        self.destinations.currentItemChanged.connect(self._select_destination)
        self.position.currentIndexChanged.connect(self._refresh_submit)
        self._refresh_options()
        self._refresh_positions()
        self.search.setFocus()

    def _refresh_options(self):
        terms = self.search.text().casefold().split()
        with QSignalBlocker(self.destinations):
            self.destinations.clear()
            for parent_id, (path, detail) in self._destinations.items():
                candidate = f'{path} ({detail})'
                if all(term in candidate.casefold() for term in terms):
                    option = QListWidgetItem(candidate)
                    option.setData(Qt.ItemDataRole.UserRole, parent_id)
                    option.setToolTip(candidate)
                    self.destinations.addItem(option)
                    if parent_id == self._parent_id:
                        self.destinations.setCurrentItem(option)
            if self.destinations.count() == 0:
                empty = QListWidgetItem('No matching destinations.')
                empty.setFlags(Qt.ItemFlag.NoItemFlags)
                self.destinations.addItem(empty)

    def _select_destination(self, option, _previous):
        if option is None:
            return
        self._parent_id = option.data(Qt.ItemDataRole.UserRole)
        self._refresh_positions()

    def _refresh_positions(self):
        path = self._destinations[self._parent_id][0]
        self.position_label.setText(f'Place under {path}')
        siblings = [
            (f"Before {item['title']} ({item['key']})", item['id']) for item in self._items
            if item['parentId'] == self._parent_id and item['id'] != self._item['id']
        ]
        before_id = self._original_before if self._parent_id == self._item['parentId'] else None
        set_options(self.position, [('At the end', None), *siblings], before_id)
        self._refresh_submit()

    def _refresh_submit(self):
        same_parent = self._parent_id == self._item['parentId']
        same_position = self.position.currentData() == self._original_before
        self.move_button.setEnabled(not (same_parent and same_position))

    def _submit(self):
        if not self.move_button.isEnabled():
            return
        action = {'type': 'moveItem', 'id': self._item['id'], 'parentId': self._parent_id}
        if self.position.currentData() is not None:
            action['beforeId'] = self.position.currentData()
        try:
            self.snapshot = self._dispatch(action)
        except (ValueError, WorkspaceError) as error:
            self.feedback.setText(str(error))
            self.feedback.show()
            return
        self.accept()
