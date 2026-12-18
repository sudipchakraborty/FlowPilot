import os
import tempfile
import unittest
from pathlib import Path
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QTabWidget

from flowpilot_desktop.collaboration.accounts import AccountStore
from flowpilot_desktop.collaboration.discovery import HostInfo
from flowpilot_desktop.collaboration.recovery import PasswordRecovery
from flowpilot_desktop.connections import SignInDialog
from flowpilot_desktop.core import WorkspaceError
from flowpilot_desktop.password_recovery_dialog import PasswordRecoveryDialog


class _MemoryStore:
    available = True

    def __init__(self):
        self.records = {}

    def load(self, scope):
        return self.records.get(scope)

    def save(self, scope, username, password):
        self.records[scope] = username, password

    def forget(self, scope):
        self.records.pop(scope, None)


class SignInOptionsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.accounts = AccountStore(Path(directory.name) / "accounts.json")
        self.store = _MemoryStore()

    def _sign_in(self, *, recover=None):
        dialog = SignInDialog(self.accounts, lambda account: account, remembered_sign_in=self.store,
                              local_scope="local:test-workspace", local_recovery=recover)
        self.addCleanup(dialog.close)
        dialog.show()
        return dialog

    def _wait_for(self, predicate):
        deadline = monotonic() + 3
        while not predicate() and monotonic() < deadline:
            QTest.qWait(10)
        self.assertTrue(predicate())

    def test_remembered_local_credentials_are_saved_after_success_and_can_be_removed(self):
        self.accounts.bootstrap("owner", "example password")
        dialog = self._sign_in()
        self.assertFalse(dialog.local_memory.choice.isChecked())
        dialog.local_user.setText("Owner")
        dialog.local_password.setText("invalid password")
        dialog.local_memory.choice.click()
        dialog.local_open.click()
        self.assertFalse(self.store.records)

        dialog.local_password.setText("example password")
        dialog.local_open.click()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(self.store.load("local:test-workspace"), ("owner", "example password"))

        reopened = self._sign_in()
        self.assertEqual(reopened.local_user.text(), "owner")
        self.assertEqual(reopened.local_password.text(), "example password")
        self.assertEqual(reopened.local_password.echoMode(), QLineEdit.EchoMode.Password)
        reopened.local_memory.choice.click()
        self.assertFalse(self.store.records)
        self.assertEqual(self._sign_in().local_password.text(), "")

    def test_lan_credentials_are_scoped_to_explicit_fingerprint_and_saved_after_authentication(self):
        self.accounts.bootstrap("owner", "example password")
        remembered_pin, other_pin = "ab" * 32, "cd" * 32
        self.store.save(f"lan:{remembered_pin}", "prior-user", "prior password")
        dialog = self._sign_in()
        with patch.object(dialog, "_discover"):
            dialog.findChild(QTabWidget).setCurrentIndex(1)
        dialog._discovered([HostInfo("127.0.0.1", 45318, remembered_pin, "test-host")], None)
        dialog._select_host(1)
        self.assertEqual(dialog.remote_password.text(), "")

        dialog.fingerprint.setText(":".join(["AB"] * 32))
        self.assertEqual(dialog.remote_user.text(), "prior-user")
        self.assertEqual(dialog.remote_password.text(), "prior password")
        dialog.fingerprint.setText(other_pin)
        self.assertEqual(dialog.remote_user.text(), "")
        self.assertEqual(dialog.remote_password.text(), "")

        dialog.remote_user.setText("new-user")
        dialog.remote_password.setText("new password")
        dialog.remote_memory.choice.click()
        session = SimpleNamespace(account=SimpleNamespace(username="new-user"), fingerprint=other_pin)
        with patch("flowpilot_desktop.connections.RemoteWorkspace.connect", side_effect=WorkspaceError("Sign-in failed.")):
            dialog.join.click()
            self._wait_for(lambda: dialog.join.isEnabled())
        self.assertIsNone(self.store.load(f"lan:{other_pin}"))

        with patch("flowpilot_desktop.connections.RemoteWorkspace.connect", return_value=session):
            dialog.join.click()
            self._wait_for(lambda: dialog.result() == QDialog.DialogCode.Accepted)
        self.assertEqual(self.store.load(f"lan:{other_pin}"), ("new-user", "new password"))
        self.assertEqual(self.store.load(f"lan:{remembered_pin}"), ("prior-user", "prior password"))

    def test_bootstrap_form_accepts_a_recovery_email(self):
        dialog = self._sign_in()
        self.assertTrue(dialog.local_email.isVisible())
        self.assertFalse(dialog.local_forgot.isVisible())
        dialog.local_user.setText("owner")
        dialog.local_email.setText("owner@example.com")
        dialog.local_password.setText("example password")
        dialog.repeat.setText("example password")
        dialog.local_open.click()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.session.email, "owner@example.com")

    def test_password_reset_requires_confirmation_and_clears_dialog_secrets(self):
        requests, resets = [], []

        def request(*args):
            requests.append(args)

        def reset(*args):
            resets.append(args)

        dialog = PasswordRecoveryDialog(request, reset, username="owner")
        self.addCleanup(dialog.close)
        dialog.show()
        self.assertTrue(dialog.code.isHidden())
        dialog.email.setText("owner@example.com")
        dialog.send.click()
        self._wait_for(lambda: dialog.code.isVisible())
        self.assertEqual(requests, [("owner", "owner@example.com")])
        dialog.code.setText("abcd-1234-5678-90ef-1234-5678")
        dialog.password.setText("new password")
        dialog.confirm.setText("typo")
        dialog.save.click()
        self.assertIn("do not match", dialog.feedback.text())
        self.assertFalse(resets)

        dialog.confirm.setText("new password")
        dialog.save.click()
        self._wait_for(lambda: dialog.result() == QDialog.DialogCode.Accepted)
        self.assertEqual(resets, [("owner", "owner@example.com", "abcd-1234-5678-90ef-1234-5678", "new password")])
        for field in (dialog.email, dialog.code, dialog.password, dialog.confirm):
            self.assertEqual(field.text(), "")

    def test_local_forgot_password_resets_account_and_forgets_stale_saved_password(self):
        self.accounts.bootstrap("owner", "example password", email="owner@example.com")
        self.store.save("local:test-workspace", "owner", "example password")
        deliveries = []
        recovery = PasswordRecovery(self.accounts, lambda email, code: deliveries.append((email, code)))
        dialog = self._sign_in(recover=recovery)

        def complete_recovery(recovery_dialog):
            recovery_dialog.show()
            recovery_dialog.email.setText("owner@example.com")
            recovery_dialog.send.click()
            self._wait_for(lambda: recovery_dialog.code.isVisible())
            self.assertEqual(deliveries[0][0], "owner@example.com")
            recovery_dialog.code.setText(deliveries[0][1])
            recovery_dialog.password.setText("new password")
            recovery_dialog.confirm.setText("new password")
            recovery_dialog.save.click()
            self._wait_for(lambda: recovery_dialog.result() == QDialog.DialogCode.Accepted)
            return recovery_dialog.result()

        with patch.object(PasswordRecoveryDialog, "exec", complete_recovery):
            dialog.local_forgot.click()
        self.assertIsNone(self.store.load("local:test-workspace"))
        self.assertEqual(dialog.local_user.text(), "owner")
        self.assertEqual(dialog.local_password.text(), "")
        self.assertIn("Password updated", dialog.local_feedback.text())
        dialog.local_password.setText("new password")
        dialog.local_open.click()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)


if __name__ == "__main__":
    unittest.main()
