"""! Native list editing and saved checklists using portable plain-text comments."""

from functools import partial

from PySide6.QtCore import QDate, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QKeySequence, QTextBlockFormat, QTextCursor, QTextListFormat
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QTextEdit, QToolButton,
    QVBoxLayout, QWidget,
)

from ..core.comment_text import CHECKED, MAX_COMMENT_UNITS, UNCHECKED, checkbox_state, is_dated_stamp
from .fields import OptionalDate
from .note_delegate import DATE_ROLE, NoteDelegate
from .row_reorder import ReorderableList


_Marker = QTextBlockFormat.MarkerType
_Style = QTextListFormat.Style


def _kind(block):
    if not block.textList():
        return 'Text'
    if block.blockFormat().marker() != _Marker.NoMarker:
        return 'Checklist'
    return 'Numbered' if block.textList().format().style() == _Style.ListDecimal else 'Bullets'


class CommentEditor(QTextEdit):
    """! Compose mixed paragraphs and native Qt lists without accepting pasted HTML."""

    post_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName('Write a comment')
        self.setAcceptRichText(False)
        self.setTabChangesFocus(True)
        self.setMaximumHeight(105)

    def format_lines(self, kind):
        """! Format the current line or selected paragraphs as one undoable edit.

        @param kind Text, Checklist, Bullets or Numbered.
        """
        cursor = self.textCursor()
        first = self.document().findBlock(cursor.selectionStart())
        # A selection ending at the next line's start does not include that line.
        end = max(cursor.selectionStart(), cursor.selectionEnd() - 1)
        previous = first.previous()
        group = previous.textList() if previous.isValid() and _kind(previous) == kind else None
        cursor.beginEditBlock()
        block = first
        while block.isValid() and block.position() <= end:
            line = QTextCursor(block)
            fmt = QTextBlockFormat()
            if kind == 'Checklist':
                checked = block.blockFormat().marker() == _Marker.Checked
                fmt.setMarker(_Marker.Checked if checked else _Marker.Unchecked)
            line.setBlockFormat(fmt)
            if kind != 'Text':
                if group is None:
                    group = line.createList(_Style.ListDecimal if kind == 'Numbered' else _Style.ListDisc)
                else:
                    group.add(block)
            block = block.next()
        cursor.endEditBlock()
        self.setFocus()

    def body(self):
        """! Serialize only list markers and literal text, with no HTML or external resources."""
        lines = []
        block = self.document().begin()
        while block.isValid():
            text = block.text().replace('\u2028', '\n')
            if text.strip() and block.textList():
                kind = _kind(block)
                if kind == 'Checklist':
                    prefix = CHECKED if block.blockFormat().marker() == _Marker.Checked else UNCHECKED
                elif kind == 'Numbered':
                    prefix = f'{block.textList().itemNumber(block) + 1}. '
                else:
                    prefix = '- '
                text = prefix + text
            lines.append(text)
            block = block.next()
        return '\n'.join(lines).strip()

    def keyPressEvent(self, event):
        """! Ctrl+Enter posts, Ctrl+Space checks a draft item. Enter keeps Qt list behavior."""
        modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        if modifiers == Qt.KeyboardModifier.ControlModifier:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.post_requested.emit()
                return
            cursor = self.textCursor()
            if event.key() == Qt.Key.Key_Space and _kind(cursor.block()) == 'Checklist':
                fmt = cursor.blockFormat()
                fmt.setMarker(_Marker.Unchecked if fmt.marker() == _Marker.Checked else _Marker.Checked)
                cursor.setBlockFormat(fmt)
                return
        super().keyPressEvent(event)


