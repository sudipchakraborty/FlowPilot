"""! Project-only notes with report actions and separate in-session drafts."""

from PySide6.QtCore import Signal
from PySide6.QtGui import QTextCursor

from ..controls import button, text_label
from ..editor.notes import ItemNotes


class ProgressInfoView(ItemNotes):
    """! Show the current project's notes. The host handles export and delivery.

    @param items Callable returning the latest work items for this workspace.
    @param write Optional action callback for editors and administrators.
    @param can_export Allow copying notes and exporting the saved history as a report.
    """

    export_requested = Signal()
    send_requested = Signal()

    def __init__(self, items, write=None, parent=None, *, can_export=True):
        super().__init__(items, write, parent, can_copy=can_export)
        self._drafts = {}
        self.layout().setContentsMargins(0, 9, 0, 0)
        self.export_button = button("Export PDF")
        self.export_button.setToolTip("Export all saved updates for this project")
        self.export_button.clicked.connect(self.export_requested.emit)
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
                editor.setDocument(draft)
                editor.moveCursor(QTextCursor.MoveOperation.End)
        super().load(item)

    def clear_drafts(self):
        """! Discard local drafts before replacing this workspace with an import."""
        for document, _ in self._drafts.values():
            document.deleteLater()
        self._drafts.clear()
        self.composer.editor.clear()
        self.composer.set_draft_date(None)
