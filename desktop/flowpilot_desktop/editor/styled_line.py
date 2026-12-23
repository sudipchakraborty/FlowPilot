"""! Inline saved-note editor with a local formatting preview until Enter."""

from PySide6.QtGui import QInputMethodEvent
from PySide6.QtWidgets import QLineEdit

from ..core.note_styles import edited_ranges
from ..note_formats import layout_formats


class StyledLineEdit(QLineEdit):
    """! Keep the native single-line keyboard, clipboard and text selection behavior."""

    def __init__(self, parent):
        super().__init__(parent)
        self.styles = []
        self._changed_style = False
        self._previous = ""
        self._composing = False
        self.textChanged.connect(self._text_changed)

    def load_line(self, text, line, styles):
        """! Use the original row number for persisted ranges, even in a sorted history."""
        self.line = line
        self.setText(text)
        self.set_styles(styles, changed=False)
        self.selectAll()

    def pending_styles(self):
        """! Leave ordinary text-only edits to the shared storage transformation."""
        return self.styles if self._changed_style else None

    def set_styles(self, styles, *, changed=True):
        self.styles = styles
        self._changed_style = changed
        self._preview()

    def _text_changed(self, text):
        original, self._previous = self._previous, text
        if self.styles:
            self.styles = list(edited_ranges(original, text, self.styles, self.line))
            self._preview()

    def inputMethodEvent(self, event):
        """! Leave active composition, such as phonetic input, to the system keyboard."""
        self._composing = bool(event.preeditString())
        super().inputMethodEvent(event)

    def _preview(self):
        """! Apply native display attributes without inserting text or committing a draft."""
        if self._composing:
            return
        spans = layout_formats(self.text(), self.styles)
        attributes = [QInputMethodEvent.Attribute(
            QInputMethodEvent.AttributeType.TextFormat, span.start - self.cursorPosition(), span.length, span.format
        ) for span in spans]
        super().inputMethodEvent(QInputMethodEvent("", attributes))

    def selected_range(self):
        """! Convert the native UTF-16 selection into Python character offsets."""
        if not self.hasSelectedText():
            return 0, len(self.text())
        before = self.text().encode("utf-16-le")[:2 * self.selectionStart()]
        start = len(before.decode("utf-16-le", errors="ignore"))
        return start, start + len(self.selectedText())
