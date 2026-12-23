"""Exercise native comment formatting, persistence and checklist permissions."""

import os
import unittest
from unittest.mock import patch

from PySide6.QtCore import QDate, QPoint, Qt
from PySide6.QtGui import QContextMenuEvent, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QPushButton, QTextEdit, QToolButton

from flowpilot_desktop.core import WorkspaceError, apply_action
from flowpilot_desktop.editor import ItemDialog
from flowpilot_desktop.editor.note_delegate import DATE_ROLE
from tests.test_core import perform, seed_data, work_item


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

    def test_fresh_date_follows_the_local_day_across_midnight_except_for_a_chosen_date(self):
        with patch('flowpilot_desktop.editor.comments.QDate', wraps=QDate) as clock:
            clock.currentDate.return_value = QDate(2026, 12, 23)
            dialog = self.open_comments()
            composer = dialog.notes.composer
            self.assertEqual(composer.date_field.editor.text(), '23.12.2026')
            dialog.comment.setPlainText('Late draft')
            clock.currentDate.return_value = QDate(2026, 12, 24)
            dialog.post_button.click()
            self.assertEqual(composer.date_field.editor.text(), '24.12.2026')
            composer.date_field.editor.setText('17.12.2026')
            clock.currentDate.return_value = QDate(2026, 12, 25)
            dialog.comment.setPlainText('Backdated')
            dialog.post_button.click()
            self.assertEqual([note['noteDate'] for note in self.snapshot['items'][0]['comments']],
                             ['2026-12-24', '2026-12-17'])
            self.assertEqual(composer.date_field.editor.text(), '25.12.2026')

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

    def test_sublist_rows_keep_their_depth_in_editors_checkbox_hits_and_plain_copy(self):
        body = '1. Parent\n\t1.1. Child\n\t\t- [ ] Check\n\t- Topic\n2. Last'
        self.snapshot = perform(self.snapshot, 'addComment', id='first', noteDate='2026-12-23', body=body)
        history = self.open_comments().comments
        self.assertEqual([history.item(i).text() for i in range(5)],
                         ['1. Parent', '1.1. Child', 'Check', '•  Topic', '2. Last'])
        history.selectAll()
        self.assertEqual(history.selected_plain_text(), '1. Parent\n\t1.1. Child\n\t\tCheck\n\t•  Topic\n2. Last')
        self.assertEqual(history.item(0).data(DATE_ROLE)[0], '23.12.2026:')
        history.setCurrentRow(1)
        history.editItem(history.currentItem())
        editor = history.indexWidget(history.currentIndex())
        self.assertEqual(editor.text(), 'Child')
        left = history.itemDelegate()._margins(history.item(1).data(DATE_ROLE))[0]
        self.assertGreater(editor.x(), left + 12)
        QTest.keyClick(editor, Qt.Key.Key_Escape)
        row = history.item(2)
        x = history.itemDelegate()._margins(row.data(DATE_ROLE), 2)[0]
        y = history.visualItemRect(row).center().y()
        QTest.mouseClick(history.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(left + 13, y))
        self.assertEqual(row.checkState(), Qt.CheckState.Unchecked)
        QTest.mouseClick(history.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(x + 13, y))
        self.assertEqual(row.checkState(), Qt.CheckState.Checked)
        self.assertEqual(self.snapshot['items'][0]['comments'][0]['body'], body.replace('[ ]', '[x]'))

    def test_nested_long_identifier_wraps_in_the_undated_history_for_viewers(self):
        text = 'Child' * 100
        self.snapshot = perform(self.snapshot, 'addComment', id='first', body='Parent\n\t' + text)
        history = self.open_comments(can_edit=False).comments
        row = history.item(2)
        self.assertEqual(row.text(), text)
        self.assertGreater(history.visualItemRect(row).height(), history.fontMetrics().height() * 2)
        self.assertEqual(history.horizontalScrollBar().maximum(), 0)
        history.setCurrentRow(2)
        self.assertEqual(history.selected_plain_text(), '\t' + text)

    def checklist_row(self, dialog):
        matches = dialog.comments.findItems('Test latch', Qt.MatchFlag.MatchExactly)
        self.assertEqual(len(matches), 1)
        return matches[0]

    def comment_button(self, dialog, label):
        buttons = [b for b in dialog.findChildren(QPushButton) if b.text() == label and b.isVisible()]
        self.assertEqual(len(buttons), 1, label)
        return buttons[0]

    def test_select_all_and_copy_as_text_pastes_labels_without_changing_saved_checks(self):
        body = '- [ ] Order parts\n- [X] Test latch\n\n1. Review <manual>'
        self.snapshot = perform(self.snapshot, 'addComment', id='first', body=body)
        self.snapshot = perform(self.snapshot, 'addComment', id='first', body='Newer note')
        original = self.snapshot
        dialog = self.open_comments()
        dialog.comment.setPlainText('Keep draft')
        copy = self.comment_button(dialog, 'Copy as text')
        self.assertFalse(copy.isEnabled())
        QTest.mouseClick(self.comment_button(dialog, 'Select all'), Qt.MouseButton.LeftButton)
        self.assertTrue(copy.isEnabled())
        QTest.mouseClick(copy, Qt.MouseButton.LeftButton)
        target = QTextEdit()
        target.paste()
        self.assertEqual(target.toPlainText(), 'Newer note\nOrder parts\nTest latch\n\n1. Review <manual>')
        self.assertFalse(self.app.clipboard().mimeData().hasHtml())
        self.assertIs(self.snapshot, original)
        self.assertEqual(self.checklist_row(dialog).checkState(), Qt.CheckState.Checked)
        self.assertEqual(dialog.comment.toPlainText(), 'Keep draft')

    def test_viewer_can_copy_all_with_shortcuts_without_visual_wrap_characters(self):
        link = 'https://example.test/' + 'x' * 80
        self.snapshot = perform(self.snapshot, 'addComment', id='first', body=f'- [x] Done\r\n- [ ] {link}')
        dialog = self.open_comments(can_edit=False)
        history = dialog.comments
        history.setFocus()
        QTest.keyClick(history, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(len(history.selectedItems()), 2)
        QTest.keyClick(history, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.app.clipboard().text(), f'Done\n{link}')
        self.assertTrue(self.comment_button(dialog, 'Copy as text').isEnabled())

    def test_copy_selected_rows_in_display_order_and_reset_after_post(self):
        body = '- [ ] First\n- [x] Second\n- [ ] Third'
        self.snapshot = perform(self.snapshot, 'addComment', id='first', body=body)
        dialog = self.open_comments()
        history = dialog.comments
        for row in (3, 1):
            point = history.visualItemRect(history.item(row)).center()
            QTest.mouseClick(history.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, point)
        QTest.keyClick(history, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.app.clipboard().text(), 'First\nThird')
        dialog.comment.setPlainText('New note')
        dialog.post_button.click()
        self.assertFalse(self.comment_button(dialog, 'Copy as text').isEnabled())
        QTest.keyClick(history, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.app.clipboard().text(), 'First\nThird')

    def test_empty_history_disables_copy_actions_and_leaves_draft_shortcuts_alone(self):
        dialog = self.open_comments()
        self.assertFalse(self.comment_button(dialog, 'Select all').isEnabled())
        self.assertFalse(self.comment_button(dialog, 'Copy as text').isEnabled())
        dialog.comment.setPlainText('Draft only')
        QTest.keyClick(dialog.comment, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClick(dialog.comment, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.app.clipboard().text(), 'Draft only')
        dialog.post_button.click()
        self.assertTrue(self.comment_button(dialog, 'Select all').isEnabled())

    def test_shift_drag_selects_a_range_without_reordering(self):
        self.snapshot = perform(self.snapshot, 'addComment', id='first', body='One\nTwo\nThree')
        original = self.snapshot
        history = self.open_comments().comments
        history.setCurrentRow(1)
        start = history.visualItemRect(history.item(2)).center()
        end = history.visualItemRect(history.item(3)).center()
        QTest.mousePress(history.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, start)
        QTest.mouseMove(history.viewport(), end)
        QTest.mouseRelease(history.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, end)
        self.assertIs(self.snapshot, original)
        self.assertEqual(len(history.selectedItems()), 3)

    def drag_row(self, history, source, target):
        start = history.visualItemRect(history.item(source)).center()
        end = history.visualItemRect(history.item(target)).center()
        QTest.mousePress(history.viewport(), Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(history.viewport(), end)
        QTest.mouseRelease(history.viewport(), Qt.MouseButton.LeftButton, pos=end)
        self.app.processEvents()

    def test_drag_down_and_up_keeps_draft_and_checkbox_bound_to_moved_row(self):
        body = '- [x] Test latch\n- [ ] Order parts\n- [ ] Review'
        self.snapshot = perform(self.snapshot, 'addComment', id='first', body=body)
        self.snapshot = perform(self.snapshot, 'addComment', id='first', body='Newer note')
        dialog = self.open_comments()
        history = dialog.comments
        dialog.comment.setPlainText('Keep this draft')
        dialog.fields.title.setText('Unsaved title')
        self.drag_row(history, 3, 5)
        saved, newer = self.snapshot['items'][0]['comments']
        self.assertEqual(saved['body'], '- [ ] Order parts\n- [ ] Review\n- [x] Test latch')
        self.assertEqual(newer['body'], 'Newer note')
        self.assertEqual(history.currentRow(), 5)
        self.assertTrue(history.currentItem().font().strikeOut())
        QTest.keyClick(history, Qt.Key.Key_Space)
        self.drag_row(history, 5, 3)
        self.assertEqual(self.snapshot['items'][0]['comments'][0]['body'],
                         '- [ ] Test latch\n- [ ] Order parts\n- [ ] Review')
        self.assertEqual(history.currentRow(), 3)
        self.assertEqual(dialog.comment.toPlainText(), 'Keep this draft')
        self.assertEqual(dialog.fields.title.text(), 'Unsaved title')
        reopened = self.open_comments()
        self.assertEqual(reopened.comments.item(3).text(), 'Test latch')
        self.assertEqual(reopened.comments.item(3).checkState(), Qt.CheckState.Unchecked)

    def test_drag_ignores_headers_blanks_other_comments_and_viewers(self):
        self.snapshot = perform(self.snapshot, 'addComment', id='first', body='Original')
        self.snapshot = perform(self.snapshot, 'addComment', id='first', body='Text\n\n- A bullet')
        original = self.snapshot
        history = self.open_comments().comments
        for start, end in ((0, 1), (1, 0), (2, 1), (1, 2), (1, 5), (3, 3)):
            self.drag_row(history, start, end)
        self.drag_row(self.open_comments(can_edit=False).comments, 3, 1)
        self.assertIs(self.snapshot, original)
        self.assertEqual(history.item(1).text(), 'Text')
        self.assertEqual(history.item(3).text(), '•  A bullet')

    def test_rejected_drag_keeps_original_rows_and_reports_error(self):
        def reject(action):
            raise WorkspaceError('Workspace changed')

        self.snapshot = perform(self.snapshot, 'addComment', id='first', body='First\nSecond')
        dialog = self.open_comments(dispatch=reject)
        self.drag_row(dialog.comments, 2, 1)
        self.assertEqual(dialog.feedback.text(), 'Workspace changed')
        self.assertEqual(dialog.comments.item(1).text(), 'First')
        self.assertEqual(dialog.comments.item(2).text(), 'Second')

    def test_drag_keeps_moved_row_visible_in_long_list(self):
        body = '\n'.join(f'- Entry {number}' for number in range(100))
        self.snapshot = perform(self.snapshot, 'addComment', id='first', body=body)
        history = self.open_comments().comments
        history.scrollToItem(history.item(73), history.ScrollHint.PositionAtCenter)
        self.app.processEvents()
        self.drag_row(history, 73, 74)
        self.assertEqual(history.item(74).text(), '•  Entry 72')
        self.assertTrue(history.viewport().rect().contains(history.visualItemRect(history.item(74)).center()))

    def test_drag_scrolls_at_edge_but_releasing_outside_cancels(self):
        body = '\n'.join(f'Entry {number}' for number in range(100))
        self.snapshot = perform(self.snapshot, 'addComment', id='first', body=body)
        original = self.snapshot
        history = self.open_comments().comments
        viewport = history.viewport()
        start = history.visualItemRect(history.item(1)).center()
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(viewport, QPoint(start.x(), viewport.height() - 2))
        QTest.qWait(250)
        self.assertGreater(history.verticalScrollBar().value(), 0)
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=QPoint(start.x(), viewport.height() + 8))
        self.assertIs(self.snapshot, original)

    def test_escape_cancels_drag_and_checkbox_click_still_works(self):
        self.snapshot = perform(self.snapshot, 'addComment', id='first', body='- [ ] First\n- [ ] Second')
        dialog = self.open_comments()
        history = dialog.comments
        start = history.visualItemRect(history.item(1)).center()
        end = history.visualItemRect(history.item(2)).center()
        checkbox = QPoint(13, start.y())
        QTest.mousePress(history.viewport(), Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(history.viewport(), end)
        QTest.keyClick(history, Qt.Key.Key_Escape)
        QTest.mouseRelease(history.viewport(), Qt.MouseButton.LeftButton, pos=checkbox)
        self.assertTrue(dialog.isVisible())
        self.assertEqual(self.snapshot['items'][0]['comments'][0]['body'], '- [ ] First\n- [ ] Second')
        QTest.mouseClick(history.viewport(), Qt.MouseButton.LeftButton, pos=checkbox)
        self.assertEqual(self.snapshot['items'][0]['comments'][0]['body'], '- [x] First\n- [ ] Second')

    def test_scrolling_during_drag_marks_another_comment_as_unavailable(self):
        for label in ('Older', 'Newer'):
            body = '\n'.join(f'{label} {number}' for number in range(25))
            self.snapshot = perform(self.snapshot, 'addComment', id='first', body=body)
        history = self.open_comments().comments
        viewport = history.viewport()
        start = history.visualItemRect(history.item(1)).center()
        end = history.visualItemRect(history.item(3)).center()
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(viewport, end)
        self.assertEqual(viewport.cursor().shape(), Qt.CursorShape.ClosedHandCursor)
        history.verticalScrollBar().setValue(history.verticalScrollBar().maximum())
        self.assertEqual(viewport.cursor().shape(), Qt.CursorShape.ForbiddenCursor)
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)

    def comment_menu(self, history, row):
        point = history.visualItemRect(row).center()
        viewport = history.viewport()
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, viewport.mapToGlobal(point))
        self.app.sendEvent(viewport, event)
        return self.app.activePopupWidget()

    def destinations(self, history, row):
        menu = self.comment_menu(history, row)
        self.assertIsInstance(menu, QMenu)
        move = next(action for action in menu.actions() if action.text() == 'Move to project')
        menu.setActiveAction(move)
        QTest.keyClick(menu, Qt.Key.Key_Right)
        projects = self.app.activePopupWidget()
        self.assertIsInstance(projects, QMenu)
        self.assertIs(projects.parentWidget(), menu)
        return projects

    def test_right_click_moves_only_the_chosen_row_and_keeps_drafts(self):
        self.snapshot['items'].append(work_item('nested project', 'FP-6', 'project', 'second'))
        self.snapshot = perform(self.snapshot, 'addComment', id='first',
                                body='Review\n- [x] Test latch\n- [ ] Order parts')
        dialog = self.open_comments()
        history = dialog.comments
        history.setCurrentRow(1)
        dialog.comment.setPlainText('Keep this draft')
        dialog.fields.title.setText('Unsaved title')
        menu = self.destinations(history, self.checklist_row(dialog))
        self.assertEqual([action.data() for action in menu.actions()], ['second', 'nested project'])
        self.assertIn('Nested Project', menu.actions()[1].text())
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(menu.actions()[1]).center())
        self.assertEqual(self.snapshot['items'][-1]['comments'][0]['body'], '- [x] Test latch')
        self.assertEqual(self.snapshot['items'][0]['comments'][0]['body'], 'Review\n- [ ] Order parts')
        self.assertEqual(dialog.comment.toPlainText(), 'Keep this draft')
        self.assertEqual(dialog.fields.title.text(), 'Unsaved title')
        self.assertFalse(history.findItems('Test latch', Qt.MatchFlag.MatchExactly))
        history.setCurrentRow(2)
        QTest.keyClick(history, Qt.Key.Key_Space)
        self.assertEqual(self.snapshot['items'][0]['comments'][0]['body'], 'Review\n- [x] Order parts')

    def test_move_excludes_header_empty_lines_and_viewers_and_keeps_row_on_error(self):
        def reject(action):
            raise WorkspaceError('Workspace changed')

        self.snapshot = perform(self.snapshot, 'addComment', id='first', body='Text\n\n- [ ] Test latch')
        viewer = self.open_comments(can_edit=False)
        menu = self.comment_menu(viewer.comments, self.checklist_row(viewer))
        self.assertTrue(any(action.text() == 'Copy' for action in menu.actions()))
        self.assertFalse(any(action.text() == 'Move to project' for action in menu.actions()))
        menu.close()
        viewer.close()
        dialog = self.open_comments(dispatch=reject)
        history = dialog.comments
        for index in (0, 2):
            self.assertIsNone(self.comment_menu(history, history.item(index)))
        menu = self.destinations(history, history.item(1))
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(menu.actions()[0]).center())
        self.assertEqual(dialog.feedback.text(), 'Workspace changed')
        self.assertEqual(history.item(1).text(), 'Text')

    def test_no_other_project_gives_no_enabled_destination(self):
        self.snapshot = perform(self.snapshot, 'deleteItem', id='second')
        self.snapshot = perform(self.snapshot, 'addComment', id='first', body='- A bullet')
        history = self.open_comments().comments
        menu = self.destinations(history, history.item(1))
        self.assertTrue(menu.actions())
        self.assertFalse(any(action.isEnabled() for action in menu.actions()))
        menu.parentWidget().close()

    def test_moving_from_a_long_list_keeps_the_following_row_in_view(self):
        body = '\n'.join(f'- [ ] Entry {number}' for number in range(100))
        self.snapshot = perform(self.snapshot, 'addComment', id='first', body=body)
        history = self.open_comments().comments
        row = history.item(73)
        history.scrollToItem(row, history.ScrollHint.PositionAtCenter)
        self.app.processEvents()
        menu = self.destinations(history, row)
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(menu.actions()[0]).center())
        self.app.processEvents()
        self.assertEqual(history.item(73).text(), 'Entry 73')
        self.assertTrue(history.viewport().rect().contains(history.visualItemRect(history.item(73)).center()))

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
