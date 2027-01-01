"""Exercise the visible startup checks and the final sync using disposable data."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QMessageBox, QProgressBar

from flowpilot_desktop.app import WorkspaceWindow
from flowpilot_desktop.core import JsonWorkspaceRepository
from flowpilot_desktop.git_sync.controller import SyncController
from flowpilot_desktop.git_sync.engine import SyncConfig
from flowpilot_desktop.updater import ui
from flowpilot_desktop.updater.release import VERSION
from tests.test_core import seed_data
from tests.test_sync_engine import TestRemote


class WorkspaceProgressTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        seed = root / "seed.json"
        seed.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.window = WorkspaceWindow(JsonWorkspaceRepository(root / "local.json", seed))
        self.window.show()
        self.addCleanup(self.window.close)
        self.directory = root / "sync"
        self.remote = TestRemote()

    def attach(self, enabled=True):
        SyncConfig("example/private", "project", enabled=enabled).save(self.directory)
        sync = SyncController(self.window, directory=self.directory, remote_factory=lambda *_: self.remote)
        self.addCleanup(sync.executor.shutdown)
        self.addCleanup(sync.shutdown)
        self.window.attach_project_sync(sync)
        return sync

    def wait_for(self, condition):
        deadline = monotonic() + 4
        while not condition() and monotonic() < deadline:
            QTest.qWait(10)
        self.assertTrue(condition())

    @staticmethod
    def visible_text(widget):
        return " ".join(label.text() for label in widget.findChildren(QLabel) if label.isVisible())

    def test_automatic_update_and_project_checks_do_not_hide_each_other(self):
        release_check, release_sync = Event(), Event()

        def wait_for_remote():
            release_sync.wait(6)
            return None

        def check_update(version):
            release_check.wait(6)
            return None

        self.remote.head = wait_for_remote
        sync = self.attach()
        self.addCleanup(release_sync.set)
        self.addCleanup(release_check.set)
        updates = ui.UpdateController([], lambda: True)
        self.addCleanup(updates.detach)
        with patch.object(ui, "_packaged", return_value=True), \
                patch.object(ui, "check_update", side_effect=check_update):
            banner = self.window.activity
            updates.attach(self.window, self.window.workspace_menu.help_menu, activity=banner.set_update)
            self.wait_for(lambda: "Checking remote project" in self.visible_text(banner))
            self.assertIn("Checking for FlowPilot updates", self.visible_text(banner))
            self.assertTrue(banner.findChild(QProgressBar).isVisible())
            self.assertIsNone(self.app.activeModalWidget())
            release_check.set()
            self.wait_for(lambda: "FlowPilot updates" not in self.visible_text(banner))
            self.assertIn("Checking remote project", self.visible_text(banner))
            release_sync.set()
            self.wait_for(lambda: not sync.busy)
            self.assertFalse(banner.isVisible())

    def test_requested_sync_shows_progress_then_result_but_automatic_checks_stay_quiet(self):
        sync, banner = self.attach(), self.window.activity
        self.wait_for(lambda: not sync.busy)
        self.assertFalse(banner.isVisible())
        sync.start()
        self.wait_for(lambda: not sync.busy)
        self.assertFalse(banner.isVisible())
        release, head = Event(), self.remote.head
        self.addCleanup(release.set)

        def wait_for_remote():
            release.wait(6)
            return head()

        with patch.object(self.remote, "head", side_effect=wait_for_remote):
            sync.check.trigger()
            self.wait_for(lambda: "Checking remote project" in self.visible_text(banner))
            self.assertTrue(banner.progress.isVisible())
            self.assertFalse(sync.check.isEnabled())
            release.set()
            self.wait_for(lambda: "Your project is synced" in self.visible_text(banner))
        self.assertFalse(banner.progress.isVisible())
        self.assertTrue(sync.check.isEnabled())
        self.assertTrue(banner._expiry.isActive())
        banner.dismiss.click()
        self.assertFalse(banner.isVisible())

    def test_sync_now_during_an_automatic_check_includes_the_latest_edit(self):
        sync, banner = self.attach(), self.window.activity
        self.wait_for(lambda: not sync.busy)
        entered, release, capture = Event(), Event(), sync.engine.snapshot.capture
        self.addCleanup(release.set)

        def wait_after_capture(*args):
            result = capture(*args)
            entered.set()
            release.wait(6)
            return result

        with patch.object(sync.engine.snapshot, "capture", side_effect=wait_after_capture):
            self.window.dispatch({"type": "updateWorkspace", "name": "First"})
            sync.start()
            self.wait_for(entered.is_set)
            self.assertFalse(banner.isVisible())
            sync.check.trigger()
            self.assertTrue(banner.progress.isVisible())
            release.set()
            self.wait_for(lambda: "Your project is synced" in self.visible_text(banner))
        self.assertFalse(sync.busy)
        self.assertEqual(sync.engine._base()["signature"], sync.engine.snapshot.signature())

    def test_failed_request_stays_visible_until_an_automatic_retry_succeeds(self):
        sync, banner = self.attach(), self.window.activity
        self.wait_for(lambda: not sync.busy)
        with patch.object(self.remote, "head", side_effect=OSError("secret")):
            sync.check.trigger()
            self.wait_for(lambda: "was not synced" in self.visible_text(banner))
        self.assertNotIn("secret", self.visible_text(banner))
        self.assertFalse(banner.progress.isVisible())
        self.assertFalse(banner._expiry.isActive())
        sync.start()
        self.wait_for(lambda: not sync.busy)
        self.assertFalse(banner.isVisible())

    def test_requested_conflict_points_to_project_sync(self):
        sync, banner = self.attach(), self.window.activity
        self.wait_for(lambda: not sync.busy)
        self.remote.latest = None
        sync.check.trigger()
        self.wait_for(lambda: "Project sync" in self.visible_text(banner))
        self.assertIn("was not synced", self.visible_text(banner))

    def test_close_keeps_ui_responsive_until_upload_and_final_check_finish(self):
        release = Event()
        push = self.remote.push

        def wait_to_upload(*args):
            release.wait(6)
            return push(*args)

        self.remote.push = wait_to_upload
        self.attach()
        self.addCleanup(release.set)
        self.wait_for(lambda: "Uploading" in self.visible_text(self.window.activity))
        self.window.dispatch({"type": "updateWorkspace", "name": "Last change"})
        self.assertFalse(self.window.close())
        dialog = self.app.activeModalWidget()
        self.assertIsInstance(dialog, QDialog)
        self.assertIn("Closing", dialog.windowTitle())
        self.assertIn("Uploading", self.visible_text(dialog))
        self.assertTrue(dialog.findChild(QProgressBar).isVisible())
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        self.assertFalse(self.window.close())
        self.assertIs(self.app.activeModalWidget(), dialog)
        release.set()
        self.wait_for(lambda: not self.window.isVisible())
        self.assertEqual(self.remote.uploads, 2)
        self.assertIsNone(self.app.activeModalWidget())

    def test_failed_exit_check_explains_when_sync_will_retry(self):
        sync = self.attach()
        self.wait_for(lambda: not sync.busy)
        with patch.object(self.remote, "head", side_effect=OSError("offline")):
            self.assertFalse(self.window.close())
            self.wait_for(lambda: isinstance(self.app.activeModalWidget(), QMessageBox))
        notice = self.app.activeModalWidget()
        self.assertIn("retry", notice.text())
        notice.accept()
        self.wait_for(lambda: not self.window.isVisible())

    def test_window_title_shows_the_version(self):
        self.assertEqual(self.window.windowTitle(), f"FlowPilot {VERSION}")

    def test_local_workspace_closes_immediately_without_transfer_messages(self):
        self.attach(enabled=False)
        self.assertFalse(self.window.activity.isVisible())
        self.assertTrue(self.window.close())
