"""! Native list editing and saved checklists using portable plain-text comments."""

from functools import partial

from PySide6.QtCore import QDate, QEvent, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QKeySequence, QTextBlockFormat, QTextCharFormat
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QTextEdit, QToolButton,
    QVBoxLayout, QWidget,
)

from ..core.comment_text import (
    CHECKED, MAX_COMMENT_UNITS, UNCHECKED, checkbox_state, editable_line_text, is_dated_stamp,
)
from ..core.list_outline import split_indent
from ..note_formats import draft_styles
from .draft_outline import block_depth, block_kind as _kind, format_outline, refresh_prefixes
from .fields import OptionalDate
from .note_delegate import DATE_ROLE, DEPTH_ROLE, LINE_TEXT_ROLE, STYLE_ROLE, NoteDelegate
from .row_reorder import ReorderableList
from .text_menu import install_text_menu


_Marker = QTextBlockFormat.MarkerType


class CommentEditor(QTextEdit):
    """! Compose mixed paragraphs and native Qt lists without accepting pasted HTML."""

    post_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName('Write a comment')
        self.setAcceptRichText(False)
        self.setTabChangesFocus(True)
        self.setMaximumHeight(105)
        install_text_menu(self)

    def clear(self):
        """! Begin a fresh draft without carrying the previous note's insertion style."""
        super().clear()
        self.setCurrentCharFormat(QTextCharFormat())

    def format_lines(self, kind):
        """! Format the current line or selected paragraphs as one undoable edit.

        @param kind Text, Checklist, Bullets or Numbered.
        """
        format_outline(self.textCursor(), kind)
        self.setFocus()

    def _blocks(self):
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
                    prefix = block.textList().itemText(block) + ' '
                else:
                    prefix = '- '
                text = prefix + text
            lines.append('\t' * block_depth(block) + text if text.strip() else text)
            block = block.next()
        return lines

    def body(self):
        return '\n'.join(self._blocks()).strip()

    def note_fields(self):
        """! Store styles separately so copying and plain-text clients retain literal text."""
        blocks = self._blocks()
        fields = {'body': '\n'.join(blocks).strip()}
        styles = draft_styles(self.document(), blocks)
        if styles:
            fields['styles'] = styles
        return fields

    def event(self, event):
        """! Handle outline commands before Qt moves focus to the next form field."""
        if (event.type() == QEvent.Type.KeyPress and not self.isReadOnly()
                and event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab)
                and event.modifiers() in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier)):
            cursor = self.textCursor()
            if cursor.hasSelection() or cursor.currentList() or block_depth(cursor.block()):
                outdent = event.key() == Qt.Key.Key_Backtab or event.modifiers() == Qt.KeyboardModifier.ShiftModifier
                if format_outline(cursor, outdent=outdent):
                    event.accept()
                    return True
        return super().event(event)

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
        count = self.document().blockCount()
        super().keyPressEvent(event)
        if self.document().blockCount() != count:
            refresh_prefixes(self.textCursor())


