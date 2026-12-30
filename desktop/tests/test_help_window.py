"""! Exercise desktop Help through the actual menu bar with a disposable workspace."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QDialog, QLabel, QLineEdit, QPushButton, QTabBar, QToolButton,
)

from flowpilot_desktop.app import WorkspaceWindow
from flowpilot_desktop.core import JsonWorkspaceRepository
from flowpilot_desktop.help_scenes import Example
from tests.test_core import seed_data


class HelpWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        seed = root / "seed.json"
        seed.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.window = WorkspaceWindow(JsonWorkspaceRepository(root / "workspace.json", seed))
        self.addCleanup(self.window.close)
        self.window.show()
        self.app.processEvents()
        self.bar = self.window.menuBar()
        self.help_action, = [a for a in self.bar.actions() if a.text().replace("&", "") == "Help"]

    def visible_help(self):
        self.app.processEvents()
        windows = [w for w in self.window.findChildren(QDialog, "helpWindow") if w.isVisible()]
        self.assertEqual(len(windows), 1)
        return windows[0]

    def click_help(self):
        self.assertIsNone(self.help_action.menu())
        QTest.mouseClick(self.bar, Qt.MouseButton.LeftButton, pos=self.bar.actionGeometry(self.help_action).center())
        return self.visible_help()

    def test_one_click_opens_modeless_help_and_f1_reopens_it(self):
        dialog = self.click_help()
        self.assertEqual(dialog.windowTitle(), "FlowPilot Help")
        self.assertFalse(dialog.isModal())
        self.assertIs(self.click_help(), dialog)
        dialog.close()
        self.assertFalse(dialog.isVisible())
        self.window.activateWindow()
        self.app.processEvents()
        QTest.keyClick(self.window, Qt.Key.Key_F1)
        self.assertIs(self.visible_help(), dialog)
        self.window.close()
        self.assertFalse(dialog.isVisible())

    def test_walkthrough_navigation_leaves_the_current_project_unchanged(self):
        self.window.open_project("second")
        before = self.window.repository.read()
        dialog = self.click_help()
        tabs = dialog.findChild(QTabBar, "helpTabs")
        self.assertEqual([tabs.tabText(i) for i in range(tabs.count())], ["Getting started", "Help topics", "FAQ"])
        self.assertEqual(tabs.currentIndex(), 0)
        steps = [dialog.findChild(QPushButton, f"step{i}") for i in range(1, 6)]
        forward = dialog.findChild(QPushButton, "nextStep")
        back = dialog.findChild(QPushButton, "previousStep")
        self.assertTrue(steps[0].isChecked())
        for step in steps[1:]:
            QTest.mouseClick(forward, Qt.MouseButton.LeftButton)
            self.assertTrue(step.isChecked())
        QTest.mouseClick(back, Qt.MouseButton.LeftButton)
        self.assertTrue(steps[3].isChecked())
        QTest.mouseClick(steps[-1], Qt.MouseButton.LeftButton)
        QTest.mouseClick(forward, Qt.MouseButton.LeftButton)
        self.assertEqual(tabs.currentIndex(), 1)
        self.assertEqual(self.window.project_id, "second")
        self.assertEqual(self.window.repository.read(), before)

    def test_search_from_faq_handles_matches_empty_results_and_clear(self):
        dialog = self.click_help()
        tabs = dialog.findChild(QTabBar, "helpTabs")
        QTest.mouseClick(tabs, Qt.MouseButton.LeftButton, pos=tabs.tabRect(2).center())
        search = dialog.findChild(QLineEdit, "helpSearch")
        QTest.keyClick(dialog, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        self.assertTrue(search.hasFocus())
        QTest.keyClicks(search, "pdf")
        rows = dialog.findChildren(QAbstractButton) + dialog.findChildren(QLabel)
        self.assertTrue(any("pdf" in row.text().casefold() for row in rows if row.isVisible()))
        search.setText("zz-no-such-help-entry")
        self.assertTrue(dialog.findChild(QLabel, "noResults").isVisible())
        search.clear()
        self.assertTrue(tabs.isVisible())
        self.assertEqual(tabs.currentIndex(), 2)

    def test_faq_answer_expands_and_collapses(self):
        dialog = self.click_help()
        tabs = dialog.findChild(QTabBar, "helpTabs")
        QTest.mouseClick(tabs, Qt.MouseButton.LeftButton, pos=tabs.tabRect(2).center())
        question = next(b for b in dialog.findChildren(QToolButton, "entryTitle")
                        if b.isVisible() and not b.isChecked())
        answer = question.parentWidget().findChild(QLabel)
        self.assertFalse(answer.isVisible())
        QTest.mouseClick(question, Qt.MouseButton.LeftButton)
        self.assertTrue(answer.isVisible())
        self.assertTrue(answer.text().strip())
        QTest.mouseClick(question, Qt.MouseButton.LeftButton)
        self.assertFalse(answer.isVisible())

    def test_search_recognizes_keyboard_punctuation_and_section_names(self):
        dialog = self.click_help()
        search = dialog.findChild(QLineEdit, "helpSearch")
        search.setText("can't edit task")
        matches = [b.text() for b in dialog.findChildren(QToolButton, "entryTitle") if b.isVisible()]
        self.assertEqual(matches, ["Why can’t I create or edit a task?"])
        search.setText("getting started")
        links = [b for b in dialog.findChildren(QPushButton) if b.isVisible() and b.text().startswith("Getting started")]
        self.assertEqual(len(links), 5)
        dialog.findChild(QTabBar, "helpTabs").setCurrentIndex(1)
        self.assertEqual(search.text(), "")

    def test_workspace_closes_its_help_window(self):
        dialog = self.click_help()
        self.window.close()
        self.app.processEvents()
        self.assertFalse(dialog.isVisible())

    def test_clicking_a_search_result_shows_the_matching_illustration(self):
        dialog = self.click_help()
        search = dialog.findChild(QLineEdit, "helpSearch")
        QTest.keyClicks(search, "export pdf")
        result, = [b for b in dialog.findChildren(QPushButton)
                   if b.isVisible() and b.text().startswith("Getting started")]
        QTest.mouseClick(result, Qt.MouseButton.LeftButton)
        self.assertEqual(search.text(), "")
        self.assertEqual(dialog.findChild(QTabBar, "helpTabs").currentIndex(), 0)
        step = dialog.findChild(QPushButton, "step5")
        self.assertTrue(step.isChecked())
        illustration, = [example for example in dialog.findChildren(Example) if example.isVisible()]
        self.assertIn(step.toolTip(), illustration.accessibleName())

    def test_existing_commands_keep_their_callbacks_and_enabled_state(self):
        update = self.bar.help_menu.addAction("Check for updates…")
        requests = []
        update.triggered.connect(lambda: requests.append("check"))
        dialog = self.click_help()
        controls = {b.defaultAction(): b for b in dialog.findChildren(QToolButton) if b.isVisible() and b.defaultAction()}
        self.assertIn("Workspace information", [action.text() for action in controls])
        self.assertIn("About FlowPilot", [action.text() for action in controls])
        update.setEnabled(False)
        self.assertFalse(controls[update].isEnabled())
        update.setEnabled(True)
        QTest.mouseClick(controls[update], Qt.MouseButton.LeftButton)
        self.assertEqual(requests, ["check"])
