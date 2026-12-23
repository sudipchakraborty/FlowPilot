"""! Select an inclusive range of saved updates without accessing a workspace."""

from bisect import bisect_left, bisect_right
from collections.abc import Iterable

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import QDialog, QGridLayout, QHBoxLayout, QVBoxLayout

from .controls import button, text_label
from .editor.fields import OptionalDate


class DateRangeDialog(QDialog):
    """! Pick report dates using the same format and calendars as the note editor.

    @param days ISO calendar days, one per saved update, in any order.
    @param parent Optional window that owns the dialog.
    """

    def __init__(self, days: Iterable[str], parent=None):
        super().__init__(parent)
        self._days = sorted(days)
        self.setWindowTitle("Export PDF between dates")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)
        fields = QGridLayout()
        fields.setHorizontalSpacing(16)
        fields.setVerticalSpacing(5)
        self.start = OptionalDate("From date", date_format="dd.MM.yyyy", compact=True)
        self.end = OptionalDate("To date", date_format="dd.MM.yyyy", compact=True)
        if self._days:
            for field, day in ((self.start, self._days[0]), (self.end, self._days[-1])):
                field.set_value(QDate.fromString(day, Qt.DateFormat.ISODate).toString(field.date_format))
        for column, (label, field) in enumerate((("&From", self.start), ("&To", self.end))):
            caption = text_label(label, "strong")
            caption.setBuddy(field.editor)
            fields.addWidget(caption, 0, column)
            fields.addWidget(field, 1, column)
            field.changed.connect(self._refresh)
        self.count = text_label(role="muted")
        self.feedback = text_label()
        self.feedback.setObjectName("errorText")
        # Use one status row for either a match count or a validation message.
        for message in (self.count, self.feedback):
            message.setContentsMargins(0, 6, 0, 0)
            fields.addWidget(message, 2, 0, 1, 2)
        layout.addLayout(fields)
        actions = QHBoxLayout()
        actions.addStretch()
        cancel = button("Cancel")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        self.submit = button("Export PDF…", primary=True)
        self.submit.setDefault(True)
        self.submit.clicked.connect(self.accept)
        actions.addWidget(self.submit)
        layout.addLayout(actions)
        self._refresh()
        self.start.editor.setFocus()
        self.start.editor.selectAll()

    def date_range(self) -> tuple[str, str]:
        """! Return the accepted first and last days in ISO format, both inclusive."""
        return (self.start.date().toString(Qt.DateFormat.ISODate),
                self.end.date().toString(Qt.DateFormat.ISODate))

    def _refresh(self):
        """! Count repeated days separately and block an empty or invalid report."""
        start, end = self.date_range()
        error = ""
        if not self._days:
            error = "No saved updates to export."
        elif not start or not end:
            error = "Enter both dates as DD.MM.YYYY."
        elif start > end:
            error = "End date cannot be before start date."
        else:
            total = bisect_right(self._days, end) - bisect_left(self._days, start)
            if total:
                noun = "saved update" if total == 1 else "saved updates"
                self.count.setText(f"{total} {noun} · Both dates included")
            else:
                error = "No saved updates in this range."
        self.feedback.setText(error)
        self.feedback.setVisible(bool(error))
        self.count.setVisible(not error)
        self.submit.setEnabled(not error)
