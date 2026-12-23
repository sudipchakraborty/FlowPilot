"""! Native multi-row context commands for stored progress updates and comments."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QMenu, QPlainTextEdit

from flowpilot_desktop.core import JsonWorkspaceRepository, apply_action
from flowpilot_desktop.views.progress_info import ProgressInfoView
from tests.test_core import perform, seed_data


class SavedLineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = JsonWorkspaceRepository(root / "notes.json", None)
        seed = perform(seed_data(), "addComment", id="first", noteDate="2026-12-15", body="Previous")
        seed = perform(seed, "addComment", id="first", noteDate="2026-12-17",
                       body="Start\r\n- [x] Inspect\r\n- Finish\r\nEnd")
        self.repo.data_path.write_text(json.dumps(seed), encoding="utf-8")
        self.snapshot = self.repo.read()
        self.original = self.snapshot["items"][0]["comments"]
        self.view = ProgressInfoView(lambda: self.snapshot["items"], self.save)
        self.addCleanup(self.view.deleteLater)
        self.addCleanup(self.view.close)
        self.view.resize(920, 650)
        self.view.load(self.snapshot["items"][0])
        self.view.show()
        self.app.processEvents()
        self.history = self.view.history

    def save(self, action):
        self.snapshot = self.repo.transact(self.snapshot["revision"], lambda s: apply_action(s, action))
        self.view.load(self.snapshot["items"][0])
        return True

    def notes(self):
        return self.repo.read()["items"][0]["comments"]

    def select(self, *rows):
        self.history.setFocus()
        self.history.clearSelection()
        for n in rows:
            self.history.item(n).setSelected(True)

    def menu(self, n):
        viewport = self.history.viewport()
        point = self.history.visualItemRect(self.history.item(n)).center()
        QTest.mouseClick(viewport, Qt.MouseButton.RightButton, pos=point)
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, viewport.mapToGlobal(point))
        self.app.sendEvent(viewport, event)
        menu = self.app.activePopupWidget()
        self.assertIsInstance(menu, QMenu)
        return menu

    def choose(self, n, label):
        menu = self.menu(n)
        actions = {a.text().rstrip("…"): a for a in menu.actions()}
        self.assertIn(label, actions)
        action = actions[label]
        self.assertTrue(action.isEnabled(), label)
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
        self.app.processEvents()

    def test_right_click_preserves_multi_selection_and_copy_keeps_display_order(self):
        self.select(3, 0, 1)
        menu = self.menu(1)
        self.assertEqual(len(self.history.selectedItems()), 3)
        actions = {a.text().rstrip("…"): a for a in menu.actions()}
        self.assertLessEqual({"Undo", "Redo", "Cut", "Copy", "Paste", "Delete", "Replace", "Select all"},
                             actions.keys())
        self.assertFalse(actions["Undo"].isEnabled())
        menu.close()
        self.choose(0, "Copy")
        self.assertEqual(self.app.clipboard().text(), "Start\nInspect\nEnd")
        self.assertEqual(self.notes(), self.original)

    def test_cut_paste_and_undo_restore_exact_original_notes_across_dates(self):
        self.view.composer.editor.setPlainText("Unsent draft")
        self.select(1, 2, 4)
        self.choose(2, "Cut")
        self.assertEqual(self.notes(), [{**self.original[1], "body": "Start\r\nEnd"}])
        self.assertEqual(self.snapshot["revision"], 1)
        self.assertEqual(self.app.clipboard().text(), "Inspect\n•  Finish\nPrevious")
        self.choose(0, "Paste")
        self.assertEqual(self.notes()[0]["body"].splitlines(),
                         ["Start", "- [x] Inspect", "- Finish", "Previous", "End"])
        self.choose(1, "Undo")
        self.assertEqual(self.notes(), [{**self.original[1], "body": "Start\r\nEnd"}])
        self.choose(0, "Undo")
        self.assertEqual(self.notes(), self.original)
        self.choose(0, "Redo")
        self.assertEqual(self.notes(), [{**self.original[1], "body": "Start\r\nEnd"}])
        self.assertEqual(self.view.composer.editor.body(), "Unsent draft")

    def test_replace_keeps_markers_dates_and_untouched_rows(self):
        self.select(1, 2)
        observed = []

        def answer():
            dialog = self.app.activeModalWidget()
            if dialog:
                try:
                    field = dialog.findChild(QPlainTextEdit)
                    observed.append(field.toPlainText())
                    field.setPlainText("Inspect seal\nDeliver")
                    dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
                finally:
                    if dialog.isVisible():
                        dialog.reject()

        with patch("flowpilot_desktop.editor.saved_lines.ask_replacement", return_value=None):
            self.choose(1, "Replace")
        self.assertEqual(self.notes(), self.original)
        QTimer.singleShot(10, self.view, answer)
        self.choose(1, "Replace")
        self.assertEqual(observed, ["Inspect\nFinish"])
        self.assertEqual(self.notes(), [self.original[0], {**self.original[1],
                         "body": "Start\r\n- [x] Inspect seal\r\n- Deliver\r\nEnd"}])
        self.choose(1, "Undo")
        self.assertEqual(self.notes(), self.original)

    def test_delete_everything_then_restore_even_from_empty_history(self):
        self.choose(0, "Select all")
        self.choose(2, "Delete")
        self.assertEqual(self.notes(), [])
        self.choose(0, "Undo")
        self.assertEqual(self.notes(), self.original)
        self.history.setFocus()
        QTest.keyClick(self.history, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.notes(), [])
        QTest.keyClick(self.history, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.notes(), self.original)

    def test_shortcuts_cut_and_paste_plain_text_and_undo_inline_edit_independently_of_draft(self):
        self.select(1)
        QTest.keyClick(self.history, Qt.Key.Key_X, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.notes()[1]["body"], "Start\r\n- Finish\r\nEnd")
        self.app.clipboard().setText("One\nTwo")
        self.select(0)
        QTest.keyClick(self.history, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.notes()[1]["body"].splitlines(), ["Start", "One", "Two", "- Finish", "End"])
        point = self.history.visualItemRect(self.history.item(1)).center()
        QTest.mouseDClick(self.history.viewport(), Qt.MouseButton.LeftButton, pos=point)
        editor = self.history.indexWidget(self.history.currentIndex())
        editor.setText("Edited")
        QTest.keyClick(editor, Qt.Key.Key_Return)
        self.assertEqual(self.history.item(1).text(), "Edited")
        self.choose(1, "Undo")
        self.assertEqual(self.history.item(1).text(), "One")
        self.view.composer.editor.setFocus()
        QTest.keyClicks(self.view.composer.editor, "Draft")
        QTest.keyClick(self.view.composer.editor, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.view.composer.editor.body(), "")
        self.assertEqual(self.history.item(1).text(), "One")

    def test_stale_popup_and_undo_cannot_overwrite_an_incoming_update(self):
        self.select(1)
        self.choose(1, "Delete")
        menu = self.menu(0)
        action = next(a for a in menu.actions() if a.text() == "Delete")
        self.save({"type": "addComment", "id": "first", "body": "From another user"})
        current = self.notes()
        action.trigger()
        menu.close()
        QTest.keyClick(self.history, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.notes(), current)

    def test_failed_cut_keeps_saved_lines_selection_and_previous_clipboard(self):
        self.app.clipboard().setText("Original clipboard")
        self.select(0, 1)
        with patch.object(self.view.line_actions, "_write", return_value=False):
            self.choose(1, "Cut")
        self.assertEqual(self.notes(), self.original)
        self.assertEqual(self.app.clipboard().text(), "Original clipboard")
        self.assertEqual(len(self.history.selectedItems()), 2)
        menu = self.menu(0)
        self.assertFalse(next(a for a in menu.actions() if a.text() == "Undo").isEnabled())
        menu.close()

    def test_cut_all_then_paste_creates_a_dated_note_and_ctrl_z_restores_the_originals(self):
        self.history.selectAll()
        self.choose(2, "Cut")
        self.choose(0, "Paste")
        pasted, = self.notes()
        self.assertIn("noteDate", pasted)
        self.assertEqual(pasted["body"], "Start\n- [x] Inspect\n- Finish\nEnd\nPrevious")
        for _ in range(2):
            QTest.keyClick(self.history, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.notes(), self.original)

    def test_internal_cut_paste_carries_style_ranges_and_undo_while_clipboard_stays_plain(self):
        red = {"line": 1, "start": 2, "end": 6, "color": "#a83232"}
        bold = {"line": 0, "start": 0, "end": 4, "bold": True}
        italic = {"line": 3, "start": 0, "end": 3, "italic": True}
        self.save({"type": "changeComments", "id": "first", "changes": [
            {"index": i, "before": note, "after": {**note, "styles": [bold] if i == 0 else [red, italic]}}
            for i, note in enumerate(self.original)
        ]})
        before = self.notes()
        self.select(4, 1)
        self.choose(1, "Cut")
        self.assertEqual(self.app.clipboard().text(), "Inspect\nPrevious")
        self.assertFalse(self.app.clipboard().mimeData().hasHtml())
        self.assertEqual(self.notes()[0]["styles"], [{**italic, "line": 2}])
        self.choose(0, "Paste")
        pasted, = self.notes()
        self.assertEqual(pasted["body"].splitlines(), ["Start", "- [x] Inspect", "Previous", "- Finish", "End"])
        self.assertEqual(pasted["styles"], [red, {**bold, "line": 2}, {**italic, "line": 4}])
        for _ in range(2):
            QTest.keyClick(self.history, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.notes(), before)
        self.history.selectAll()
        self.choose(2, "Cut")
        self.choose(0, "Paste")
        self.assertEqual(self.notes()[0]["styles"], [red, italic, {**bold, "line": 4}])
        self.select(1)
        self.choose(1, "Copy")
        self.app.clipboard().setText("External")
        self.choose(0, "Paste")
        self.assertEqual(self.notes()[0]["body"].splitlines()[1], "External")
        self.assertEqual([s["line"] for s in self.notes()[0]["styles"]], [2, 4, 5])
