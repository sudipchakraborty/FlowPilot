"""! Shared, revision-aware note controls for the item dialog and project page."""

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QPushButton, QVBoxLayout, QWidget

from ..core.comment_text import _line_marker, editable_line_text
from ..core.errors import WorkspaceError
from ..core.list_outline import branch_destination
from ..core.note_entries import note_entries
from ..text_zoom import TextZoom
from .comments import CommentComposer, CommentHistory, CommentSelectionBar
from .model import item_path
from .note_formatting import NoteFormatting
from .saved_lines import SavedLineActions


class ItemNotes(QWidget):
    """! Display saved updates and a mixed-list editor for a single work item.

    @param items Callable returning the host's latest committed items.
    @param write Action callback returning true on success, or None for read-only use.
    @param can_copy Permit copying selected lines to the clipboard.
    """

    def __init__(self, items, write=None, parent=None, *, can_copy=True):
        super().__init__(parent)
        self._items = items
        self._write = write
        self._item_id = None
        self._shown = None
        self._checking = False
        self.history = CommentHistory(
            self._save_check if write else None, reorder=self._reorder if write else None,
            edit_line=self._edit_line if write else None, can_copy=can_copy,
        )
        self.line_actions = SavedLineActions(
            self.history, self._current_item, write, self._reload, self._move_menu,
        )
        self.toolbar = CommentSelectionBar(self.history)
        self.github_button = QPushButton("GitHub")
        self.github_button.setToolTip("Fetch and add selected GitHub comments or commit messages")
        self.github_button.setEnabled(False)
        self.github_button.setVisible(write is not None)
        self.github_button.clicked.connect(self._import_github)
        self.toolbar.add_button(self.github_button)
        self.composer = CommentComposer()
        if write:
            self.formatting = NoteFormatting(self.composer, self.history, self._current_item, self.line_actions)
        self.composer.post.clicked.connect(self._post)
        self.composer.setVisible(write is not None)
        self._zoom = TextZoom(self, self.history, self.composer.editor)
        self.history.itemDelegate().editor_created.connect(self._zoom.watch)
        layout = QVBoxLayout(self)
        layout.addWidget(self.toolbar)
        layout.addWidget(self.history, 1)
        layout.addWidget(self.composer)

    def _current_item(self):
        return next((item for item in self._items() if item['id'] == self._item_id), None)

    def load(self, item):
        """! Reconcile the displayed history without disturbing drafts or unrelated selections."""
        item_id = item['id'] if item else None
        changed = self._item_id != item_id
        self._item_id = item_id
        self.github_button.setEnabled(item is not None and self._write is not None)
        if self._checking:
            # A synchronous workspace refresh must not delete the row in itemChanged.
            # A conflict may also have reloaded a newer version of the list.
            QTimer.singleShot(0, self, self._reload)
            return
        progress = item is not None and item['kind'] == 'project'
        state = (item_id, progress, item['comments'] if item else [])
        if state == self._shown:
            return
        pending = self._pending_edit(item) if item and not changed else None
        self._shown = state
        if progress and item.get('noteField') == 'pendingTasks':
            self.history.setAccessibleName('Pending tasks')
            self.composer.set_labels('Write a pending task', 'Save task')
            empty = 'No pending tasks yet.'
        elif progress:
            self.history.setAccessibleName('Saved updates')
            self.composer.set_labels('Write a progress update', 'Save update')
            empty = 'No progress updates yet.'
        else:
            self.history.setAccessibleName('Saved comments')
            self.composer.set_labels('Write a comment', 'Post comment')
            empty = 'No comments yet.'
        scroll = self.history.verticalScrollBar()
        previous = 0 if changed else scroll.value()
        self.history.load(note_entries(item, include_styles=True) if item else (), empty_text=empty)
        self.history.doItemsLayout()
        scroll.setValue(previous)
        if pending:
            self.history.resume_edit(*pending)

    def _pending_edit(self, item):
        """! Restore typing across background refreshes only if the saved note is unchanged."""
        index = self.history.currentIndex()
        editor = self.history.indexWidget(index)
        if editor is None:
            return None
        comment_id, line = index.data(Qt.ItemDataRole.UserRole)
        original = next(note for note in self._shown[2] if note['id'] == comment_id)
        if original in item['comments']:
            return comment_id, line, editor.text(), editor.cursorPosition(), editor.pending_styles()
        return None

    def _reload(self):
        self.load(self._current_item())

    def _import_github(self):
        """! Import saved notes independently of any unsaved local draft."""
        from .github_dialog import GitHubDialog

        item = self._current_item()
        if not self._write or item is None:
            return

        def save(action):
            if action['id'] != self._item_id or self._current_item() is None or not self._write(action):
                return False
            self._reload()
            self.history.reveal_note(self._current_item()['comments'][-1]['id'])
            return True

        dialog = GitHubDialog(item, save, self)
        dialog.exec()
        dialog.deleteLater()

    def _post(self):
        if not self._write or not self._item_id or not self.composer.post.isEnabled():
            return
        editor = self.composer.editor
        action = {'type': 'addComment', 'id': self._item_id, **editor.note_fields(),
                  'noteDate': self.composer.note_date()}
        if self.line_actions.save(action):
            editor.clear()
            self.composer.set_draft_date(None)
            self.history.reveal_note(self._current_item()['comments'][-1]['id'])

    def _save_check(self, comment_id, line, checked):
        self._checking = True
        try:
            saved = self.line_actions.save({
                'type': 'setCommentCheck', 'id': self._item_id, 'commentId': comment_id,
                'line': line, 'checked': checked,
            })
            if saved:
                # CommentHistory updates the existing row in place, keeping keyboard focus.
                item = self._current_item()
                self._shown = (self._item_id, item['kind'] == 'project', item['comments'])
            return saved
        finally:
            self._checking = False

    def _move_menu(self, menu, location):
        """! Move only the selected saved line, never a row replaced during a refresh."""
        projects = menu.addMenu('Move to project')
        by_id = {item['id']: item for item in self._items()}
        for project in by_id.values():
            if project['kind'] == 'project' and project['id'] != self._item_id:
                label = f"{item_path(by_id, project['id'])}  ·  {project['key']}"
                projects.addAction(label.replace('&', '&&')).setData(project['id'])
        if projects.isEmpty():
            projects.addAction('No other projects available').setEnabled(False)
        shown = self._shown

        def move(action):
            if self._shown is shown:
                self._change_line('moveCommentLine', *location, projectId=action.data())

        projects.triggered.connect(move)

    def _reorder(self, comment_id, line, to_line):
        """! Keep the dragged parent selected even when its whole branch moves."""
        comment = next(c for c in self._current_item()['comments'] if c['id'] == comment_id)
        try:
            destination = branch_destination(comment['body'].split('\n'), line, to_line)
        except WorkspaceError:
            return False  # The target is a child of the line being dragged.
        if self._change_line('reorderCommentLine', comment_id, line, toLine=to_line):
            return destination
        return False

    def _edit_line(self, comment_id, line, text, *, styles=None):
        """! Write a single saved line independently of the new note draft."""
        fields = {}
        if styles is not None:
            # A typed prefix such as "1. " can turn a plain line into a list on save.
            original = next(note for note in self._current_item()['comments'] if note['id'] == comment_id)
            marker = _line_marker(original['body'].split('\n')[line])
            skip = len(text) - len(editable_line_text(marker + text))
            fields['lineStyles'] = [
                {**run, 'start': max(0, run['start'] - skip), 'end': run['end'] - skip}
                for run in styles if run['end'] > skip
            ]
        return self._change_line('editCommentLine', comment_id, line, text=text, **fields)

    def _change_line(self, command, comment_id, line, **target):
        action = {'type': command, 'id': self._item_id, 'commentId': comment_id, 'line': line, **target}
        if command != 'moveCommentLine':
            return self.line_actions.save(action)
        if self._write(action):
            self._reload()
            return True
        return False
