"""! Check saved note style geometry, native selection and checkbox interaction."""

import os
import unittest
from unittest.mock import Mock

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QFont
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QStyleOptionViewItem

from flowpilot_desktop.editor.comments import CommentHistory
from flowpilot_desktop.editor.note_delegate import DATE_ROLE, LINE_TEXT_ROLE, STYLE_ROLE


class StyledHistoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        cls.app = QApplication.instance() or QApplication([])

    def history(self, entries, **options):
        view = CommentHistory(**options)
        self.addCleanup(view.deleteLater)
        self.addCleanup(view.close)
        view.resize(580, 290)
        view.load(entries)
        view.show()
        self.app.processEvents()
        return view

    @staticmethod
    def layout_for(view, row):
        """! Inspect the actual Qt runs used to paint the visible row."""
        option = QStyleOptionViewItem()
        view.initViewItemOption(option)
        index = view.model().index(row, 0)
        option.rect = view.visualRect(index)
        delegate = view.itemDelegate()
        return delegate._styled_layout(delegate._body(option, index), index, index.data(STYLE_ROLE))

    def test_read_only_mixed_styles_start_after_markers_and_unicode_characters(self):
        text = '😀 Ready now'
        body = '\r\n'.join(prefix + text for prefix in ('1. ', '\t- ', '\t- [x] '))
        styles = [{'line': i, 'start': 2, 'end': 7, 'bold': True, 'italic': True, 'color': '#c63971'}
                  for i in range(3)]
        view = self.history([('new', '23.12.2026:', body, styles), ('old', '17.12.2026:', 'Plain')])
        view.selectAll()
        for row, marker in enumerate(('1. ', '•  ', '')):
            self.assertEqual(view.item(row).data(LINE_TEXT_ROLE), text)
            self.assertFalse(view.item(row).flags() & Qt.ItemFlag.ItemIsEditable)
            layout, _, _ = self.layout_for(view, row)
            self.assertEqual(layout.text(), marker + text)
            self.assertEqual(layout.font().strikeOut(), row == 2)
            span, = layout.formats()
            self.assertEqual((span.start, span.length), (len(marker) + 3, 5))  # Emoji spans two UTF-16 units.
            self.assertEqual(span.format.fontWeight(), QFont.Weight.Bold)
            self.assertTrue(span.format.fontItalic())
            self.assertEqual(span.format.foreground().color().name(), '#c63971')
        self.assertIsNone(view.item(3).data(STYLE_ROLE))
        self.assertEqual(view.selected_plain_text(), f'1. {text}\n\t•  {text}\n\t{text}\nPlain')

    def test_long_styled_identifiers_reflow_without_inserting_breaks_into_the_text(self):
        text = 'ABC123' * 60
        styles = [{'line': 0, 'start': 1, 'end': len(text), 'bold': True}]
        view = self.history([('key', '23.12.2026:', text, styles)])
        before = view.visualItemRect(view.item(0)).height()
        font = view.font()
        font.setPointSizeF(font.pointSizeF() + 4)
        view.setFont(font)
        view.doItemsLayout()
        layout, rect, height = self.layout_for(view, 0)
        self.assertEqual(layout.text(), text)
        self.assertGreater(layout.lineCount(), 2)
        self.assertLessEqual(height, rect.height())
        self.assertGreater(view.visualItemRect(view.item(0)).height(), before)
        self.assertEqual(view.horizontalScrollBar().maximum(), 0)

    def test_styled_checkbox_keeps_native_hit_area_and_inline_editor_gets_only_text(self):
        save = Mock(return_value=True)
        styles = [{'line': 1, 'start': 0, 'end': 5, 'italic': True}]
        view = self.history([('key', '23.12.2026:', 'Parent\n\t- [ ] Check this', styles)],
                            save_check=save, edit_line=Mock())
        row = view.item(1)
        left = view.itemDelegate()._margins(row.data(DATE_ROLE), 1)[0]
        y = view.visualItemRect(row).center().y()
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(left + 13, y))
        save.assert_called_once_with('key', 1, True)
        layout, _, _ = self.layout_for(view, 1)
        self.assertTrue(layout.font().strikeOut())
        span, = layout.formats()
        self.assertTrue(span.format.fontItalic())
        view.setCurrentRow(1)
        view.editItem(row)
        editor = view.indexWidget(view.currentIndex())
        self.assertEqual(editor.text(), 'Check this')
        self.assertGreater(editor.x(), left + 13)
