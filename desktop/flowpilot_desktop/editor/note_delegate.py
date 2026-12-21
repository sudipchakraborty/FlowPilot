"""! Native wrapped note rows with an optional calendar date in the left margin."""

import re

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QFontMetrics, QPen
from PySide6.QtWidgets import QStyledItemDelegate, QStyleOptionViewItem


# Dated rows carry (first-line date label or empty string, last-line flag).
DATE_ROLE = Qt.ItemDataRole.UserRole + 1


class NoteDelegate(QStyledItemDelegate):
    """! Keep the native text, selection and checkbox aligned across all lines of an update."""

    def displayText(self, value, locale):
        """! Wrap long IDs and URLs without changing their stored or copied text."""
        text = super().displayText(value, locale)
        return re.sub(r'\S{32,}', lambda match: '\u200b'.join(match[0]), text)

    def _date_font(self):
        font = self.parent().font()
        font.setBold(True)
        return font

    def _margins(self, dated):
        if not dated:
            return 0, 0, 0
        stamp, last = dated
        width = QFontMetrics(self._date_font()).horizontalAdvance('88.88.8888:') + 20
        return width, 5 if stamp else 0, 7 if last else 0

    def _body(self, option, dated):
        if not dated:
            return option
        left, top, bottom = self._margins(dated)
        body = QStyleOptionViewItem(option)
        body.rect = option.rect.adjusted(left, top, 0, -bottom)
        return body

    def sizeHint(self, option, index):
        width = self.parent().viewport().width()
        left, top, bottom = self._margins(index.data(DATE_ROLE))
        sized = QStyleOptionViewItem(option)
        # Reserve space for the date, native row padding and a scrollbar before wrapping.
        sized.rect.setWidth(max(48, width - left - 30))
        size = super().sizeHint(sized, index)
        return QSize(min(size.width() + left, width), size.height() + top + bottom)

    def paint(self, painter, option, index):
        dated = index.data(DATE_ROLE)
        body = self._body(option, dated)
        super().paint(painter, body, index)
        if not dated:
            return
        stamp, last = dated
        painter.save()
        if stamp:
            painter.setPen(option.palette.link().color())
            painter.setFont(self._date_font())
            painter.drawText(option.rect.left() + 6, body.rect.top() + 3 + painter.fontMetrics().ascent(), stamp)
        if last:
            pen = QPen(option.palette.mid().color(), 1, Qt.PenStyle.DashLine)
            painter.setPen(pen)
            y = option.rect.bottom() - 2
            painter.drawLine(option.rect.left() + 6, y, option.rect.right() - 6, y)
        painter.restore()

    def editorEvent(self, event, model, option, index):
        """! Offset the native checkbox hit target by the same margins used when drawing."""
        return super().editorEvent(event, model, self._body(option, index.data(DATE_ROLE)), index)
