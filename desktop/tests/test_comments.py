"""Exercise native comment formatting, persistence and checklist permissions."""

import os
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QToolButton

from flowpilot_desktop.core import WorkspaceError, apply_action
from flowpilot_desktop.editor import ItemDialog
from tests.test_core import perform, seed_data


class CommentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.snapshot = seed_data()

    def open_comments(self, *, can_edit=True, dispatch=None):
        def save(action):
            self.snapshot = apply_action(self.snapshot, action)
            return self.snapshot

        dialog = ItemDialog(self.snapshot, dispatch or save, item_id='first', can_edit=can_edit)
        self.addCleanup(dialog.deleteLater)
        dialog.tabs.setCurrentIndex(3)
        dialog.show()
        self.app.processEvents()
        return dialog

    def format_lines(self, dialog, name):
        buttons = [b for b in dialog.findChildren(QToolButton) if b.accessibleName() == name and b.isVisible()]
        self.assertEqual(len(buttons), 1, name)
        QTest.mouseClick(buttons[0], Qt.MouseButton.LeftButton)

    def test_enter_continues_lists_then_returns_to_text_and_control_enter_posts(self):
        dialog = self.open_comments()
        editor = dialog.comment
        editor.insertPlainText('Review <before> launch\n')
        self.format_lines(dialog, 'Checklist')
        editor.insertPlainText('Check sensor')
        QTest.keyClick(editor, Qt.Key.Key_Space, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClick(editor, Qt.Key.Key_Return)
        editor.insertPlainText('Confirm email')
        QTest.keyClick(editor, Qt.Key.Key_Return)
        QTest.keyClick(editor, Qt.Key.Key_Return)
        editor.insertPlainText('Steps\n')
        self.format_lines(dialog, 'Numbered')
        editor.insertPlainText('Start')
        QTest.keyClick(editor, Qt.Key.Key_Return)
        editor.insertPlainText('Stop')
        QTest.keyClick(editor, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.snapshot['items'][0]['comments'][0]['body'],
                         'Review <before> launch\n- [x] Check sensor\n- [ ] Confirm email\nSteps\n1. Start\n2. Stop')
        self.assertEqual(editor.toPlainText(), '')
        self.assertFalse(dialog.post_button.isEnabled())

    def test_selecting_lines_formats_only_the_selection_and_text_removes_list_style(self):
        dialog = self.open_comments()
        editor = dialog.comment
        editor.setPlainText('First\nSecond\nThird')
        cursor = editor.textCursor()
        cursor.setPosition(13, QTextCursor.MoveMode.KeepAnchor)  # Up to the start of Third.
        editor.setTextCursor(cursor)
        self.format_lines(dialog, 'Bullets')
        self.assertEqual(editor.body(), '- First\n- Second\nThird')
        active = [b.accessibleName() for b in dialog.findChildren(QToolButton) if b.isChecked() and b.isVisible()]
        self.assertIn('Bullets', active)
        self.format_lines(dialog, 'Text')
        self.assertEqual(editor.body(), 'First\nSecond\nThird')
        editor.undo()
        dialog.post_button.click()
        self.assertEqual(self.snapshot['items'][0]['comments'][0]['body'], '- First\n- Second\nThird')

    def test_ctrl_numpad_enter_posts_once(self):
        dialog = self.open_comments()
        dialog.comment.setPlainText('Ready')
        # Without shortcut handling the dialog may ask to discard the draft.
        with patch.object(dialog, '_confirm', return_value=False):
            QTest.keyClick(dialog.comment, Qt.Key.Key_Enter,
                           Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.KeypadModifier)
        self.assertEqual([row['body'] for row in self.snapshot['items'][0]['comments']], ['Ready'])

    def test_post_limit_includes_utf16_and_list_markers(self):
        dialog = self.open_comments()
        dialog.comment.setPlainText('😀' * 1997)
        self.format_lines(dialog, 'Checklist')
        self.assertTrue(dialog.post_button.isEnabled())
        QTest.keyClick(dialog.comment, Qt.Key.Key_End)
        dialog.comment.insertPlainText('!')
        self.assertFalse(dialog.post_button.isEnabled())
        QTest.keyClick(dialog.comment, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.snapshot['items'][0]['comments'], [])

    def test_empty_checklist_has_no_overlapping_placeholder_or_postable_empty_row(self):
        dialog = self.open_comments()
        self.format_lines(dialog, 'Checklist')
        self.assertFalse(dialog.comment.placeholderText())
        self.assertFalse(dialog.post_button.isEnabled())
        dialog.comment.insertPlainText('Doors')
        QTest.keyClick(dialog.comment, Qt.Key.Key_Return)
        dialog.post_button.click()
        self.assertTrue(dialog.comment.placeholderText())
        self.assertEqual(self.snapshot['items'][0]['comments'][0]['body'], '- [ ] Doors')

    def test_clicking_the_drawn_checkbox_marks_only_that_draft_line(self):
        dialog = self.open_comments()
        editor = dialog.comment
        self.format_lines(dialog, 'Checklist')
        editor.insertPlainText('Order parts\nTest latch')
        self.app.processEvents()
        text_start = editor.cursorRect(QTextCursor(editor.document().begin()))
        marker = text_start.center() - QPoint(text_start.height() // 2, 0)
        QTest.mouseClick(editor.viewport(), Qt.MouseButton.LeftButton, pos=marker)
        dialog.post_button.click()
        self.assertEqual(self.snapshot['items'][0]['comments'][0]['body'], '- [x] Order parts\n- [ ] Test latch')

    def test_long_identifier_wraps_without_expanding_other_comments(self):
        text = 'FP' * 600
        self.snapshot = perform(self.snapshot, 'addComment', id='first', body=text)
        dialog = self.open_comments()
        history = dialog.comments
        row, = history.findItems(text, Qt.MatchFlag.MatchExactly)
        self.assertGreater(history.visualItemRect(row).height(), history.fontMetrics().height() * 3)
        self.assertEqual(history.horizontalScrollBar().maximum(), 0)

    def checklist_row(self, dialog):
        matches = dialog.comments.findItems('Test latch', Qt.MatchFlag.MatchExactly)
        self.assertEqual(len(matches), 1)
        return matches[0]

    def test_check_saves_only_that_line_and_preserves_draft_and_viewer_read_only(self):
        body = 'Review\n- [ ] Test latch\n- [x] Order parts'
        self.snapshot = perform(self.snapshot, 'addComment', id='first', body=body)
        original = self.snapshot['items'][0]['comments'][0]
        self.snapshot = perform(self.snapshot, 'addComment', id='first', body='<b>Literal</b>')
        dialog = self.open_comments()
        dialog.comment.insertPlainText('Keep this draft')
        dialog.comments.setCurrentItem(self.checklist_row(dialog))
        QTest.keyClick(dialog.comments, Qt.Key.Key_Space)
        saved, latest = self.snapshot['items'][0]['comments']
        self.assertEqual(saved, {**original, 'body': 'Review\n- [x] Test latch\n- [x] Order parts'})
        self.assertEqual(latest['body'], '<b>Literal</b>')
        self.assertEqual(dialog.comment.toPlainText(), 'Keep this draft')
        viewer = self.open_comments(can_edit=False)
        row = self.checklist_row(viewer)
        self.assertEqual(row.checkState(), Qt.CheckState.Checked)
        self.assertFalse(row.flags() & Qt.ItemFlag.ItemIsUserCheckable)
        self.assertFalse(viewer.comment.isVisible() or viewer.post_button.isVisible())
        viewer.comments.setCurrentItem(row)
        QTest.keyClick(viewer.comments, Qt.Key.Key_Space)
        self.assertEqual(row.checkState(), Qt.CheckState.Checked)

    def test_failed_save_reverts_check_and_keeps_text(self):
        def reject(action):
            raise WorkspaceError('Revision changed')

        self.snapshot = perform(self.snapshot, 'addComment', id='first', body='- [ ] Test latch')
        dialog = self.open_comments(dispatch=reject)
        row = self.checklist_row(dialog)
        dialog.comments.setCurrentItem(row)
        QTest.keyClick(dialog.comments, Qt.Key.Key_Space)
        self.assertTrue(dialog.feedback.isVisible())
        self.assertEqual(row.checkState(), Qt.CheckState.Unchecked)
        dialog.comment.setPlainText('Try later')
        dialog.post_button.click()
        self.assertEqual(dialog.comment.toPlainText(), 'Try later')

    def test_only_existing_checkboxes_accept_boolean_updates(self):
        original = perform(self.snapshot, 'addComment', id='first', body='Legacy\r\n- [ ] Test latch')
        comment_id = original['items'][0]['comments'][0]['id']
        action = dict(type='setCommentCheck', id='first', commentId=comment_id, line=1, checked=True)
        for change in ({'line': 0}, {'line': True}, {'line': -1}, {'line': 2}, {'checked': 1},
                       {'id': 'second'}, {'commentId': 'not-found'}):
            with self.subTest(change=change), self.assertRaises(WorkspaceError):
                apply_action(original, {**action, **change})
        changed = apply_action(original, {**action, 'body': 'Ignore this replacement'})
        self.assertEqual(changed['items'][0]['comments'][0]['body'], 'Legacy\r\n- [x] Test latch')
        reverted = apply_action(changed, {**action, 'checked': False})
        self.assertEqual(reverted['items'][0]['comments'], original['items'][0]['comments'])
