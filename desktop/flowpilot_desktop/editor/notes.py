"""! Shared, revision-aware note controls for the item dialog and project page."""

from datetime import datetime

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QMenu, QPushButton, QVBoxLayout, QWidget

from .comments import CommentComposer, CommentHistory, CommentSelectionBar
from .model import item_path


def _display_date(comment):
    """! Return the sortable day and its label without timezone shifts on chosen dates."""
    if day := comment.get('noteDate'):
        year, month, number = day.split('-')
        return day, f'{number}.{month}.{year}:'
    stamp = comment['createdAt']
    try:
        local = datetime.fromisoformat(stamp).astimezone()
        return local.date().isoformat(), local.strftime('%d %b %Y, %H:%M')
    except (OSError, OverflowError, ValueError):
        return stamp[:10], stamp


def note_entries(item):
    """! Yield the same dates and bodies for history and reports, newest first within a day."""
    comments = item['comments']
    entries = [(_display_date(comment), comment) for comment in reversed(comments)]
    if any('noteDate' in comment for comment in comments):
        # Keep the original storage order for ordinary histories and same-day ties.
        entries.sort(key=lambda pair: pair[0][0], reverse=True)
    for (_, stamp), comment in entries:
        yield comment['id'], stamp, comment['body']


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
            self._save_check if write else None, reorder=self._reorder if write else None, can_copy=can_copy,
        )
        if write:
            self.history.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            self.history.customContextMenuRequested.connect(self._menu)
        self.toolbar = CommentSelectionBar(self.history)
        self.github_button = QPushButton("GitHub")
        self.github_button.setToolTip("Fetch and add selected GitHub comments or commit messages")
        self.github_button.setEnabled(False)
        self.github_button.setVisible(write is not None)
        self.github_button.clicked.connect(self._import_github)
        self.toolbar.add_button(self.github_button)
        self.composer = CommentComposer()
        self.composer.post.clicked.connect(self._post)
        self.composer.setVisible(write is not None)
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
        self._shown = state
        self.history.setAccessibleName('Saved updates' if progress else 'Saved comments')
        if progress:
            self.composer.set_labels('Write a progress update', 'Save update')
        else:
            self.composer.set_labels('Write a comment', 'Post comment')
        scroll = self.history.verticalScrollBar()
        previous = 0 if changed else scroll.value()
        self.history.load(note_entries(item) if item else (),
                          empty_text='No progress updates yet.' if progress else 'No comments yet.')
        self.history.doItemsLayout()
        scroll.setValue(previous)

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
        action = {'type': 'addComment', 'id': self._item_id, 'body': editor.body()}
        if day := self.composer.note_date():
            action['noteDate'] = day
        if self._write(action):
            editor.clear()
            self.composer.set_draft_date(None)
            self._reload()
            self.history.reveal_note(self._current_item()['comments'][-1]['id'])

    def _save_check(self, comment_id, line, checked):
        self._checking = True
        try:
            saved = self._write({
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

    def _menu(self, point):
        """! Move only the selected saved line, never a row replaced during a refresh."""
        row = self.history.itemAt(point)
        location = row.data(Qt.ItemDataRole.UserRole) if row is not None else None
        if location is None:
            return
        self.history.setCurrentItem(row)
        menu = QMenu(self.history)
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
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.history.viewport().mapToGlobal(point))

    def _reorder(self, comment_id, line, to_line):
        return self._change_line('reorderCommentLine', comment_id, line, toLine=to_line)

    def _change_line(self, command, comment_id, line, **target):
        if self._write({'type': command, 'id': self._item_id, 'commentId': comment_id, 'line': line, **target}):
            self._reload()
            return True
        return False
