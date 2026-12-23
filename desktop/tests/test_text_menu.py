"""! Exercise selection commands inside draft and inline note editors."""

import os
import unittest

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QContextMenuEvent, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QLineEdit, QMenu, QPlainTextEdit, QTextEdit

from flowpilot_desktop.core import apply_action
from flowpilot_desktop.views.progress_info import ProgressInfoView
from tests.test_core import perform, seed_data


class TextMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.snapshot = perform(seed_data(), 'addComment', id='first', body='- [x] Check old part')

        def save(action):
            self.snapshot = apply_action(self.snapshot, action)
            return True

        self.view = ProgressInfoView(lambda: self.snapshot['items'], save)
        self.addCleanup(self.view.deleteLater)
        self.addCleanup(self.view.close)
        self.view.load(self.snapshot['items'][0])
        self.view.show()
        self.app.processEvents()

    def menu(self, editor):
        target = editor.viewport() if isinstance(editor, QTextEdit) else editor
        point = editor.cursorRect().center() if isinstance(editor, QTextEdit) else target.rect().center()
        self.app.sendEvent(target, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, target.mapToGlobal(point)))
        menu = self.app.activePopupWidget()
        self.assertIsInstance(menu, QMenu)
        self.addCleanup(self.close_popup)
        actions = {a.text().replace('&', '').split('\t')[0].rstrip('…'): a for a in menu.actions()}
        self.assertTrue({'Cut', 'Copy', 'Paste', 'Delete', 'Undo', 'Redo', 'Select All', 'Replace'} <= actions.keys(),
                        list(actions))
        return menu, actions

    def close_popup(self):
        if popup := self.app.activePopupWidget():
            popup.close()

    def replace(self, editor, value, *, accept=True, while_open=None, shortcut=False):
        observed = []

        def answer():
            dialog = self.app.activeModalWidget()
            if not dialog:
                return
            try:
                field = dialog.findChild(QLineEdit if isinstance(editor, QLineEdit) else QPlainTextEdit)
                if field is None:
                    return
                if isinstance(field, QLineEdit):
                    observed.append(field.text())
                    field.setText(value)
                else:
                    observed.append(field.toPlainText())
                    field.setPlainText(value)
                if while_open:
                    while_open()
                button = QDialogButtonBox.StandardButton.Ok if accept else QDialogButtonBox.StandardButton.Cancel
                dialog.findChild(QDialogButtonBox).button(button).click()
            finally:
                if dialog.isVisible():
                    dialog.reject()

        if shortcut:
            QTimer.singleShot(0, self.view, answer)
            QTest.keyClick(editor, Qt.Key.Key_H, Qt.KeyboardModifier.ControlModifier)
        else:
            menu, actions = self.menu(editor)
            self.assertTrue(actions['Replace'].isEnabled())
            QTimer.singleShot(0, self.view, answer)
            QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(actions['Replace']).center())
        self.app.processEvents()
        self.assertEqual(len(observed), 1)
        return observed[0]

    def inline(self):
        history = self.view.history
        QTest.mouseDClick(history.viewport(), Qt.MouseButton.LeftButton, pos=history.visualItemRect(history.item(1)).center())
        self.app.processEvents()
        editor = history.findChild(QLineEdit)
        self.assertIsNotNone(editor)
        editor.setSelection(6, 3)
        return editor

    def test_inline_replace_stays_in_the_editor_until_enter_and_supports_undo(self):
        editor = self.inline()
        before = self.snapshot
        self.assertEqual(self.replace(editor, 'new'), 'old')
        self.assertIs(self.snapshot, before)
        self.assertTrue(editor.hasFocus())
        self.assertEqual(editor.text(), 'Check new part')
        QTest.keyClick(editor, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(editor.text(), 'Check old part')
        editor.redo()
        QTest.keyClick(editor, Qt.Key.Key_Return)
        self.assertEqual(self.snapshot['items'][0]['comments'][0]['body'], '- [x] Check new part')

    def test_inline_cancel_and_multiline_input_leave_the_original_line_in_place(self):
        editor = self.inline()
        for value, accept in (('discarded', False), ('bad\npaste', True)):
            editor.setSelection(6, 3)
            self.replace(editor, value, accept=accept)
            self.assertEqual(editor.text(), 'Check old part')
            self.assertTrue(editor.hasFocus())

    def test_ctrl_h_in_inline_editor_targets_only_the_highlighted_word(self):
        editor = self.inline()
        before = self.snapshot
        self.assertEqual(self.replace(editor, 'fresh', shortcut=True), 'old')
        self.assertEqual(editor.text(), 'Check fresh part')
        self.assertIs(self.snapshot, before)

    def test_draft_replace_is_literal_preserves_list_format_and_undoes_in_one_step(self):
        editor = self.view.composer.editor
        self.view.composer.formats['Numbered'].click()
        editor.insertPlainText('Check old part')
        editor.setTextCursor(editor.document().find('old'))
        self.assertEqual(self.replace(editor, '<new>'), 'old')
        self.assertEqual(editor.body(), '1. Check <new> part')
        menu, actions = self.menu(editor)
        self.assertFalse(actions['Replace'].isEnabled())
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(actions['Undo']).center())
        self.assertEqual(editor.body(), '1. Check old part')

    def test_multiline_replace_cancels_if_the_target_changes_while_the_prompt_is_open(self):
        editor = self.view.composer.editor
        editor.setPlainText('First\nSecond')
        editor.selectAll()
        self.assertEqual(self.replace(editor, 'Other\nText'), 'First\nSecond')
        self.assertEqual(editor.toPlainText(), 'Other\nText')
        editor.selectAll()
        self.replace(editor, 'Stale', while_open=lambda: editor.moveCursor(QTextCursor.MoveOperation.End))
        self.assertEqual(editor.toPlainText(), 'Other\nText')
