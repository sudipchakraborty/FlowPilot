"""Desktop project sync, using real Qt widgets and an in-memory GitHub substitute."""

import json
import os
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication, QMainWindow, QMessageBox

from flowpilot_desktop.core import WorkspaceError
from flowpilot_desktop.git_sync.controller import SyncController
from flowpilot_desktop.git_sync.credentials import GitHubCredentials
from flowpilot_desktop.git_sync.dialog import SyncDialog
from flowpilot_desktop.git_sync.engine import SyncConfig
from flowpilot_desktop.git_sync.snapshot import digest_package
from tests.test_core import seed_data
from tests.test_sync_engine import TestRemote


class ProjectSyncUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "data.json"
        self.directory = self.path.parent / "pc"
        self.window = QMainWindow()
        self.addCleanup(self.window.close)
        self.window.workspace_menu = SimpleNamespace(edit_menu=self.window.menuBar().addMenu("Edit"))
        self.window.repository = SimpleNamespace(account=SimpleNamespace(role="admin"))
        self.window.workspace_path = self.path
        self.window.snapshot = seed_data()
        self.path.write_text(json.dumps(self.window.snapshot), encoding="utf-8")
        self.remote = TestRemote()
        self.config = SyncConfig("example/private", "project", 10)

    def controller(self):
        controller = SyncController(self.window, directory=self.directory, remote_factory=lambda *_: self.remote)
        self.addCleanup(controller.executor.shutdown)
        self.addCleanup(controller.shutdown)
        return controller

    def finish(self, c):
        c.job.result(timeout=5)
        c._progress()

    def test_dialog_save_status_interval_and_disable(self):
        c = self.controller()
        self.assertFalse(c.timer.isActive())
        form = SyncDialog(c)
        form.repository.setText(self.config.repository)
        form.key.setText(self.config.key)
        form.interval.setCurrentIndex(1)
        form.token.setText("local-vault-only")
        with patch.object(GitHubCredentials, "save") as save:
            form.save.click()
            save.assert_called_once_with("local-vault-only")
        self.assertNotIn("local-vault-only", (self.directory / "settings.json").read_text())
        self.assertEqual(SyncConfig.load(self.directory), self.config)
        self.assertEqual(c.timer.interval(), 10000)
        self.finish(c)
        self.assertIn("Uploaded", c.status.text())
        self.assertIn("passwords stay on this PC", c.status.toolTip())
        c.timer.timeout.emit()
        self.finish(c)
        self.assertIn("Synced", c.status.text())
        c.configure(SyncConfig("example/private", "project", enabled=False))
        self.assertFalse(c.timer.isActive())
        self.assertFalse(c.check.isEnabled())

    def test_startup_error_recovers_and_authorization_is_live(self):
        self.config.save(self.directory)
        with patch.object(self.remote, "head", side_effect=OSError("secret")):
            c = self.controller()
            self.finish(c)
        self.assertIn("pending", c.status.text())
        self.assertNotIn("secret", c.detail)
        c.check.trigger()
        self.finish(c)
        self.assertEqual(self.remote.uploads, 1)
        self.window.repository.account.role = "editor"
        with self.assertRaises(WorkspaceError):
            c.configure(self.config)
        self.assertFalse(c.busy)

    def test_conflict_choice_can_be_cancelled_then_approved(self):
        c = self.controller()
        c.configure(self.config)
        self.finish(c)
        self.window.snapshot["workspace"]["name"] = "Edited"
        self.path.write_text(json.dumps(self.window.snapshot), encoding="utf-8")
        self.remote.latest = None
        c.start()
        self.finish(c)
        self.assertIn("conflict", c.status.text())
        form = SyncDialog(c)
        self.assertTrue(form.remote.isHidden())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            form.local.click()
        self.assertIsNone(self.remote.latest)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            form.local.click()
        self.finish(c)
        self.assertIsNotNone(self.remote.latest)
        self.assertIsNone(c.conflict)

    def test_revocation_stops_checks_and_skips_final_upload_on_close(self):
        c = self.controller()
        c.configure(self.config)
        self.finish(c)
        self.window.snapshot["workspace"]["name"] = "Pending edit"
        self.path.write_text(json.dumps(self.window.snapshot), encoding="utf-8")
        with patch.object(c.executor, "submit") as submit:
            c.revoke()
            self.assertFalse(c.timer.isActive())
            self.assertFalse(c.poll.isActive())
            self.assertFalse(c.check.isEnabled())
            self.assertFalse(c.settings_action.isEnabled())
            self.assertTrue(c.status.isHidden())
            c.start()
            self.assertFalse(c.begin_close())
            c.shutdown()
            submit.assert_not_called()

    def test_sync_rechecks_permission_at_execution_including_queued_close(self):
        c = self.controller()
        c.configure(self.config)
        self.finish(c)
        self.window.snapshot["workspace"]["name"] = "Pending edit"
        self.path.write_text(json.dumps(self.window.snapshot), encoding="utf-8")
        self.window.repository.account.role = "view"
        c.check.trigger()
        self.finish(c)
        self.assertTrue(c.begin_close())
        self.finish(c)
        self.assertEqual(self.remote.uploads, 1)

    def test_close_queues_final_local_edit_after_inflight_upload(self):
        entered, resume = threading.Event(), threading.Event()
        push = self.remote.push

        def blocked(*args):
            entered.set()
            self.assertTrue(resume.wait(timeout=5))
            return push(*args)

        self.remote.push = Mock(side_effect=blocked)
        c = self.controller()
        c.configure(SyncConfig("example/private", "project"))
        self.assertEqual(c.timer.interval(), 60000)
        self.assertTrue(entered.wait(timeout=5))
        c.start()
        self.window.snapshot["workspace"]["name"] = "Final edit"
        self.path.write_text(json.dumps(self.window.snapshot), encoding="utf-8")
        c.shutdown()
        self.assertFalse(c.timer.isActive())
        resume.set()
        c.executor.shutdown(wait=True)
        self.assertEqual(self.remote.uploads, 2)
        project = self.path.with_suffix(".flowpilot")
        self.remote.fetch(self.remote.latest, project)
        self.assertEqual(digest_package(project), c.engine.snapshot.capture(self.path.with_suffix(".local")))

    def test_visible_close_reports_inflight_upload_and_waits_for_the_final_edit_once(self):
        entered, resume = threading.Event(), threading.Event()
        push = self.remote.push

        def blocked(*args):
            entered.set()
            self.assertTrue(resume.wait(timeout=5))
            return push(*args)

        self.remote.push = blocked
        c = self.controller()
        self.addCleanup(resume.set)
        self.assertFalse(c.begin_close())  # No sync configured.
        messages, results = [], []
        c.progress_changed.connect(messages.append)
        c.close_ready.connect(results.append)
        with patch.object(self.remote, "head", wraps=self.remote.head) as head:
            c.configure(self.config)
            self.assertTrue(entered.wait(timeout=5))
            c._progress()
            self.assertIn("Uploading", messages[-1])
            self.window.snapshot["workspace"]["name"] = "Last change before close"
            self.path.write_text(json.dumps(self.window.snapshot), encoding="utf-8")
            self.assertTrue(c.begin_close())
            self.assertTrue(c.begin_close())
            self.assertFalse(c.timer.isActive())
            self.assertTrue(c.poll.isActive())
            self.assertFalse(c.settings_action.isEnabled())
            self.assertFalse(c.check.isEnabled())
            self.assertFalse(c.status.isEnabled())
            self.assertTrue(c.busy)
            self.assertEqual(results, [])
            resume.set()
            self.finish(c)
            self.assertEqual(results, [""])
            self.assertEqual(self.remote.uploads, 2)
            self.assertEqual(sum("Uploading" in message for message in messages), 2)
            self.assertFalse(c.begin_close())
            self.assertFalse(c.busy)
            self.assertFalse(c.poll.isActive())
            c.shutdown()
            self.assertEqual(head.call_count, 2)

    def test_close_reports_offline_retry_without_leaking_remote_details(self):
        self.config.save(self.directory)
        c = self.controller()
        self.finish(c)
        results = []
        c.close_ready.connect(results.append)
        with patch.object(self.remote, "head", side_effect=OSError("secret failure")):
            self.assertTrue(c.begin_close())
            self.finish(c)
        self.assertEqual(len(results), 1)
        self.assertIn("retry", results[0].lower())
        self.assertNotIn("secret", results[0])

    def test_close_reports_conflict_without_overwriting_deleted_remote(self):
        self.config.save(self.directory)
        c = self.controller()
        self.finish(c)
        results = []
        c.close_ready.connect(results.append)
        self.remote.latest = None
        self.assertTrue(c.begin_close())
        self.finish(c)
        self.assertEqual(len(results), 1)
        self.assertIn("conflict", results[0].lower())
        self.assertIsNone(self.remote.latest)

    def test_vault_is_scoped_to_workspace_and_repo_and_falls_back_to_git(self):
        vault = Mock(available=True)
        one = GitHubCredentials(self.path, "owner/first", vault=vault)
        two = GitHubCredentials(self.path, "owner/second", vault=vault)
        self.assertNotEqual(one.scope, two.scope)
        vault.load.return_value = ("github.com", "vault-credential")
        self.assertEqual(one(), "vault-credential")
        one.forget()
        vault.forget.assert_called_once_with(one.scope)
        vault.load.return_value = None
        with patch("flowpilot_desktop.git_sync.credentials.git_login", return_value="git-login"):
            self.assertEqual(one(), "git-login")