class CommentComposer(QWidget):
    """! Formatting controls, editor and a post button for a supplied UTF-16 length limit."""

    def __init__(self, limit=MAX_COMMENT_UNITS, parent=None):
        super().__init__(parent)
        self._limit = limit
        self.editor = CommentEditor()
        self.formats = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        toolbar = QHBoxLayout()
        self.setStyleSheet('QToolButton:checked { background: palette(highlight); '
                           'color: palette(link); border-color: palette(link); }')
        for title, symbol, tip in (
            ('Text', 'Aa', 'Remove list formatting'),
            ('Checklist', '☑', 'Make a checklist. Click a box or press Ctrl+Space to check it.'),
            ('Bullets', '•', 'Make a bulleted list'),
            ('Numbered', '1.', 'Make a numbered list'),
        ):
            button = QToolButton()
            button.setText(f'{symbol}  {title}')
            button.setAccessibleName(title)
            button.setToolTip(tip)
            button.setCheckable(True)
            button.clicked.connect(partial(self.editor.format_lines, title))
            toolbar.addWidget(button)
            self.formats[title] = button
        self.dated = QToolButton()
        self.dated.setText('Dated')
        self.dated.setAccessibleName('Dated')
        self.dated.setToolTip('Choose a date for this update. Combine it with text or any list.')
        self.dated.setCheckable(True)
        toolbar.addWidget(self.dated)
        toolbar.addStretch()
        layout.addLayout(toolbar)
        entry = QHBoxLayout()
        self.date_field = OptionalDate('Note date', date_format='dd.MM.yyyy', compact=True)
        self.date_field.editor.setToolTip('Type DD.MM.YYYY or choose a date from the calendar')
        self.date_field.editor.returnPressed.connect(self.editor.setFocus)
        self.date_field.set_value(QDate.currentDate().toString(self.date_field.date_format))
        self.date_field.hide()
        self.dated.toggled.connect(self.date_field.setVisible)
        self.dated.clicked.connect(self._focus_entry)
        entry.addWidget(self.date_field, 0, Qt.AlignmentFlag.AlignTop)
        entry.addWidget(self.editor, 1)
        layout.addLayout(entry, 1)
        self.footer = footer = QHBoxLayout()
        self.counter = QLabel()
        self.counter.setProperty('role', 'muted')
        footer.addWidget(self.counter)
        footer.addStretch()
        hint = QLabel('Ctrl+Enter')
        hint.setProperty('role', 'muted')
        footer.addWidget(hint)
        self.post = QPushButton('Post comment')
        self.post.setAutoDefault(False)
        self.post.setProperty('primary', True)
        footer.addWidget(self.post)
        layout.addLayout(footer)
        self.editor.post_requested.connect(self.post.click)
        self.editor.textChanged.connect(self._refresh)
        self.editor.cursorPositionChanged.connect(self._show_format)
        self.date_field.changed.connect(self._refresh)
        self.dated.toggled.connect(self._refresh)
        self._refresh()

    def _focus_entry(self, dated):
        if dated:
            self.date_field.editor.setFocus()
            self.date_field.editor.selectAll()
        else:
            self.editor.setFocus()

    def note_date(self):
        """! Return the chosen ISO day, an empty string for invalid input, or None when off."""
        if self.dated.isChecked():
            return self.date_field.date().toString(Qt.DateFormat.ISODate)
        return None

    def draft_date(self):
        """! Keep partially typed dates with their drafts, including an empty field."""
        return self.date_field.editor.text() if self.dated.isChecked() else None

    def set_draft_date(self, value):
        """! Restore the exact date text or default to today for a fresh note."""
        default = QDate.currentDate().toString(self.date_field.date_format)
        self.date_field.set_value(default if value is None else value)
        self.dated.setChecked(value is not None)

    def set_labels(self, prompt, action):
        """! Customize the editor prompt and action while retaining native list behavior."""
        self.editor.setAccessibleName(prompt)
        self.post.setText(action)
        self._show_format()

    def _show_format(self):
        cursor = self.editor.textCursor()
        selected = _kind(self.editor.document().findBlock(cursor.selectionStart()))
        self.editor.setPlaceholderText(self.editor.accessibleName() if selected == 'Text' else '')
        for name, button in self.formats.items():
            button.setChecked(name == selected)

    def _refresh(self):
        self._show_format()
        if self.note_date() == '':
            self.counter.setText('Invalid date · DD.MM.YYYY')
            self.post.setEnabled(False)
            return
        size = len(self.editor.body().encode('utf-16-le', errors='surrogatepass')) // 2
        self.counter.setText(f'{size:,} / {self._limit:,}' if size <= self._limit else
                             f'Remove {size - self._limit:,} characters')
        self.post.setEnabled(0 < size <= self._limit)


