"""Private repository sign-in with a disposable account store and in-memory vault."""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit

from flowpilot_desktop.collaboration.accounts import AccountStore, credentials_required
from flowpilot_desktop.connections import SignInDialog
from flowpilot_desktop.core import WorkspaceError
from tests.test_sign_in_options import _MemoryStore


class SyncedSignInFormTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = AccountStore(Path(folder.name) / "accounts.json")
        self.vault = _MemoryStore()
        self.session = SimpleNamespace(account=SimpleNamespace(username="member"))
        self.connect = Mock(return_value=(self.session, "local:restored"))

    def dialog(self, **kwargs):
        dialog = SignInDialog(
            self.store, lambda actor: actor, local_scope="local:home", local_recovery=object(),
            remembered_sign_in=self.vault, authenticate_synced=self.connect, **kwargs,
        )
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        return dialog

    def test_blank_computer_can_sign_in_without_bootstrapping_or_saving_token_as_password(self):
        dialog = self.dialog()
        self.assertTrue(dialog.repeat.isVisible())
        self.assertFalse(dialog.synced_repository.isVisible())
        dialog.synced_button.click()
        for field in (dialog.repeat, dialog.local_email, dialog.local_forgot):
            self.assertFalse(field.isVisible())
        for field in (dialog.synced_repository, dialog.synced_key, dialog.synced_token):
            self.assertTrue(field.isVisible())
        self.assertNotIn("administrator", dialog.heading.text())
        self.assertEqual(dialog.local_open.text(), "Sign in")
        self.assertEqual(dialog.synced_token.echoMode(), QLineEdit.EchoMode.Password)
        dialog.local_user.setText(" Member ")
        dialog.local_password.setText("workspace password")
        dialog.synced_repository.setText(" team/data ")
        dialog.synced_key.setText(" work ")
        dialog.synced_token.setText(" example-token ")
        dialog.local_memory.choice.setChecked(True)
        QTest.keyClick(dialog.synced_token, Qt.Key.Key_Return)
        self.connect.assert_called_once_with("Member", "workspace password", "team/data", "work", "example-token")
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertIs(dialog.session, self.session)
        self.assertFalse(self.store.has_accounts())
        self.assertEqual(self.vault.records, {"local:restored": ("member", "workspace password")})
        self.assertFalse(dialog.synced_token.text())
        self.assertFalse(dialog.local_password.text())

    def test_explicit_search_bypasses_local_match_and_retries_without_optional_fields(self):
        local = Mock()
        dialog = self.dialog(authenticate_local=local, switching=True)
        height = dialog.height()
        self.assertTrue(dialog.local_forgot.isVisible())
        dialog.synced_button.click()
        self.assertFalse(dialog.local_forgot.isVisible())
        self.assertGreater(dialog.height(), height)
        dialog.local_user.setText("member")
        dialog.local_password.setText("test credentials")
        self.connect.side_effect = credentials_required()
        dialog.local_open.click()
        self.assertIn("password", dialog.local_feedback.text())
        self.assertIn("Allow sign-in from other PCs", dialog.local_feedback.text())
        self.assertIsNone(dialog.session)
        self.assertFalse(self.vault.records)
        self.connect.side_effect = None
        dialog.local_open.click()
        self.connect.assert_called_with("member", "test credentials", "", "", "")
        self.assertIs(dialog.session, self.session)
        local.assert_not_called()

    def test_failed_local_login_points_to_a_workspace_from_another_pc(self):
        self.store.bootstrap("member", "local password")
        dialog = self.dialog()
        messages = []
        for username in ("member", "unknown"):
            dialog.local_user.setText(username)
            dialog.local_password.setText("wrong password")
            dialog.local_open.click()
            messages.append(dialog.local_feedback.text())
        self.assertIn("Open synced workspace", messages[0])
        self.assertEqual(*messages)
        self.assertIsNone(dialog.session)
        self.app.processEvents()
        feedback = dialog.local_feedback
        self.assertGreaterEqual(feedback.height(), feedback.heightForWidth(feedback.width()))

    def test_saved_local_credentials_do_not_follow_a_new_repository(self):
        self.store.bootstrap("member", "local password")
        self.vault.save("local:home", "member", "local password")
        dialog = self.dialog()
        self.assertTrue(dialog.local_password.text())
        dialog.synced_button.click()
        self.assertFalse(dialog.local_password.text())
        self.assertFalse(dialog.local_memory.choice.isChecked())
        dialog.synced_token.setText("temporary")
        dialog.synced_button.click()
        self.assertFalse(dialog.synced_token.text())
        self.assertTrue(dialog.local_forgot.isVisible())
        self.assertEqual(self.vault.load("local:home"), ("member", "local password"))

    def test_errors_and_cancellation_clear_token_and_preserve_setup(self):
        dialog = self.dialog()
        dialog.synced_button.click()
        dialog.local_user.setText("member")
        dialog.local_password.setText("correct password")
        self.connect.side_effect = OSError("example-sensitive-details")
        dialog.synced_token.setText("example-sensitive-details")
        dialog.local_open.click()
        self.assertTrue(dialog.local_feedback.text())
        self.assertNotIn("example-sensitive-details", dialog.local_feedback.text())
        self.assertFalse(dialog.synced_token.text())
        self.connect.side_effect = WorkspaceError("Could not read example-sensitive-details")
        dialog.synced_token.setText("example-sensitive-details")
        dialog.local_open.click()
        self.assertNotIn("example-sensitive-details", dialog.local_feedback.text())
        self.connect.side_effect = WorkspaceError("Open the original computer and sync.")
        dialog.local_open.click()
        self.assertIn("original computer", dialog.local_feedback.text())
        dialog.synced_button.click()
        self.assertTrue(dialog.repeat.isVisible())
        self.assertTrue(dialog.local_email.isVisible())
        self.assertEqual(dialog.local_open.text(), "Create administrator")
        self.assertFalse(dialog.local_feedback.text())
        dialog.synced_button.click()
        dialog.synced_token.setText("temporary")
        dialog.reject()
        self.assertFalse(dialog.synced_token.text())
        self.assertFalse(self.store.has_accounts())
