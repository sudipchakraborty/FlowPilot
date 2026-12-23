"""! Selection commands and local undo history for a host-owned list of notes."""

from collections import deque

from PySide6.QtCore import QDate, QEvent, QItemSelection, QItemSelectionModel, QObject, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox

from ..core.errors import WorkspaceError
from ..core.line_selection import level_change, note_changes, pasted_note, revise_lines, selected_styles, selected_text
from .text_menu import ask_replacement


_KEYS = {"Undo": "Ctrl+Z", "Redo": "Ctrl+Y", "Cut": "Ctrl+X", "Copy": "Ctrl+C",
         "Paste": "Ctrl+V", "Delete": "Del", "Replace…": "Ctrl+H",
         "Indent": "Tab", "Outdent": "Shift+Tab", "Select all": "Ctrl+A"}


class SavedLineActions(QObject):
    """! Bind native history commands without taking shortcuts from text editors.

    @param history List with (note ID, line) addresses in its user data.
    @param current_item Callable returning the host's latest item.
    @param write Optional revision-aware action callback returning success.
    @param reload Refresh the list from committed data.
    @param move_menu Host callback adding its existing single-row move command.
    """

    def __init__(self, history, current_item, write, reload, move_menu):
        super().__init__(history)
        self.history = history
        self._current_item = current_item
        self._write = write
        self._reload = reload
        self._move_menu = move_menu
        self._undo = deque(maxlen=30)
        self._redo = deque(maxlen=30)
        self._saving = False
        self._generation = 0
        self._copied = None
        if history.can_copy:
            QApplication.clipboard().dataChanged.connect(self._clipboard_changed)
        history.reloaded.connect(self._changed)
        history.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        history.customContextMenuRequested.connect(self._menu)
        history.installEventFilter(self)

    def _clipboard_changed(self):
        """! Discard local list formatting as soon as the clipboard changes."""
        self._copied = None

    def _changed(self):
        """! Invalidate open menus and never replay old commands on a different history."""
        self._generation += 1
        if not self._saving:
            self._undo.clear()
            self._redo.clear()

    def save(self, action, *, replay=False):
        """! Record the inverse of a successful write only, including inline edits."""
        previous = self._current_item()["comments"]
        version = self._generation
        self._saving = True
        try:
            saved = self._write(action)
            if saved:
                self._reload()
        finally:
            self._saving = False
        if not saved:
            if version != self._generation:
                self._changed()
            return False
        self._generation += 1
        if not replay:
            current = self._current_item()["comments"]
            undo = note_changes(current, previous)
            if undo:
                self._undo.append((undo, note_changes(previous, current)))
                self._redo.clear()
        return True

    def _apply(self, changes, *, replay=False):
        action = {"type": "changeComments", "id": self._current_item()["id"], "changes": changes}
        return bool(changes) and self.save(action, replay=replay)

    def _selection(self):
        rows = sorted(self.history.selectedItems(), key=self.history.row)
        return [row.data(Qt.ItemDataRole.UserRole) for row in rows]

    def _level_change(self, name, locations):
        """! Only an editable selection with a valid destination can capture Tab."""
        if not locations or not self._write or not self.history.isEnabled():
            return []
        item = self._current_item()
        if not item:
            return []
        try:
            return level_change(item["comments"], locations, outdent=name == "Outdent")
        except WorkspaceError:
            return []

    def _change_level(self, name, locations):
        changes = self._level_change(name, locations)
        if not changes:
            return False
        self.apply_in_place(changes)
        return True

    def apply_in_place(self, changes):
        """! Keep selection and focus when formatting leaves all rows in the same order."""
        if not self._write or not changes:
            return False
        history = self.history
        current = history.currentRow()
        rows = [history.row(row) for row in history.selectedItems()]
        if rows and self._apply(changes):
            # This command changes neither the row count nor the display order.
            selection = QItemSelection()
            for row in rows:
                index = history.model().index(row, 0)
                selection.select(index, index)
            history.setCurrentRow(current if current in rows else min(rows), QItemSelectionModel.SelectionFlag.NoUpdate)
            history.selectionModel().select(selection, QItemSelectionModel.SelectionFlag.ClearAndSelect)
            history.setFocus()
            return True
        return False

    def _revise(self, notes, locations, text="", *, insert=False, styles=()):
        """! Reject a list that cannot be renumbered before any saved line is changed."""
        try:
            revised = revise_lines(notes, locations, text, insert=insert, styles=styles)
        except WorkspaceError as error:
            QMessageBox.warning(self.history, "Unable to change selected lines", str(error))
            return False
        return self._apply(note_changes(notes, revised))

    def _available(self, name, locations):
        if name == "Select all":
            return bool(self._current_item()["comments"])
        if name == "Copy":
            return self.history.can_copy and bool(locations)
        if not self._write:
            return False
        if name == "Undo":
            return bool(self._undo)
        if name == "Redo":
            return bool(self._redo)
        if name == "Paste":
            return bool(QApplication.clipboard().text().strip())
        if name in ("Indent", "Outdent"):
            return bool(self._level_change(name, locations))
        return bool(locations) and (name != "Cut" or self.history.can_copy)

    def _menu(self, point):
        """! Preserve a multi-selection and keep Undo available even after deleting all."""
        history = self.history
        if not self._current_item() or not (self._write or history.can_copy):
            return
        row = history.itemAt(point)
        if row is not None and row.data(Qt.ItemDataRole.UserRole) is not None:
            if not row.text().strip() and not row.isSelected():
                return
            if not row.isSelected():
                history.setCurrentItem(row)
        elif self._current_item()["comments"]:
            return
        locations = self._selection()
        generation = self._generation
        menu = QMenu(history)
        for name, keys in _KEYS.items():
            if not self._write and name not in ("Copy", "Select all"):
                continue
            if name in ("Cut", "Delete", "Indent", "Select all"):
                menu.addSeparator()
            action = menu.addAction(name)
            action.setShortcut(QKeySequence(keys))
            action.setEnabled(self._available(name, locations))
            if name == "Paste" and locations:
                action.setToolTip("Insert below the last selected line")
            action.triggered.connect(lambda checked=False, command=name: self._run(command, generation))
        if self._write and len(locations) == 1 and row.text().strip():
            menu.addSeparator()
            self._move_menu(menu, locations[0])
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(history.viewport().mapToGlobal(point))

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress and self.history.state() != self.history.State.EditingState:
            if event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
                if event.modifiers() not in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier):
                    return False
                outdent = event.key() == Qt.Key.Key_Backtab or event.modifiers() == Qt.KeyboardModifier.ShiftModifier
                return self._change_level("Outdent" if outdent else "Indent", self._selection())
            sequence = QKeySequence(event.keyCombination())
            for name, keys in _KEYS.items():
                if sequence == QKeySequence(keys):
                    self._run(name, self._generation)
                    event.accept()
                    return True
        return False

    def _run(self, name, generation):
        item = self._current_item()
        if generation != self._generation or not item or not self.history.isEnabled():
            return
        locations = self._selection()
        if name in ("Indent", "Outdent"):
            self._change_level(name, locations)
            return
        if not self._available(name, locations):
            return
        notes = item["comments"]
        if name == "Select all":
            self.history.selectAll()
        elif name in ("Undo", "Redo"):
            redo = name == "Redo"
            source, target = (self._redo, self._undo) if redo else (self._undo, self._redo)
            if self._apply(source[-1][int(redo)], replay=True):
                target.append(source.pop())
        elif name in ("Copy", "Cut"):
            plain = self.history.selected_plain_text()
            raw = selected_text(notes, locations, markers=True)
            styles = selected_styles(notes, locations)
            if name == "Cut" and not self._revise(notes, locations):
                return
            # Keep styles and list markers in this panel only, with no rich clipboard payload.
            QApplication.clipboard().setText(plain)
            self._copied = (plain, raw, styles)
            self.history.copied.emit()
        elif name == "Paste":
            text = QApplication.clipboard().text()
            styles = ()
            if self._copied and text == self._copied[0]:
                _, text, styles = self._copied
            if locations:
                self._revise(notes, locations, text, insert=True, styles=styles)
            else:
                self.save({"type": "addComment", "id": item["id"], **pasted_note(text, styles),
                           "noteDate": QDate.currentDate().toString(Qt.DateFormat.ISODate)})
        elif name == "Delete":
            self._revise(notes, locations)
        elif name == "Replace…":
            original = selected_text(notes, locations)
            text = ask_replacement(self.history, original)
            if text is not None and text != original and generation == self._generation:
                self._revise(notes, locations, text)