class CommentComposer(QWidget):
    """! Formatting controls, editor and a post button for a supplied UTF-16 length limit."""

    def __init__(self, limit=MAX_COMMENT_UNITS, parent=None):
        super().__init__(parent)
        self._limit = limit
        self.editor = CommentEditor()
        self.formats = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.format_bar = toolbar = QHBoxLayout()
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
            button.setProperty('fullText', button.text())
            button.setAccessibleName(title)
            button.setToolTip(tip)
            button.setCheckable(True)
            button.clicked.connect(partial(self.editor.format_lines, title))
            toolbar.addWidget(button)
            self.formats[title] = button
        toolbar.addStretch()
        layout.addLayout(toolbar)
        entry = QHBoxLayout()
        self.date_field = OptionalDate('Note date', date_format='dd.MM.yyyy', compact=True)
        self.date_field.editor.setToolTip('Type DD.MM.YYYY or choose a date from the calendar')
        self.date_field.editor.returnPressed.connect(self.editor.setFocus)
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
        self.date_field.changed.connect(self._date_changed)
        self.set_draft_date(None)

    def resizeEvent(self, event):
        """! Keep all format buttons accessible when the project sidebar is open."""
        super().resizeEvent(event)
        compact = event.size().width() < 625
        for label, button in self.formats.items():
            button.setText(label if compact else button.property('fullText'))

    def _date_changed(self):
        """! Keep a typed or calendar-picked date fixed until this draft is posted."""
        self._use_today = False
        self._refresh()

    def note_date(self):
        """! Use the local day at posting time unless a date was chosen explicitly."""
        day = QDate.currentDate() if self._use_today else self.date_field.date()
        return day.toString(Qt.DateFormat.ISODate)

    def draft_date(self):
        """! Only explicit input, including a cleared field, is part of a draft."""
        return None if self._use_today else self.date_field.editor.text()

    def set_draft_date(self, value):
        """! Restore the exact date text or default to today for a fresh note."""
        self._use_today = value is None
        self._show_date(QDate.currentDate().toString(self.date_field.date_format) if self._use_today else value)
        self._refresh()

    def _show_date(self, text):
        """! Display a restored date without treating it as manual input."""
        with QSignalBlocker(self.date_field):
            self.date_field.set_value(text)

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
        if self._use_today:
            # An editor left open overnight should show today's date as typing resumes.
            today = QDate.currentDate()
            if self.date_field.date() != today:
                self._show_date(today.toString(self.date_field.date_format))
        elif self.note_date() == '':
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
        After reloading, return True or the actual final line when moving a subtree.
    @param edit_line Optional callback receiving comment ID, line number and replacement text.
        Reload history and return True after a successful write.
    @param can_copy Allow both the toolbar copy command and its keyboard shortcut.
    """

    reloaded = Signal(bool)
    copied = Signal()

    def __init__(self, save_check=None, parent=None, *, reorder=None, edit_line=None, can_copy=True):
        super().__init__(parent, group_for_row=self._comment_id if reorder else None)
        self.can_copy = can_copy
        self._can_edit = edit_line is not None
        self._reorder = reorder
        self.move_requested.connect(self._move_line)
        self._save_check = save_check
        self.setAccessibleName('Saved comments')
        self.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.setWordWrap(True)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.setEditTriggers(QListWidget.EditTrigger.DoubleClicked)
        self.setItemDelegate(NoteDelegate(self, edit_line=edit_line))
        self.setStyleSheet('QListWidget::item { padding: 3px 6px; }'
                           'QListWidget::indicator:unchecked { border: 1px solid palette(link); '
                           'border-radius: 2px; width: 12px; height: 12px; }')
        self.itemChanged.connect(self._changed)

    @staticmethod
    def _comment_id(row):
        location = row.data(Qt.ItemDataRole.UserRole)
        return location[0] if location is not None and row.text().strip() else None

    def _move_line(self, source, target):
        """! Translate display rows to line numbers before the history is refreshed."""
        comment_id, line = self.item(source).data(Qt.ItemDataRole.UserRole)
        _, to_line = self.item(target).data(Qt.ItemDataRole.UserRole)
        moved = self._reorder(comment_id, line, to_line)
        if type(moved) is int:
            # Moving a whole branch can shift the destination. Zero is a valid line.
            self.setCurrentRow(source - line + moved)
        elif moved:
            self.setCurrentRow(target)

    def mouseDoubleClickEvent(self, event):
        """! Edit the row under the pointer even when it did not receive a prior click."""
        # Qt suppresses the second release over a checkbox after a real first click.
        super().mouseDoubleClickEvent(event)
        index = self.indexAt(event.position().toPoint())
        if (self.state() != self.State.EditingState and event.button() == Qt.MouseButton.LeftButton
                and index.flags() & Qt.ItemFlag.ItemIsEditable
                and event.modifiers() == Qt.KeyboardModifier.NoModifier):
            self.setCurrentIndex(index)
            # Let the delegate handle hits on a native checkbox before opening the editor.
            self.edit(index, self.EditTrigger.DoubleClicked, event)

    def load(self, entries, *, empty_text='No comments yet.'):
        """! Load (comment ID, time label, body) tuples with optional saved styles as field four."""
        with QSignalBlocker(self):
            self.clear()
            self._start_rows = {}
            for entry in entries:
                comment_id, stamp, body = entry[:3]
                styles_by_line = {}
                for span in entry[3] if len(entry) > 3 else ():
                    styles_by_line.setdefault(span['line'], []).append(span)
                self._start_rows[comment_id] = self.count()
                dated = is_dated_stamp(stamp)
                if not dated:
                    header = QListWidgetItem(stamp)
                    header.setFlags(Qt.ItemFlag.ItemIsEnabled)
                    font = header.font()
                    font.setBold(True)
                    header.setFont(font)
                    header.setForeground(self.palette().link())
                    self.addItem(header)
                lines = body.split('\n')
                for index, line in enumerate(lines):
                    depth, text = split_indent(line.rstrip('\r'))
                    checked = checkbox_state(text)
                    row = QListWidgetItem()
                    flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                    row.setData(Qt.ItemDataRole.UserRole, (comment_id, index))
                    row.setData(DEPTH_ROLE, depth)
                    row.setData(LINE_TEXT_ROLE, editable_line_text(line))
                    if index in styles_by_line:
                        row.setData(STYLE_ROLE, styles_by_line[index])
                    if text.strip():
                        tips = []
                        if self._can_edit:
                            flags |= Qt.ItemFlag.ItemIsEditable
                            tips.append('Double-click to edit. Enter saves, Esc cancels.')
                            tips.append('Tab to indent selected lines, Shift+Tab to outdent.')
                        if self._reorder and len(lines) > 1:
                            tips.append('Drag up or down to reorder lines in this update.')
                        row.setToolTip('\n'.join(tips))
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

    def resume_edit(self, comment_id, line, text, cursor, styles=None):
        """! Reopen the same line after another note changed its position in the list."""
        row = self._start_rows[comment_id]
        if self.item(row).data(DATE_ROLE) is None:
            row += 1  # Timestamp header for an undated note.
        self.setCurrentRow(row + line)
        self.editItem(self.currentItem())
        editor = self.indexWidget(self.currentIndex())
        if editor is not None:
            editor.setText(text)
            if styles is not None:
                editor.set_styles(styles)
            editor.setCursorPosition(cursor)

    def reveal_note(self, comment_id):
        """! Show the newly saved update even when its chosen date places it further down."""
        if comment_id in self._start_rows:
            self.scrollToItem(self.item(self._start_rows[comment_id]), self.ScrollHint.PositionAtTop)

    def selected_plain_text(self):
        """! Preserve indentation and display order, excluding dates, checkboxes and visual wrapping."""
        rows = sorted(self.selectedItems(), key=self.row)
        return '\n'.join('\t' * row.data(DEPTH_ROLE) + row.text() for row in rows)

    def copy_as_text(self):
        """! Copy the selected body lines as plain text when permitted."""
        if self.can_copy and self.isEnabled() and self.selectionModel().hasSelection():
            QApplication.clipboard().setText(self.selected_plain_text())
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
        button.setStyleSheet('QPushButton { padding: 2px 9px; min-height: 19px; }'
                             'QPushButton::menu-indicator { subcontrol-origin: padding; '
                             'subcontrol-position: center right; right: 6px; }')
        self.layout().addWidget(button)

    def _select_all(self):
        self._history.setFocus()
        self._history.selectAll()

    def _refresh(self):
        count = len(self._history.selectedItems())
        self._copy.setEnabled(self._history.can_copy and bool(count))
        self._status.setText(f'{count} selected' if count else self._history.accessibleName())
