"""Exercise sync settings for publishing PCs and restored workspaces without a network."""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from PySide6.QtWidgets import QApplication, QDialog, QLabel, QMainWindow

from flowpilot_desktop.git_sync.dialog import SyncDialog
from flowpilot_desktop.git_sync.engine import SyncConfig


class SignInSharingSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def show_settings(self, config=None, *, replica=False, supported=True):
        window = QMainWindow()
        self.addCleanup(window.close)
        window.snapshot = {"workspace": {"name": "Workspace"}}
        window.repository = SimpleNamespace(account_store=object()) if supported else SimpleNamespace()
        controller = SimpleNamespace(window=window, config=config, replica=replica, configure=Mock(),
                                     busy=False, detail="Ready", conflict=None)
        form = SyncDialog(controller)
        self.addCleanup(form.close)
        form.show()
        self.app.processEvents()
        return form

    def test_new_project_requires_consent_and_shows_git_history_warning(self):
        form = self.show_settings()
        self.assertFalse(form.share_signins.isChecked())
        form.share_signins.click()
        self.assertTrue(form.share_signins.isChecked())
        self.assertTrue(form.sharing_notice.isVisible())
        self.assertIn("Git history", form.sharing_notice.text())
        self.assertIn("password verifiers", form.sharing_notice.text())
        form.repository.setText("team/data")
        form.key.setText("office")
        form.save.click()
        form.controller.configure.assert_called_once_with(
            SyncConfig("team/data", "office", share_signins=True), "", False,
        )
        self.assertEqual(form.result(), QDialog.DialogCode.Accepted)

    def test_existing_project_stays_private_until_the_admin_opts_in(self):
        config = SyncConfig("team/data", "office")
        form = self.show_settings(config)
        self.assertFalse(form.share_signins.isChecked())
        self.assertFalse(form.sharing_notice.isVisible())
        form.share_signins.click()
        self.assertTrue(form.sharing_notice.isVisible())
        form.save.click()
        form.controller.configure.assert_called_once_with(
            SyncConfig("team/data", "office", share_signins=True), "", False,
        )

    def test_shared_destination_is_fixed_until_the_revocation_is_synced(self):
        form = self.show_settings(SyncConfig("team/data", "office", share_signins=True))
        self.assertTrue(form.share_signins.isChecked())
        form.share_signins.click()
        self.assertTrue(form.repository.isReadOnly())
        self.assertTrue(form.key.isReadOnly())
        self.assertFalse(form.enabled.isEnabled())
        self.assertFalse(form.forget.isEnabled())
        self.assertTrue(form.sharing_notice.isVisible())
        form.save.click()
        form.controller.configure.assert_called_once_with(SyncConfig("team/data", "office"), "", False)

    def test_replica_can_update_interval_and_token_only(self):
        form = self.show_settings(SyncConfig("team/data", "office"), replica=True)
        self.assertFalse(form.share_signins.isVisible())
        self.assertFalse(form.sharing_notice.isVisible())
        self.assertFalse(form.enabled.isEnabled())
        self.assertTrue(form.forget.isEnabled())
        self.assertTrue(form.repository.isReadOnly())
        self.assertTrue(form.key.isReadOnly())
        self.assertTrue(form.token.isEnabled())
        self.assertTrue(form.interval.isEnabled())
        form.token.setText("new-value")
        form.interval.setCurrentIndex(form.interval.findData(10))
        form.save.click()
        form.controller.configure.assert_called_once_with(SyncConfig("team/data", "office", 10), "new-value", False)

    def test_wrapped_guidance_fits_alongside_conflict_controls(self):
        form = self.show_settings(SyncConfig("team/data", "office", share_signins=True))
        form.controller.detail = "Both versions have changes. Choose a version to keep or cancel to leave both intact."
        form.controller.conflict = SimpleNamespace(remote="available")
        form.refresh()
        self.app.processEvents()
        for label in form.findChildren(QLabel):
            if label.isVisible() and label.wordWrap():
                self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))

    def test_disabled_or_unsupported_sync_never_enables_sharing(self):
        unsupported = self.show_settings(supported=False)
        self.assertFalse(unsupported.share_signins.isVisible())
        self.assertFalse(unsupported.share_signins.isChecked())
        form = self.show_settings()
        form.repository.setText("team/data")
        form.key.setText("office")
        form.enabled.click()
        self.assertFalse(form.share_signins.isEnabled())
        form.save.click()
        form.controller.configure.assert_called_once_with(SyncConfig("team/data", "office", enabled=False), "", False)