class CommentHistory(ReorderableList):
    """! Display literal comments with native checkboxes and rollback on write failure.

    @param save_check Optional callback receiving comment ID, line number and checked state.
        Return True on success.
    @param reorder Optional callback receiving comment ID, source line and final line.
        Reload history and return True after a successful write.
    @param can_copy Allow both the toolbar copy command and its keyboard shortcut.
    """

    reloaded = Signal(bool)
    copied = Signal()

    def __init__(self, save_check=None, parent=None, *, reorder=None, can_copy=True):
        super().__init__(parent, group_for_row=self._comment_id if reorder else None)
        self.can_copy = can_copy
        self._reorder = reorder
        self.move_requested.connect(self._move_line)
        self._save_check = save_check
        self.setAccessibleName('Saved comments')
        self.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.setWordWrap(True)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.setItemDelegate(NoteDelegate(self))
        self.setStyleSheet('QListWidget::item { padding: 3px 6px; }'
                           'QListWidget::indicator:unchecked { border: 1px solid palette(link); '
                           'border-radius: 2px; width: 12px; height: 12px; }')
        self.itemChanged.connect(self._changed)

    @staticmethod
    def _comment_id(row):
        location = row.data(Qt.ItemDataRole.UserRole)
        return location[0] if location is not None else None

    def _move_line(self, source, target):
        """! Translate display rows to line numbers before the history is refreshed."""
        comment_id, line = self.item(source).data(Qt.ItemDataRole.UserRole)
        _, to_line = self.item(target).data(Qt.ItemDataRole.UserRole)
        if self._reorder(comment_id, line, to_line):
            self.setCurrentRow(target)

    def load(self, entries, *, empty_text='No comments yet.'):
        """! Replace history with an iterable of (comment ID, time label, body) tuples."""
        with QSignalBlocker(self):
            self.clear()
            self._start_rows = {}
            for comment_id, stamp, body in entries:
                self._start_rows[comment_id] = self.count()
                dated = is_dated_stamp(stamp)
                if not dated:
                    header = QListWidgetItem(stamp)
                    header.setFlags(Qt.ItemFlag.ItemIsEnabled)
                    font = header.font()
                    font.setBold(True)
                    header.setFont(font)
                    header.setForeground(self.palette().link())
                    header.setSizeHint(QSize(0, self.fontMetrics().height() + 14))
                    self.addItem(header)
                lines = body.split('\n')
                for index, line in enumerate(lines):
                    checked = checkbox_state(line)
                    text = line.rstrip('\r')
                    row = QListWidgetItem()
                    flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                    if text.strip():
                        row.setData(Qt.ItemDataRole.UserRole, (comment_id, index))
                        if self._reorder and len(lines) > 1:
                            row.setToolTip('Drag up or down to reorder lines in this update.')
                    if checked is not None:
                        text = text[len(CHECKED):]
                        row.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
                        self._strike(row, checked)
                        if self._save_check is not None:
                            flags |= Qt.ItemFlag.ItemIsUserCheckable
                    elif text.startswith('- '):
                        text = '•  ' + text[2:]
                    if dated:
                        row.setData(DATE_ROLE, (stamp if index == 0 else '', index == len(lines) - 1))
                        row.setData(Qt.ItemDataRole.AccessibleTextRole, f'{stamp} {text}')
                    row.setText(text)
                    row.setFlags(flags)
                    self.addItem(row)
            has_comments = bool(self.count())
            if not has_comments:
                empty = QListWidgetItem(empty_text)
                empty.setFlags(Qt.ItemFlag.NoItemFlags)
                self.addItem(empty)
        self.reloaded.emit(has_comments)

    def reveal_note(self, comment_id):
        """! Show the newly saved update even when its chosen date places it further down."""
        if comment_id in self._start_rows:
            self.scrollToItem(self.item(self._start_rows[comment_id]), self.ScrollHint.PositionAtTop)

    def copy_as_text(self):
        """! Copy the selected body lines in display order, without dates or checkbox formatting."""
        if not self.can_copy or not self.isEnabled():
            return
        # Checkbox markers belong to the check state, and wrapping is painted by the delegate.
        rows = sorted(self.selectedItems(), key=self.row)
        if rows:
            QApplication.clipboard().setText('\n'.join(row.text() for row in rows))
            self.copied.emit()

    def keyPressEvent(self, event):
        """! Scope copy to this list so the draft editor keeps its own shortcuts."""
        if event.matches(QKeySequence.StandardKey.Copy):
            self.copy_as_text()
            event.accept()
            return
        super().keyPressEvent(event)

    @staticmethod
    def _strike(row, checked):
        font = row.font()
        font.setStrikeOut(checked)
        row.setFont(font)

    def _changed(self, row):
        location = row.data(Qt.ItemDataRole.UserRole)
        if location is None or self._save_check is None or not row.flags() & Qt.ItemFlag.ItemIsUserCheckable:
            return
        checked = row.checkState() == Qt.CheckState.Checked
        with QSignalBlocker(self):
            if self._save_check(*location, checked):
                self._strike(row, checked)
            else:
                row.setCheckState(Qt.CheckState.Unchecked if checked else Qt.CheckState.Checked)


class CommentSelectionBar(QWidget):
    """! Provide selection and plain-text copy controls for an attached comment history.

    @param history Saved comment list, including a read-only viewer's list.
    """

    def __init__(self, history, parent=None):
        super().__init__(parent)
        self._history = history
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._status = QLabel()
        self._status.setProperty('role', 'muted')
        layout.addWidget(self._status, 1)
        select = QPushButton('Select all')
        select.setToolTip('Select all saved lines (Ctrl+A)')
        select.clicked.connect(self._select_all)
        self._copy = QPushButton('Copy as text')
        if not history.can_copy:
            self._copy.hide()
        self._copy.setToolTip('Copy selected lines without dates or checkboxes (Ctrl+C)')
        self._copy.clicked.connect(history.copy_as_text)
        for button in (select, self._copy):
            self.add_button(button)
        history.reloaded.connect(select.setEnabled)
        history.reloaded.connect(self._refresh)
        history.itemSelectionChanged.connect(self._refresh)
        history.copied.connect(lambda: self._status.setText('Copied as plain text'))
        self._refresh()

    def add_button(self, button):
        """! Place an additional host action alongside the history controls."""
        button.setAutoDefault(False)
        button.setStyleSheet('QPushButton { padding: 2px 9px; min-height: 19px; }')
        self.layout().addWidget(button)

    def _select_all(self):
        self._history.setFocus()
        self._history.selectAll()

    def _refresh(self):
        count = len(self._history.selectedItems())
        self._copy.setEnabled(self._history.can_copy and bool(count))
        self._status.setText(f'{count} selected' if count else self._history.accessibleName())
