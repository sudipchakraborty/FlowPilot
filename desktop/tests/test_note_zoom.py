"""! Exercise Ctrl+wheel on native note views without touching a live library."""

import os
import unittest

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

from flowpilot_desktop.core import apply_action
from flowpilot_desktop.editor import ItemDialog
from flowpilot_desktop.editor.note_delegate import DATE_ROLE
from flowpilot_desktop.views.progress_info import ProgressInfoView
from tests.test_core import perform, seed_data


class NoteZoomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        body = "First\n- [x] Done\n- Next\n" + "\n".join(f"Task {i}" for i in range(60))
        self.snapshot = perform(seed_data(), "addComment", id="first", body=body, noteDate="2026-12-17")

    def save(self, action):
        self.snapshot = apply_action(self.snapshot, action)
        return self.snapshot

    def view(self, *, writable=True):
        view = ProgressInfoView(lambda: self.snapshot["items"], self.save if writable else None)
        self.addCleanup(view.deleteLater)
        self.addCleanup(view.close)
        view.resize(850, 550)
        view.load(self.snapshot["items"][0])
        view.show()
        self.app.processEvents()
        return view

    def wheel(self, widget, amount=120, *, ctrl=True, pos=None):
        point = pos or widget.rect().center()
        modifiers = Qt.KeyboardModifier.ControlModifier if ctrl else Qt.KeyboardModifier.NoModifier
        event = QWheelEvent(point, widget.mapToGlobal(point), QPoint(), QPoint(0, amount),
                            Qt.MouseButton.NoButton, modifiers, Qt.ScrollPhase.NoScrollPhase, False)
        self.app.sendEvent(widget, event)
        self.app.processEvents()

    def test_ctrl_wheel_zooms_history_dates_and_draft_without_changing_the_note(self):
        view = self.view()
        history, editor = view.history, view.composer.editor
        original = self.snapshot
        view.composer.formats["Numbered"].click()
        editor.insertPlainText("Draft")
        history.setCurrentRow(1)
        base = history.font().pointSizeF()
        draft_base = editor.document().defaultFont().pointSizeF()
        row = history.item(0)
        first_height = history.visualItemRect(row).height()

        def date_width():
            return history.itemDelegate()._margins(row.data(DATE_ROLE))[0]

        initial_width = date_width()
        self.wheel(history.viewport(), 360)
        self.assertGreater(history.font().pointSizeF(), base)
        self.assertGreater(date_width(), initial_width)
        self.assertGreater(history.visualItemRect(row).height(), first_height)
        self.assertGreater(editor.document().defaultFont().pointSizeF(), draft_base)
        self.assertEqual(history.currentRow(), 1)
        self.assertTrue(history.currentItem().font().strikeOut())
        self.wheel(editor.viewport(), -360)
        self.assertEqual(history.font().pointSizeF(), base)
        self.assertEqual(editor.document().defaultFont().pointSizeF(), draft_base)
        self.assertEqual(editor.body(), "1. Draft")
        self.assertIs(self.snapshot, original)

    def test_plain_wheel_scrolls_and_viewer_can_zoom_around_the_row_under_the_mouse(self):
        history = self.view(writable=False).history
        base = history.font().pointSizeF()
        viewport = history.viewport()
        self.wheel(viewport, -120, ctrl=False)
        self.assertGreater(history.verticalScrollBar().value(), 0)
        self.assertEqual(history.font().pointSizeF(), base)
        history.scrollToItem(history.item(35), history.ScrollHint.PositionAtCenter)
        point = history.visualItemRect(history.item(35)).center()
        self.wheel(viewport, 480, pos=point)
        self.assertGreater(history.font().pointSizeF(), base)
        self.assertIs(history.itemAt(point), history.item(35))
        self.wheel(viewport, -600, pos=point)
        self.assertLess(history.font().pointSizeF(), base)
        self.assertIs(history.itemAt(point), history.item(35))

    def test_zoom_during_an_inline_edit_keeps_typed_changes_and_enter_still_saves(self):
        view = self.view()
        history = view.history
        point = history.visualItemRect(history.item(1)).center()
        QTest.mouseDClick(history.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.app.processEvents()
        editor = history.findChild(QLineEdit)
        self.assertIsNotNone(editor)
        editor.setText("Checked once")
        base = editor.font().pointSizeF()
        self.wheel(editor, 360)
        self.assertGreater(editor.font().pointSizeF(), base)
        self.assertEqual(editor.font().pointSizeF(), history.font().pointSizeF())
        self.assertEqual(editor.text(), "Checked once")
        self.assertTrue(editor.hasFocus())
        QTest.keyClick(editor, Qt.Key.Key_Return)
        self.assertEqual(self.snapshot["items"][0]["comments"][0]["body"].splitlines()[1], "- [x] Checked once")

    def test_zoom_survives_draft_navigation_and_leaves_other_windows_alone(self):
        view = self.view()
        dialog = ItemDialog(self.snapshot, self.save, item_id="epic")
        self.addCleanup(dialog.deleteLater)
        dialog.tabs.setCurrentWidget(dialog.notes)
        dialog.show()
        self.app.processEvents()
        draft_base = view.composer.editor.document().defaultFont().pointSizeF()
        dialog_base = dialog.comment.document().defaultFont().pointSizeF()
        history_base = dialog.comments.font().pointSizeF()
        button_base = dialog.post_button.font().pointSizeF()
        view.composer.editor.setPlainText("Saved for later")
        view.load(self.snapshot["items"][1])
        self.wheel(view.composer.editor.viewport(), 360)
        view.load(self.snapshot["items"][0])
        self.assertEqual(view.composer.editor.body(), "Saved for later")
        self.assertGreater(view.composer.editor.document().defaultFont().pointSizeF(), draft_base)
        self.assertEqual(dialog.comments.font().pointSizeF(), history_base)
        self.wheel(dialog.comments.viewport(), -120)
        self.assertLess(dialog.comment.document().defaultFont().pointSizeF(), dialog_base)
        self.assertEqual(dialog.post_button.font().pointSizeF(), button_base)
