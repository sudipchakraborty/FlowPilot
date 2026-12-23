"""! Project-only notes with report actions and separate in-session drafts."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QDialog, QMenu

from ..controls import button, text_label
from ..core.note_entries import note_date, note_title
from ..date_range import DateRangeDialog
from ..editor.notes import ItemNotes


def project_notes(item, field):
    """! Adapt one note collection to the shared view and report without mutating the snapshot."""
    if item is None or field == "comments":
        return item
    return {**item, "noteField": field, "comments": item.get(field, [])}


class ProgressInfoView(ItemNotes):
    """! Show the current project's notes. The host handles export and delivery.

    @param items Callable returning the latest work items for this workspace.
    @param write Optional action callback for editors and administrators.
    @param can_export Allow copying notes and exporting the saved history as a report.
    @param field Project collection used for every read, write, import and report.
    """

    export_requested = Signal(object, object)  # Optional saved line addresses and date range.
    send_requested = Signal()

    def __init__(self, items, write=None, parent=None, *, can_export=True, field="comments"):
        self.field = field
        self.title = note_title(field)

        def scoped_items():
            return (project_notes(item, field) for item in items())

        def scoped_write(action):
            return write({**action, "noteField": field}) if field != "comments" else write(action)

        super().__init__(scoped_items, scoped_write if write else None, parent, can_copy=can_export)
        self._drafts = {}
        self.layout().setContentsMargins(0, 9, 0, 0)
        self.export_button = button("Export PDF")
        self.export_button.setToolTip("Export selected text, all saved updates or updates between dates")
        menu = QMenu(self.export_button)
        self.export_button.setMenu(menu)
        self._selected_action = menu.addAction("Selected text")
        self._selected_action.triggered.connect(self._export_selection)
        menu.addAction("All").triggered.connect(lambda: self.export_requested.emit(None, None))
        menu.addAction("Between dates").triggered.connect(self._export_dates)
        self.history.itemSelectionChanged.connect(self._refresh_selection)
        self.history.reloaded.connect(self._refresh_selection)
        self.history.reloaded.connect(menu.close)
        self._refresh_selection()
        self.send_button = button("Send")
        self.send_button.setToolTip("Choose a recipient and send all saved updates as a PDF")
        self.send_button.clicked.connect(self.send_requested.emit)
        for control, allowed in ((self.export_button, can_export), (self.send_button, write is not None)):
            control.setEnabled(False)
            self.toolbar.add_button(control)
            if allowed:
                self.history.reloaded.connect(control.setEnabled)
            else:
                control.hide()
        self.draft_hint = text_label("Unsaved draft · Excluded from PDF", "muted")
        self.draft_hint.hide()
        self.composer.footer.insertWidget(1, self.draft_hint)
        self.composer.editor.textChanged.connect(self._draft_changed)
        self.feedback = text_label()
        self.feedback.setObjectName("errorText")
        self.feedback.setWordWrap(True)
        self.feedback.hide()
        self.layout().addWidget(self.feedback)
        self.composer.editor.setMaximumHeight(190)
        self.layout().setStretch(1, 3)
        self.layout().setStretch(2, 2)

    def _refresh_selection(self):
        """! Enable a selection report only when it would contain saved text."""
        self._selected_action.setEnabled(self.history.can_copy and any(
            row.text().strip() for row in self.history.selectedItems()
        ))

    def _export_selection(self):
        """! Freeze the selected line addresses before the Save As dialog opens."""
        selected = frozenset(tuple(row.data(Qt.ItemDataRole.UserRole)) for row in self.history.selectedItems())
        if selected and self._selected_action.isEnabled():
            self.export_requested.emit(selected, None)

    def _export_dates(self):
        """! Count and export by the calendar days displayed in this history."""
        project = self._current_item()
        if not project or not self.export_button.isEnabled():
            return
        dialog = DateRangeDialog((note_date(note)[0] for note in project["comments"]), self)
        self.history.reloaded.connect(dialog.reject)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.export_requested.emit(None, dialog.date_range())
        finally:
            dialog.deleteLater()

    def _draft_changed(self):
        self.draft_hint.setVisible(not self.composer.editor.document().isEmpty())

    def load(self, item):
        """! Keep each unsaved formatted note with its original project during navigation."""
        next_id = item['id'] if item else None
        if next_id != self._item_id:
            self.feedback.hide()
            editor = self.composer.editor
            day = self.composer.draft_date()
            if self._item_id and (day is not None or not editor.document().isEmpty()):
                self._drafts[self._item_id] = (editor.document().clone(self), day)
            editor.clear()
            draft, day = self._drafts.pop(next_id, (None, None))
            self.composer.set_draft_date(day)
            if draft is not None:
                draft.setParent(editor)
                draft.setDefaultFont(editor.font())
                editor.setDocument(draft)
                editor.moveCursor(QTextCursor.MoveOperation.End)
        super().load(project_notes(item, self.field))

    def clear_drafts(self):
        """! Discard local drafts before replacing this workspace with an import."""
        for document, _ in self._drafts.values():
            document.deleteLater()
        self._drafts.clear()
        self.composer.editor.clear()
        self.composer.set_draft_date(None)
