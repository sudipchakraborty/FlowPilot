"""Exercise Qt update prompts with no network, installer, or persistent workspace."""

import os
import time
import unittest
from threading import Event, get_ident
from unittest.mock import patch

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow, QMessageBox

from flowpilot_desktop.updater import ui
from flowpilot_desktop.updater.client import Release, UpdateError
from flowpilot_desktop.updater.release import VERSION


class UpdateUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.release = Release("3.2.1")
        self.enterContext(patch.object(ui, "_packaged", return_value=True))
        self.check = self.enterContext(patch.object(ui, "check_update", return_value=self.release))
        self.browser = self.enterContext(patch.object(ui.QDesktopServices, "openUrl", return_value=True))
        self.updates = ui.UpdateController()
        self.windows = []
        self.addCleanup(self.clean_windows)

    def clean_windows(self):
        self.updates.detach()
        for window in self.windows:
            window.close()
            window.deleteLater()
        self.app.processEvents()

    def attach(self, *, show=True):
        window = QMainWindow()
        self.windows.append(window)
        menu = window.menuBar().addMenu("Help")
        self.updates.attach(window, menu)
        if show:
            window.show()
        self.action, = menu.actions()
        return window

    def wait_for(self, condition):
        deadline = time.monotonic() + 3
        while not condition() and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertTrue(condition())

    def message(self):
        self.wait_for(lambda: isinstance(self.app.activeModalWidget(), QMessageBox))
        return self.app.activeModalWidget()

    def choose(self, label):
        prompt = self.message()
        next(button for button in prompt.buttons() if button.text() == label).click()

    def test_check_after_show_once_and_defer_prompt_until_editing_finishes(self):
        first = self.attach(show=False)
        self.assertIn("Check for updates", self.action.text())
        QTest.qWait(50)
        self.check.assert_not_called()
        first.show()
        editor = QDialog(first)
        editor.setModal(True)
        editor.show()
        self.wait_for(lambda: self.check.called and self.action.isEnabled())
        self.assertIs(self.app.activeModalWidget(), editor)
        self.assertFalse(first.findChildren(QMessageBox))
        editor.accept()
        prompt = self.message()
        self.assertIn(self.release.version, prompt.text())
        self.assertEqual(prompt.escapeButton().text(), "Later")
        self.choose("Later")
        self.updates.detach()
        first.close()
        self.attach()
        QTest.qWait(100)
        self.check.assert_called_once_with(VERSION)
        self.browser.assert_not_called()
        self.action.trigger()
        self.choose("Later")
        self.assertEqual(self.check.call_count, 2)

    def test_source_build_reports_startup_status_without_requesting_an_exe(self):
        with patch.object(ui, "_packaged", return_value=False):
            self.attach()
            self.assertIn("Source update status", self.action.text())
            QTest.qWait(50)
            self.action.trigger()
            self.assertIn("Git", self.message().text())
            self.assertNotIn("packaged Windows app", self.message().text())
        self.check.assert_not_called()
        self.browser.assert_not_called()

    def test_manual_check_reports_current_and_errors_without_automatic_popup(self):
        self.check.side_effect = [UpdateError("Unavailable"), None, UpdateError("Unexpected answer")]
        self.attach()
        self.wait_for(lambda: self.check.called and self.action.isEnabled())
        self.assertIsNone(self.app.activeModalWidget())
        self.action.trigger()
        self.assertIn(VERSION, self.message().text())
        self.message().accept()
        self.action.trigger()
        self.assertIn("Unexpected answer", self.message().text())
        self.browser.assert_not_called()

    def test_result_follows_active_workspace_after_previous_window_destroyed(self):
        finish = Event()
        self.addCleanup(finish.set)
        self.check.side_effect = lambda version: finish.wait(3) and self.release
        first = self.attach()
        self.wait_for(lambda: self.check.called)
        self.windows.remove(first)
        first.deleteLater()
        QTest.qWait(40)
        finish.set()
        second = self.attach()
        self.assertIs(self.message().parent(), second)
        self.choose("Later")
        self.check.assert_called_once_with(VERSION)

    def test_download_opens_only_the_msi_link_and_keeps_the_app_open(self):
        checked = []
        self.check.side_effect = lambda version: checked.append(get_ident()) or self.release
        window = self.attach()
        self.assertIn("FlowPilot-Setup.msi", self.message().informativeText())
        self.choose("Download installer")
        self.browser.assert_called_once()
        address = self.browser.call_args.args[0].toString()
        self.assertEqual(address, "https://github.com/sudipchakraborty/flowpilot-desktop-releases"
                                  "/releases/download/v3.2.1/FlowPilot-Setup.msi")
        self.assertNotEqual(checked, [get_ident()])
        self.assertTrue(window.isVisible())
        self.assertIsNone(self.app.activeModalWidget())

    def test_missing_browser_shows_the_address(self):
        self.browser.return_value = False
        self.attach()
        self.choose("Download installer")
        self.assertIn(self.release.installer_url, self.message().text())
