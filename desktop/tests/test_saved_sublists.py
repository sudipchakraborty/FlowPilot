"""! Keyboard and menu shortcuts for nesting saved progress lines."""

import json
import os
import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu

from flowpilot_desktop.core import JsonWorkspaceRepository, apply_action
from flowpilot_desktop.views.progress_info import ProgressInfoView
from tests.test_core import perform, seed_data


_FLAT = "1. Demo\n2. Links\n3. Pages\n4. Review\n5. Send"
_NESTED = "1. Demo\n\t1.1. Links\n\t1.2. Pages\n\t1.3. Review\n2. Send"


class SavedSublistTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = JsonWorkspaceRepository(root / "notes.json", None)
        self.state = perform(seed_data(), "addComment", id="first", noteDate="2026-12-23", body=_FLAT)
        self.repo.data_path.write_text(json.dumps(self.state), encoding="utf-8")
        self.open_panel()

    def open_panel(self, writable=True):
        self.view = ProgressInfoView(lambda: self.state["items"], self.save if writable else None)
        self.addCleanup(self.view.deleteLater)
        self.addCleanup(self.view.close)
        self.view.resize(900, 600)
        self.view.load(self.state["items"][0])
        self.view.show()
        self.app.processEvents()
        self.history = self.view.history

    def save(self, action):
        self.state = self.repo.transact(self.state["revision"], lambda s: apply_action(s, action))
        self.view.load(self.state["items"][0])
        return True

    def select(self, first, last=None):
        self.history.setFocus()
        self.history.setCurrentRow(first)
        if last is not None:
            point = self.history.visualItemRect(self.history.item(last)).center()
            QTest.mouseClick(self.history.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, point)

    def saved_body(self):
        return self.repo.read()["items"][0]["comments"][0]["body"]

    def test_tab_groups_a_range_and_shift_tab_reverses_it_as_one_undoable_edit(self):
        self.view.composer.editor.setPlainText("Unsent draft")
        self.select(1, 3)
        QTest.keyClick(self.history, Qt.Key.Key_Tab)
        self.assertEqual(self.saved_body(), _NESTED)
        self.assertEqual(self.state["revision"], 1)
        self.assertEqual([self.history.item(i).text() for i in range(5)], _NESTED.replace("\t", "").splitlines())
        self.assertEqual(sorted(self.history.row(r) for r in self.history.selectedItems()), [1, 2, 3])
        self.assertTrue(self.history.hasFocus())
        QTest.keyClick(self.history, Qt.Key.Key_Tab, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.saved_body(), _FLAT)
        QTest.keyClick(self.history, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.saved_body(), _NESTED)
        QTest.keyClick(self.history, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.saved_body(), _FLAT)
        self.assertEqual(self.view.composer.editor.body(), "Unsent draft")

    def test_nested_line_remains_editable_without_overwriting_its_number(self):
        self.select(1, 3)
        QTest.keyClick(self.history, Qt.Key.Key_Tab)
        self.select(2)
        QTest.keyClick(self.history, Qt.Key.Key_Tab)
        self.assertEqual(self.history.item(2).text(), "1.1.1. Pages")
        point = self.history.visualItemRect(self.history.item(2)).center()
        QTest.mouseDClick(self.history.viewport(), Qt.MouseButton.LeftButton, pos=point)
        editor = self.history.indexWidget(self.history.currentIndex())
        self.assertEqual(editor.text(), "Pages")
        editor.setText("Layout")
        QTest.keyClick(editor, Qt.Key.Key_Return)
        self.assertEqual(self.saved_body(), "1. Demo\n\t1.1. Links\n\t\t1.1.1. Layout\n\t1.2. Review\n2. Send")

    def test_dragging_parent_moves_all_children_and_keeps_the_parent_selected(self):
        self.select(1, 3)
        QTest.keyClick(self.history, Qt.Key.Key_Tab)
        start = self.history.visualItemRect(self.history.item(0)).center()
        end = self.history.visualItemRect(self.history.item(4)).center()
        QTest.mousePress(self.history.viewport(), Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(self.history.viewport(), end)
        QTest.mouseRelease(self.history.viewport(), Qt.MouseButton.LeftButton, pos=end)
        self.assertEqual(self.saved_body(), "1. Send\n2. Demo\n\t2.1. Links\n\t2.2. Pages\n\t2.3. Review")
        self.assertEqual(self.history.currentItem().text(), "2. Demo")
        QTest.keyClick(self.history, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.saved_body(), _NESTED)

    def test_context_menu_applies_indent_and_outdent_to_the_full_selection(self):
        self.select(1, 3)
        for label, expected in (("Indent", _NESTED), ("Outdent", _FLAT)):
            viewport = self.history.viewport()
            point = self.history.visualItemRect(self.history.item(2)).center()
            QTest.mouseClick(viewport, Qt.MouseButton.RightButton, pos=point)
            self.app.sendEvent(viewport, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point,
                                                          viewport.mapToGlobal(point)))
            menu = self.app.activePopupWidget()
            self.assertIsInstance(menu, QMenu)
            actions = {a.text(): a for a in menu.actions()}
            self.assertIn(label, actions)
            self.assertTrue(actions[label].isEnabled())
            QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(actions[label]).center())
            self.assertEqual(self.saved_body(), expected)

    def test_first_line_and_viewer_selection_cannot_indent(self):
        self.select(0)
        QTest.keyClick(self.history, Qt.Key.Key_Tab)
        self.assertEqual(self.state["revision"], 0)
        self.view.close()
        self.open_panel(writable=False)
        self.select(1, 3)
        QTest.keyClick(self.history, Qt.Key.Key_Tab)
        self.assertEqual(self.history.item(1).text(), "2. Links")
        self.assertEqual(self.saved_body(), _FLAT)
