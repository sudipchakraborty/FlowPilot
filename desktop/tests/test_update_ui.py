"""Exercise Qt update prompts with no network, installer, or persistent workspace."""

import os
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow, QMessageBox, QProgressDialog

from flowpilot_desktop.updater import ui
from flowpilot_desktop.updater.client import Release, UpdateError
from flowpilot_desktop.updater.release import VERSION


class UpdateUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.release = Release("3.2.1", 12345678, "a" * 64, "b" * 40, "mock")
        self.enterContext(patch.object(ui, "_packaged", return_value=True))
        self.check = self.enterContext(patch.object(ui, "check_update", return_value=self.release))
        self.download = self.enterContext(patch.object(ui, "download_update", return_value=self.root / "temp.exe"))
        self.launch = self.enterContext(patch.object(ui, "launch_install"))
        self.can_leave = Mock(return_value=True)
        self.arguments = ["--library", str(self.root / "library.json")]
        self.updates = ui.UpdateController(self.arguments, self.can_leave)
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
        self.download.assert_not_called()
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
        self.download.assert_not_called()

    def test_manual_check_reports_current_and_errors_without_automatic_popup(self):
        self.check.side_effect = [UpdateError("Unavailable"), None, UpdateError("Invalid signature")]
        self.attach()
        self.wait_for(lambda: self.check.called and self.action.isEnabled())
        self.assertIsNone(self.app.activeModalWidget())
        self.action.trigger()
        self.assertIn(VERSION, self.message().text())
        self.message().accept()
        self.action.trigger()
        self.assertIn("Invalid signature", self.message().text())
        self.download.assert_not_called()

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

    def test_declining_stop_sharing_leaves_current_application_open(self):
        self.can_leave.return_value = False
        window = self.attach()
        self.choose("Update now")
        self.can_leave.assert_called_once_with()
        self.assertTrue(window.isVisible())
        self.download.assert_not_called()

    def test_update_runs_in_background_and_closes_normally_after_helper_ready(self):
        finish = Event()
        self.addCleanup(finish.set)
        threads = {}
        def task(name, result):
            def run(*args):
                threads[name] = get_ident()
                return result

            return run

        self.check.side_effect = task("check", self.release)
        self.can_leave.side_effect = task("leave", True)
        self.download.side_effect = task("download", self.root / "temp.exe")

        def start_helper(*args):
            threads["launch"] = get_ident()
            finish.wait(3)

        self.launch.side_effect = start_helper
        window = self.attach()
        self.choose("Update now")
        self.wait_for(lambda: self.launch.called)
        progress = self.app.activeModalWidget()
        self.assertIsInstance(progress, QProgressDialog)
        QTest.keyClick(progress, Qt.Key.Key_Escape)
        # Session expiry dismisses the window's open editors through done().
        progress.done(QDialog.DialogCode.Rejected)
        self.assertFalse(progress.close())
        self.assertFalse(window.close())
        self.assertTrue(progress.isVisible())
        self.assertTrue(window.isVisible())
        self.assertEqual(threads["leave"], get_ident())
        for task in ("check", "download", "launch"):
            self.assertNotEqual(threads[task], get_ident())
        self.launch.assert_called_once_with(self.release, self.root / "temp.exe", Path(sys.executable), self.arguments)
        finish.set()
        self.wait_for(lambda: not window.isVisible())
        self.assertIsNone(self.app.activeModalWidget())

    def test_failed_install_disposes_download_and_keeps_window_open(self):
        self.download.return_value.write_bytes(b"staged file")
        self.launch.side_effect = UpdateError("Insufficient space")
        window = self.attach()
        self.choose("Update now")
        self.assertIn("Insufficient space", self.message().text())
        self.assertFalse(self.download.return_value.exists())
        self.assertTrue(window.isVisible())
        self.assertTrue(self.action.isEnabled())

    def test_bad_download_never_reaches_installer(self):
        self.download.side_effect = UpdateError("Incomplete download")
        window = self.attach()
        self.choose("Update now")
        self.assertIn("Incomplete download", self.message().text())
        self.assertTrue(window.isVisible())
        self.launch.assert_not_called()

    def test_detach_during_download_does_not_install_or_close_new_window(self):
        finish = Event()
        self.addCleanup(finish.set)
        file = self.root / "temp.exe"
        file.write_bytes(b"download")
        self.download.side_effect = lambda *args: finish.wait(3) and file
        first = self.attach()
        self.choose("Update now")
        self.wait_for(lambda: self.download.called)
        self.updates.detach()
        first.close()
        second = self.attach()
        finish.set()
        self.wait_for(lambda: self.action.isEnabled() and not file.exists())
        self.launch.assert_not_called()
        self.assertTrue(second.isVisible())
