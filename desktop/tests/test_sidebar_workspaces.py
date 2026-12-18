"""Exercise the sidebar picker with native input and disposable workspace identities."""

import os
import unittest
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from flowpilot_desktop.controls import WorkspaceSidebar


class SidebarWorkspaceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.sidebar = WorkspaceSidebar()
        self.addCleanup(self.sidebar.deleteLater)
        self.addCleanup(self.sidebar.close)
        self.sidebar.resize(220, 500)
        self.sidebar.refresh("Design", "home")
        self.sidebar.show()
        self.choices = [(Path("design"), "Design", True), (Path("review"), "Review", False)]
        self.requests = []

    def bind(self):
        self.sidebar.set_workspaces(self.choices, self.requests.append, lambda: self.requests.append("create"))
        self.app.processEvents()
        return self.sidebar.workspace_list

    def test_single_click_dispatches_the_path_and_keeps_the_active_row_on_cancel(self):
        picker = self.bind()
        self.assertFalse(self.sidebar.workspace_name.isVisible())
        self.assertEqual(picker.currentItem().text(), "Design")
        for row in (0, 1):
            point = picker.visualItemRect(picker.item(row)).center()
            QTest.mouseClick(picker.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.assertEqual(self.requests, [Path("review")])
        self.assertEqual(picker.selectedItems(), [picker.item(0)])
        self.assertTrue(self.sidebar.home.isChecked())

    def test_keyboard_browsing_waits_for_confirmation_and_refresh_renames_only_current(self):
        picker = self.bind()
        picker.setFocus()
        QTest.keyClick(picker, Qt.Key.Key_Down)
        self.assertEqual(self.requests, [])
        self.sidebar.refresh("New design", "projects")
        self.assertEqual([picker.item(i).text() for i in range(2)], ["New design", "Review"])
        self.assertIn("New design", picker.item(0).toolTip())
        self.assertTrue(self.sidebar.projects.isChecked())
        QTest.keyClick(picker, Qt.Key.Key_Return)
        self.assertEqual(self.requests, [Path("review")])

    def test_rebinding_replaces_choices_and_callbacks_and_restores_the_single_label(self):
        self.assertTrue(self.sidebar.workspace_name.isVisible())
        picker = self.bind()
        QTest.mouseClick(self.sidebar.create_workspace_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.requests, ["create"])
        other = []
        self.sidebar.set_workspaces([(Path("new"), "Other", True)], other.append, lambda: other.append("new"))
        self.assertEqual(picker.count(), 1)
        self.assertEqual(picker.item(0).text(), "Other")
        QTest.mouseClick(self.sidebar.create_workspace_button, Qt.MouseButton.LeftButton)
        self.assertEqual(other, ["new"])
        self.assertEqual(self.requests, ["create"])
        self.sidebar.set_workspaces([], None, None)
        self.sidebar.refresh("Remote", "activity")
        self.assertTrue(self.sidebar.workspace_name.isVisible())
        self.assertEqual(self.sidebar.workspace_name.text(), "Remote")
        self.assertFalse(picker.isVisible())
        self.assertEqual(picker.count(), 0)
        self.assertFalse(self.sidebar.create_workspace_button.isVisible())

    def test_many_long_names_scroll_inside_the_short_sidebar(self):
        footer = QPushButton("Switch workspace")
        self.sidebar.layout().addWidget(footer)
        self.choices += [(Path(str(i)), "Long workspace " * 5 + str(i), False) for i in range(50)]
        picker = self.bind()
        self.assertGreater(picker.verticalScrollBar().maximum(), 0)
        self.assertFalse(picker.horizontalScrollBar().isVisible())
        self.assertIn("Long workspace", picker.item(51).toolTip())
        self.assertLessEqual(self.sidebar.height(), 500)
        self.assertLess(picker.mapTo(self.sidebar, picker.rect().bottomLeft()).y(), self.sidebar.home.y())
        self.assertLess(self.sidebar.projects.geometry().bottom(), self.sidebar.settings_button.y())
        self.assertLess(footer.geometry().bottom(), self.sidebar.height())
        QTest.keyClick(picker, Qt.Key.Key_End)
        QTest.keyClick(picker, Qt.Key.Key_Space)
        self.assertEqual(self.requests, [Path("49")])

    def test_switch_only_mode_hides_creation_and_ignores_secondary_clicks(self):
        self.sidebar.set_workspaces(self.choices, self.requests.append, None)
        self.app.processEvents()
        picker = self.sidebar.workspace_list
        self.assertTrue(picker.isVisible())
        self.assertFalse(self.sidebar.create_workspace_button.isVisible())
        self.assertFalse(self.sidebar.create_workspace_button.isEnabled())
        point = picker.visualItemRect(picker.item(1)).center()
        QTest.mouseClick(picker.viewport(), Qt.MouseButton.RightButton, pos=point)
        self.assertEqual(self.requests, [])
