"""! Native wrapped note rows with an optional calendar date in the left margin."""

import re
from math import ceil

from PySide6.QtCore import QEvent, QPersistentModelIndex, QPointF, QSize, Qt, Signal
from PySide6.QtGui import QFontMetrics, QPen, QTextLayout, QTextOption
from PySide6.QtWidgets import QLineEdit, QStyle, QStyledItemDelegate, QStyleOptionViewItem

from ..note_formats import layout_formats
from .styled_line import StyledLineEdit
from .text_menu import install_text_menu


# Dated rows carry (first-line date label or empty string, last-line flag).
DATE_ROLE = Qt.ItemDataRole.UserRole + 1
# Original editable text excludes display-only wrapping and saved list markers.
LINE_TEXT_ROLE = Qt.ItemDataRole.UserRole + 2
# Keep structural indentation separate from the row's visible text.
DEPTH_ROLE = Qt.ItemDataRole.UserRole + 3
# Saved style offsets refer to the editable text, never to the displayed list marker.
STYLE_ROLE = Qt.ItemDataRole.UserRole + 4


class NoteDelegate(QStyledItemDelegate):
    """! Keep the native text, selection and checkbox aligned across all lines of an update."""

    editor_created = Signal(QLineEdit)

    def __init__(self, parent, *, edit_line=None):
        super().__init__(parent)
        self._edit_line = edit_line

    def createEditor(self, parent, option, index):
        """! Tie the editor to this specific row until a save or refresh replaces it."""
        editor = StyledLineEdit(parent)
        editor.line_index = QPersistentModelIndex(index)
        editor.setAccessibleName('Edit saved line')
        editor.setToolTip('Enter to save · Esc to cancel')
        editor.setStyleSheet('QLineEdit { padding: 0 4px; border-radius: 3px; }')
        install_text_menu(editor)
        self.editor_created.emit(editor)
        return editor

    def setEditorData(self, editor, index):
        editor.load_line(index.data(LINE_TEXT_ROLE), index.data(Qt.ItemDataRole.UserRole)[1],
                         index.data(STYLE_ROLE) or [])

    def updateEditorGeometry(self, editor, option, index):
        """! Leave the date column and native check indicator visible while editing."""
        editor.setFont(self.parent().font())
        body = self._body(option, index)
        rect = body.rect.adjusted(2, 0, -2, 0)
        if index.data(Qt.ItemDataRole.CheckStateRole) is not None:
            self.initStyleOption(body, index)
            check = self.parent().style().subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator,
                                                        body, self.parent())
            rect.setLeft(check.right() + 3)
        # A single wrapped URL may be taller than the entire viewport.
        editor.setGeometry(rect.intersected(self.parent().viewport().rect()))

    def setModelData(self, editor, model, index):
        """! Ignore Qt's automatic writes on focus loss. Only Enter can change a saved note."""

    def eventFilter(self, editor, event):
        """! Save through the host before closing. Leave a rejected edit open for correction."""
        if event.type() == QEvent.Type.FocusOut and any(editor.property(key) for key in (
                'replacingSelection', 'choosingColour', 'choosingCustomColour')):
            # The modal replacement field or colour picker is part of the same edit.
            return False
        if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            index = editor.line_index
            if index.isValid():
                row = index.row()
                text = editor.text()
                styles = editor.pending_styles()
                if text == index.data(LINE_TEXT_ROLE) and (styles is None or styles == (index.data(STYLE_ROLE) or [])):
                    self.closeEditor.emit(editor)
                elif self._edit_line(*index.data(Qt.ItemDataRole.UserRole), text,
                                     **({"styles": styles} if styles is not None else {})):
                    # The host has reloaded the list and released the original editor.
                    self.parent().setCurrentRow(row)
            return True
        return super().eventFilter(editor, event)

    def displayText(self, value, locale):
        """! Wrap long IDs and URLs without changing their stored or copied text."""
        text = super().displayText(value, locale)
        return re.sub(r'\S{32,}', lambda match: '\u200b'.join(match[0]), text)

    def _date_font(self):
        font = self.parent().font()
        font.setBold(True)
        return font

    def _margins(self, dated, depth=0):
        """! Align painting, wrapping, inline edits and hit tests at every zoom level."""
        stamp, last = dated or ('', False)
        width = QFontMetrics(self._date_font()).horizontalAdvance('88.88.8888:') + 20 if dated else 0
        if depth:
            step = self.parent().fontMetrics().horizontalAdvance('00. ')
            # Keep room for a checkbox and editable text in narrow or deeply nested rows.
            available = max(0, self.parent().viewport().width() - width - 100)
            width += min(depth * step, available)
        return width, 5 if stamp else 0, 7 if last else 0

    def _body(self, option, index):
        left, top, bottom = self._margins(index.data(DATE_ROLE), index.data(DEPTH_ROLE))
        body = QStyleOptionViewItem(option)
        body.rect = option.rect.adjusted(left, top, 0, -bottom)
        return body

    def _styled_layout(self, body, index, styles):
        """! Measure and draw identical text runs inside the native item text rectangle.

        @param body Style option with the date column and indentation already excluded.
        @param index Saved row with its display marker and unprefixed editable text.
        @param styles Format ranges relative to that editable text.
        @return Text layout, available rectangle and height in logical pixels.
        """
        self.initStyleOption(body, index)
        view = self.parent()
        style = view.style()
        # Native painting still owns the focus, selection and checkbox. Use the original
        # literal text because displayText inserts wrap hints that shift style positions.
        body.text = ''
        rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, body, view)
        margin = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, body, view) + 1
        rect.adjust(margin, 0, -margin, 0)
        text = index.data(Qt.ItemDataRole.DisplayRole)
        prefix = len(text) - len(index.data(LINE_TEXT_ROLE))
        layout = QTextLayout(text, body.font)
        layout.setFormats(layout_formats(text, styles, prefix))
        wrapping = QTextOption()
        wrapping.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(wrapping)
        layout.beginLayout()
        height = 0
        while (line := layout.createLine()).isValid():
            line.setLineWidth(max(1, rect.width()))
            line.setPosition(QPointF(0, height))
            height += ceil(line.height())
        layout.endLayout()
        return layout, rect, height

    def sizeHint(self, option, index):
        width = self.parent().viewport().width()
        if index.flags() == Qt.ItemFlag.ItemIsEnabled:
            # Legacy timestamp headers must grow with zoom just like the body rows.
            return QSize(width, self.parent().fontMetrics().height() + 14)
        left, top, bottom = self._margins(index.data(DATE_ROLE), index.data(DEPTH_ROLE))
        if styles := index.data(STYLE_ROLE):
            body = QStyleOptionViewItem(option)
            body.rect.setSize(QSize(max(1, width - left), self.parent().fontMetrics().height() + 6))
            _, rect, height = self._styled_layout(body, index, styles)
            check = self.parent().style().subElementRect(
                QStyle.SubElement.SE_ItemViewItemCheckIndicator, body, self.parent())
            padding = body.rect.height() - rect.height()
            return QSize(width, max(height, check.height()) + padding + top + bottom)
        sized = QStyleOptionViewItem(option)
        # Reserve space for the date, native row padding and a scrollbar before wrapping.
        sized.rect.setWidth(max(48, width - left - 30))
        size = super().sizeHint(sized, index)
        return QSize(min(size.width() + left, width), size.height() + top + bottom)

    def paint(self, painter, option, index):
        dated = index.data(DATE_ROLE)
        body = self._body(option, index)
        if styles := index.data(STYLE_ROLE):
            layout, rect, height = self._styled_layout(body, index, styles)
            painter.save()
            self.parent().style().drawControl(QStyle.ControlElement.CE_ItemViewItem, body, painter, self.parent())
            painter.setClipRect(body.rect, Qt.ClipOperation.IntersectClip)
            selected = body.state & QStyle.StateFlag.State_Selected
            painter.setPen((body.palette.highlightedText() if selected else body.palette.text()).color())
            layout.draw(painter, QPointF(rect.left(), rect.top() + (rect.height() - height) // 2))
            painter.restore()
        else:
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
        return super().editorEvent(event, model, self._body(option, index), index)
