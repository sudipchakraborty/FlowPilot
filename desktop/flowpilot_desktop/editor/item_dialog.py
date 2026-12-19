"""@file Native work item editing, comments, and relationship navigation."""

from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMenu, QMessageBox,
    QPushButton, QTabWidget, QVBoxLayout, QWidget,
)

from ..core.errors import WorkspaceError
from .comments import CommentComposer, CommentHistory, CommentSelectionBar
from .confirmation import confirmed_delete
from .fields import ItemFields
from .model import CHILD_KINDS, KIND_LABELS, item_path
from .move_dialog import MoveDialog
from .scheduling_fields import SchedulingFields


def _plain_label(text=''):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _local_time(value):
    try:
        return datetime.fromisoformat(value).astimezone().strftime('%d %b %Y, %H:%M')
    except (OSError, OverflowError, ValueError):
        return value


class ItemDialog(QDialog):
    """Create a work item or edit an existing item's fields, children, and comments."""

    def __init__(self, snapshot, dispatch, *, item_id=None, defaults=None, fixed_parent_id=None,
                 attachment_service=None, protected_paths=(), can_edit=True, parent=None):
        """Accept a workspace snapshot and synchronous action callback.

        @param fixed_parent_id When creating a child, save it under this work item.
        @param attachment_service Optional local or remote item attachment store.
        @param can_edit Whether the session can modify items and attachments.
        """
        super().__init__(parent)
        self.snapshot = snapshot
        self._dispatch = dispatch
        self._can_edit = can_edit
        self._item_id = item_id
        self._baseline = {}
        self._loading = False
        self._creating = item_id is None
        self._fixed_parent_id = fixed_parent_id if self._creating else None
        title = 'Create item' if self._creating else 'Item details'
        if self._fixed_parent_id is not None:
            title = 'Create child item'
        self.setWindowTitle(title)
        self.resize(620, 575)

        layout = QVBoxLayout(self)
        self.heading = _plain_label()
        self.heading.setProperty('role', 'heading')
        layout.addWidget(self.heading)
        self.fields = ItemFields(include_parent=self._creating and self._fixed_parent_id is None)
        self.scheduling = SchedulingFields()
        if self._creating:
            self.heading.setText(title)
            if self._fixed_parent_id is not None:
                parent_path = item_path(self.snapshot['items'], self._fixed_parent_id)
                layout.addWidget(_plain_label(f'Parent: {parent_path}'))
        else:
            self.location = _plain_label()
            self.location.setAccessibleName('Item location')
            self.open_parent = QPushButton('Open parent')
            self.open_parent.clicked.connect(self._navigate_parent)
            context = QHBoxLayout()
            context.addWidget(self.location, 1)
            context.addWidget(self.open_parent)
            layout.addLayout(context)

        self.tabs = QTabWidget()
        self.tabs.addTab(self.fields, 'Details')
        self.tabs.addTab(self.scheduling, 'Scheduling')
        self.attachments = None
        if not self._creating:
            self.tabs.addTab(self._make_children_tab(), 'Child items')
            self.tabs.addTab(self._make_comments_tab(), 'Comments')
            if attachment_service is not None:
                from ..attachments.widget import AttachmentPanel

                self.attachments = AttachmentPanel(
                    attachment_service, can_edit=can_edit, protected_paths=protected_paths,
                )
                self.tabs.addTab(self.attachments, 'Attachments')
        layout.addWidget(self.tabs, 1)

        self.feedback = _plain_label()
        self.feedback.setObjectName('errorText')
        self.feedback.hide()
        layout.addWidget(self.feedback)

        close_button = QDialogButtonBox.StandardButton.Cancel if self._creating else QDialogButtonBox.StandardButton.Close
        buttons = QDialogButtonBox(close_button)
        self.save_button = buttons.addButton('Create item' if self._creating else 'Save changes', QDialogButtonBox.ButtonRole.AcceptRole)
        self.save_button.setProperty('primary', True)
        self.save_button.setDefault(True)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        if not self._creating and can_edit:
            add_child = buttons.addButton('Add child Item', QDialogButtonBox.ButtonRole.ActionRole)
            add_child.clicked.connect(self._add_child)
            self.move_button = buttons.addButton('Move item', QDialogButtonBox.ButtonRole.ActionRole)
            self.move_button.clicked.connect(self._move)
            self.delete_button = buttons.addButton('Delete item', QDialogButtonBox.ButtonRole.DestructiveRole)
            self.delete_button.clicked.connect(self._delete)
        if not can_edit:
            self.save_button.hide()
            self.fields.setEnabled(False)
            self.scheduling.setEnabled(False)
        layout.addWidget(buttons)
        self.fields.changed.connect(self._refresh_buttons)
        self.scheduling.changed.connect(self._refresh_buttons)

        if self._creating:
            self._load_fields(defaults or {})
        else:
            self._load_existing_item(item_id)
        self._refresh_buttons()
        self.fields.title.setFocus()

    def _make_children_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        self.children = QListWidget()
        self.children.setAccessibleName('Child items')
        self.children.setAlternatingRowColors(True)
        self.children.itemActivated.connect(self._navigate_child)
        self.children.currentItemChanged.connect(self._refresh_buttons)
        layout.addWidget(self.children, 1)
        actions = QHBoxLayout()
        self.open_child = QPushButton('Open child')
        self.open_child.clicked.connect(lambda: self._navigate_child(self.children.currentItem()))
        actions.addStretch()
        actions.addWidget(self.open_child)
        layout.addLayout(actions)
        return tab

    def _make_comments_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        self.comments = CommentHistory(
            self._save_check if self._can_edit else None,
            reorder=self._reorder_comment_line if self._can_edit else None,
        )
        if self._can_edit:
            self.comments.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            self.comments.customContextMenuRequested.connect(self._comment_menu)
        layout.addWidget(CommentSelectionBar(self.comments))
        layout.addWidget(self.comments, 1)
        composer = CommentComposer()
        self.comment = composer.editor
        self.post_button = composer.post
        self.post_button.clicked.connect(self._post_comment)
        layout.addWidget(composer)
        composer.setVisible(self._can_edit)
        return tab

    def _current_item(self):
        return next((item for item in self.snapshot['items'] if item['id'] == self._item_id), None)

    def _load_existing_item(self, item_id):
        self._loading = True
        self._item_id = item_id
        self._load_fields(self._current_item())
        self.comment.clear()
        self._refresh_relationships()
        if self.attachments is not None:
            self.attachments.set_item(item_id)
        self.tabs.setCurrentIndex(0)
        self.feedback.hide()
        self._loading = False
        self._refresh_buttons()

    def _load_fields(self, item):
        self.fields.load(self.snapshot, item)
        self.scheduling.load(self.snapshot, item, self._item_id)
        self._baseline = self._field_values()

    def _field_values(self):
        return {**self.fields.values(), **self.scheduling.values()}

    def _refresh_relationships(self):
        item = self._current_item()
        self.heading.setText(f"{item['key']} | {item['title']}")
        if self._can_edit:
            self.delete_button.setText('Delete project' if item['kind'] == 'project' else 'Delete item')
        path = item_path(self.snapshot['items'], self._item_id)
        self.location.setText(f'Workspace root / {path}')
        self.open_parent.setEnabled(item['parentId'] is not None)
        self.children.clear()
        for child in self.snapshot['items']:
            if child['parentId'] == self._item_id:
                label = f"{child['key']} | {child['title']} ({KIND_LABELS[child['kind']]})"
                row = QListWidgetItem(label)
                row.setData(Qt.ItemDataRole.UserRole, child['id'])
                row.setToolTip(label)
                self.children.addItem(row)
        if self.children.count() == 0:
            self._add_empty_row(self.children, 'No child items.')
        self._refresh_comments()

    def _refresh_comments(self):
        self.comments.load((comment['id'], _local_time(comment['createdAt']), comment['body'])
                           for comment in reversed(self._current_item()['comments']))

    @staticmethod
    def _add_empty_row(widget, text):
        row = QListWidgetItem(text)
        row.setFlags(Qt.ItemFlag.NoItemFlags)
        widget.addItem(row)

    def _refresh_buttons(self):
        if self._loading:
            return
        values = self._field_values()
        self.save_button.setEnabled(self._can_edit and bool(values['title']) and (self._creating or values != self._baseline))
        if not self._creating:
            self.open_child.setEnabled(self.children.currentItem() is not None)

    def _write_action(self, action):
        self.feedback.hide()
        try:
            self.snapshot = self._dispatch(action)
        except (ValueError, WorkspaceError) as error:
            self.feedback.setText(str(error))
            self.feedback.show()
            return False
        return True

    def _save(self):
        if not self.save_button.isEnabled():
            return
        values = self._field_values()
        if self._creating:
            if self._fixed_parent_id is not None:
                values['parentId'] = self._fixed_parent_id
            action = {'type': 'createItem', 'item': values}
        else:
            patch = {name: value for name, value in values.items() if self._baseline.get(name) != value}
            action = {'type': 'updateItem', 'id': self._item_id, 'patch': patch}
        if not self._write_action(action):
            return
        if self._creating or not self.comment.toPlainText().strip():
            self.accept()
            return

        self._load_fields(self._current_item())
        self._refresh_relationships()
        self._refresh_buttons()

    def _post_comment(self):
        if not self._can_edit or not self.post_button.isEnabled():
            return
        if self._write_action({'type': 'addComment', 'id': self._item_id, 'body': self.comment.body()}):
            self.comment.clear()
            self._refresh_comments()

    def _save_check(self, comment_id, line, checked):
        return self._can_edit and self._write_action({
            'type': 'setCommentCheck', 'id': self._item_id, 'commentId': comment_id,
            'line': line, 'checked': checked,
        })

    def _comment_menu(self, point):
        """Offer project destinations for the exact saved line under the pointer."""
        row = self.comments.itemAt(point)
        location = row.data(Qt.ItemDataRole.UserRole) if row is not None else None
        if location is None or not self._can_edit:
            return
        self.comments.setCurrentItem(row)
        menu = QMenu(self.comments)
        projects = menu.addMenu('Move to project')
        by_id = {item['id']: item for item in self.snapshot['items']}
        for project in by_id.values():
            if project['kind'] == 'project' and project['id'] != self._item_id:
                label = f"{item_path(by_id, project['id'])}  ·  {project['key']}"
                projects.addAction(label.replace('&', '&&')).setData(project['id'])
        if projects.isEmpty():
            projects.addAction('No other projects available').setEnabled(False)
        projects.triggered.connect(lambda action: self._move_comment_line(*location, action.data()))
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.comments.viewport().mapToGlobal(point))

    def _reorder_comment_line(self, comment_id, line, to_line):
        """! Save a row's new position without reloading the draft or item fields."""
        return self._change_comment_line({
            'type': 'reorderCommentLine', 'id': self._item_id, 'commentId': comment_id,
            'line': line, 'toLine': to_line,
        })

    def _move_comment_line(self, comment_id, line, project_id):
        self._change_comment_line({
            'type': 'moveCommentLine', 'id': self._item_id, 'commentId': comment_id,
            'line': line, 'projectId': project_id,
        })

    def _change_comment_line(self, action):
        """! Refresh saved lines only after a successful write, keeping the scroll position."""
        scroll = self.comments.verticalScrollBar()
        previous = scroll.value()
        if not self._can_edit or not self._write_action(action):
            return False
        self._refresh_comments()
        self.comments.doItemsLayout()  # Restore the scroll position after Qt has sized the new rows.
        scroll.setValue(previous)
        return True

    def _navigate_parent(self):
        self._navigate(self._current_item()['parentId'])

    def _navigate_child(self, row):
        if row is not None:
            self._navigate(row.data(Qt.ItemDataRole.UserRole))

    def _navigate(self, item_id):
        if item_id is not None and self._may_discard():
            self._load_existing_item(item_id)
            self.fields.title.setFocus()

    def _add_child(self):
        defaults = {'kind': CHILD_KINDS[self._current_item()['kind']]}
        dialog = ItemDialog(self.snapshot, self._dispatch, defaults=defaults, fixed_parent_id=self._item_id, parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.snapshot = dialog.snapshot
            self.scheduling.load(self.snapshot, self.scheduling.values(), self._item_id)
            self._refresh_relationships()

    def _move(self):
        dialog = MoveDialog(self.snapshot, self._dispatch, item_id=self._item_id, parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.snapshot = dialog.snapshot
            self.scheduling.load(self.snapshot, self.scheduling.values(), self._item_id)
            self._refresh_relationships()

    def _delete(self):
        action = confirmed_delete(self, self.snapshot, self._item_id) if self._can_edit else None
        if action is not None and self._write_action(action):
            self.accept()

    def _may_discard(self):
        dirty = self._field_values() != self._baseline
        has_comment = not self._creating and bool(self.comment.toPlainText().strip())
        return not (dirty or has_comment) or self._confirm(
            'Discard unsaved draft?', 'Leaving this item discards your unsaved draft.', 'Discard draft', 'Keep editing',
        )

    def _confirm(self, title, text, confirm_text, cancel_text='Cancel'):
        prompt = QMessageBox(self)
        prompt.setWindowTitle(title)
        prompt.setIcon(QMessageBox.Icon.Warning)
        prompt.setTextFormat(Qt.TextFormat.PlainText)
        prompt.setText(text)
        confirm = prompt.addButton(confirm_text, QMessageBox.ButtonRole.DestructiveRole)
        cancel = prompt.addButton(cancel_text, QMessageBox.ButtonRole.RejectRole)
        prompt.setDefaultButton(cancel)
        prompt.setEscapeButton(cancel)
        prompt.exec()
        return prompt.clickedButton() is confirm

    def reject(self):
        """Cancel through the close or Escape action, preserving a draft until confirmed."""
        if self._may_discard():
            super().reject()
