"""Exercise quick edits through the List cells and real workspace storage."""

import json
import os
import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCalendarWidget, QMenu

from flowpilot_desktop.app import WorkspaceWindow
from flowpilot_desktop.core import JsonWorkspaceRepository
from tests.test_core import seed_data


class ListEditingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        snapshot = seed_data()
        snapshot["statuses"].append({"id": "review", "name": "Review", "color": "#237785"})
        seed = Path(folder.name) / "seed.json"
        seed.write_text(json.dumps(snapshot), encoding="utf-8")
        self.repo = JsonWorkspaceRepository(Path(folder.name) / "work.json", seed)
        self.window = WorkspaceWindow(self.repo)
        self.addCleanup(self.window.close)
        self.window.show()
        self.window.open_project("first")
        self.tree = self.window.views.list_view.tree
        self.app.processEvents()

    def click_cell(self, column):
        row = self.tree.topLevelItem(0).child(0).child(0)
        rect = self.tree.visualRect(self.tree.indexFromItem(row, column))
        QTest.mouseClick(self.tree.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
        return self.app.activePopupWidget()

    def choose(self, column, label):
        menu = self.click_cell(column)
        self.assertIsInstance(menu, QMenu)
        action, = [entry for entry in menu.actions() if entry.text() == label]
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())

    def nested(self):
        return next(item for item in self.repo.read()["items"] if item["id"] == "nested")

    def test_clicks_save_only_the_changed_field_of_the_clicked_item(self):
        self.tree.setCurrentItem(self.tree.topLevelItem(0))
        self.choose(2, "Unassigned")
        self.assertIsNone(self.nested()["assigneeId"])
        self.choose(2, "Avery Park")
        self.choose(3, "Urgent")
        self.window.filters.status.setCurrentIndex(self.window.filters.status.findData("todo"))
        self.choose(1, "Review")
        item = self.nested()
        self.assertEqual((item["assigneeId"], item["priority"], item["statusId"]), ("owner", "urgent", "review"))
        self.assertEqual(self.tree.topLevelItem(0).child(0).childCount(), 0)
        self.assertEqual(self.repo.read()["revision"], 4)
        self.assertEqual(self.tree.topLevelItem(0).text(3), "Medium")

    def test_due_date_can_be_cleared_and_set_again_after_the_start(self):
        self.choose(4, "Clear due date")
        self.assertIsNone(self.nested()["dueDate"])
        menu = self.click_cell(4)
        self.assertIsInstance(menu, QMenu)
        calendar = menu.findChild(QCalendarWidget)
        self.assertEqual(calendar.minimumDate(), QDate(2026, 12, 2))
        calendar.setSelectedDate(QDate(2027, 1, 12))
        self.assertTrue(calendar.isAncestorOf(self.app.focusWidget()))
        QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Return)
        self.assertEqual(self.nested()["dueDate"], "2027-01-12")
        self.assertEqual(self.tree.topLevelItem(0).child(0).child(0).text(4), "12 Jan 2027")

    def test_cancel_unchanged_values_and_viewer_clicks_do_not_save(self):
        self.choose(3, "Medium")
        QTest.keyClick(self.click_cell(1), Qt.Key.Key_Escape)
        self.assertIsNone(self.click_cell(0))
        self.assertIsNone(self.click_cell(5))
        self.window.views.list_view.set_editable(False)
        for column in (1, 2, 3, 4):
            self.assertIsNone(self.click_cell(column))
        self.assertEqual(self.repo.read()["revision"], 0)

    def test_open_picker_closes_on_refresh_permission_change_or_leaving_list(self):
        view = self.window.views.list_view
        self.assertIsInstance(self.click_cell(2), QMenu)
        self.window.refresh()
        self.assertIsNone(self.app.activePopupWidget())
        self.assertIsInstance(self.click_cell(4), QMenu)
        view.set_editable(False)
        self.assertIsNone(self.app.activePopupWidget())
        view.set_editable(True)
        self.assertIsInstance(self.click_cell(3), QMenu)
        self.window.open_projects()
        self.assertIsNone(self.app.activePopupWidget())
        self.assertEqual(self.repo.read()["revision"], 0)
