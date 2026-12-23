"""! Check keyboard indentation before a progress update or comment is posted."""

import os
import unittest

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget

from flowpilot_desktop.editor.comments import CommentEditor


class DraftOutlineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        form = QWidget()
        self.addCleanup(form.deleteLater)
        self.addCleanup(form.close)
        layout = QVBoxLayout(form)
        self.editor = CommentEditor()
        layout.addWidget(self.editor)
        self.next = QLineEdit()
        layout.addWidget(self.next)
        form.show()
        self.editor.setFocus()
        self.app.processEvents()

    def select(self, start, end=None):
        document = self.editor.document()
        cursor = QTextCursor(document.findBlockByNumber(start))
        if end is not None:
            cursor.setPosition(document.findBlockByNumber(end).position(), QTextCursor.MoveMode.KeepAnchor)
        self.editor.setTextCursor(cursor)

    def draft(self, kind='Numbered'):
        self.editor.setPlainText('A\nB\nC\nD')
        self.editor.selectAll()
        self.editor.format_lines(kind)

    def test_tab_indents_exact_selected_blocks_without_changing_their_text(self):
        self.draft()
        self.select(1, 3)
        QTest.keyClick(self.editor, Qt.Key.Key_Tab)
        expected = '1. A\n\t1.1. B\n\t1.2. C\n2. D'
        self.assertEqual(self.editor.body(), expected)
        self.assertEqual(self.editor.toPlainText(), 'A\nB\nC\nD')
        self.assertTrue(self.editor.hasFocus())
        self.assertTrue(self.editor.textCursor().hasSelection())
        child = self.editor.document().findBlockByNumber(1)
        self.assertEqual(child.textList().itemText(child), '1.1.')
        self.assertEqual(child.textList().format().indent(), 2)
        QTest.keyClick(self.editor, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.editor.body(), '1. A\n2. B\n3. C\n4. D')
        self.editor.undo()
        self.assertEqual(self.editor.body(), expected)
        self.editor.undo()
        self.assertEqual(self.editor.body(), '1. A\n2. B\n3. C\n4. D')
        self.editor.redo()
        self.assertEqual(self.editor.body(), expected)

    def test_single_list_item_moves_with_children_and_numbering_follows_parent(self):
        self.draft()
        self.select(2)
        QTest.keyClick(self.editor, Qt.Key.Key_Tab)
        self.assertEqual(self.editor.body(), '1. A\n2. B\n\t2.1. C\n3. D')
        self.select(1)
        QTest.keyClick(self.editor, Qt.Key.Key_Tab)
        self.assertEqual(self.editor.body(), '1. A\n\t1.1. B\n\t\t1.1.1. C\n2. D')
        QTest.keyClick(self.editor, Qt.Key.Key_Tab, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.editor.body(), '1. A\n2. B\n\t2.1. C\n3. D')

    def test_enter_continues_sublist_outdents_empty_list_item_and_returns_to_text(self):
        self.editor.format_lines('Numbered')
        self.editor.insertPlainText('Parent')
        QTest.keyClick(self.editor, Qt.Key.Key_Return)
        QTest.keyClick(self.editor, Qt.Key.Key_Tab)
        self.editor.insertPlainText('Child')
        QTest.keyClick(self.editor, Qt.Key.Key_Return)
        self.editor.insertPlainText('Sibling')
        QTest.keyClick(self.editor, Qt.Key.Key_Return)
        QTest.keyClick(self.editor, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)
        self.editor.insertPlainText('Next')
        QTest.keyClick(self.editor, Qt.Key.Key_Return)
        QTest.keyClick(self.editor, Qt.Key.Key_Return)
        self.editor.insertPlainText('End')
        self.assertEqual(self.editor.body(), '1. Parent\n\t1.1. Child\n\t1.2. Sibling\n2. Next\nEnd')

    def test_enter_above_parent_renumbers_its_children_in_the_same_undo_step(self):
        self.draft()
        self.select(2)
        QTest.keyClick(self.editor, Qt.Key.Key_Tab)
        original = self.editor.body()
        self.select(0)
        self.editor.moveCursor(QTextCursor.MoveOperation.EndOfBlock)
        QTest.keyClick(self.editor, Qt.Key.Key_Return)
        self.assertIn('3. B\n\t3.1. C\n4. D', self.editor.body())
        self.editor.undo()
        self.assertEqual(self.editor.body(), original)

    def test_mixed_checklist_and_bullet_markers_survive_indent(self):
        self.draft('Checklist')
        self.select(1)
        QTest.keyClick(self.editor, Qt.Key.Key_Space, Qt.KeyboardModifier.ControlModifier)
        self.select(2)
        self.editor.format_lines('Bullets')
        self.select(1, 3)
        QTest.keyClick(self.editor, Qt.Key.Key_Tab)
        self.assertEqual(self.editor.body(), '- [ ] A\n\t- [x] B\n\t- C\n- [ ] D')

    def test_plain_text_uses_indentation_only_with_selected_lines(self):
        self.editor.setPlainText('Parent\nChild\nOther')
        self.select(1, 2)
        QTest.keyClick(self.editor, Qt.Key.Key_Tab)
        self.assertEqual(self.editor.body(), 'Parent\n\tChild\nOther')
        QTest.keyClick(self.editor, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)
        self.select(1)
        QTest.keyClick(self.editor, Qt.Key.Key_Tab)
        self.assertTrue(self.next.hasFocus())
        self.assertEqual(self.editor.body(), 'Parent\nChild\nOther')
