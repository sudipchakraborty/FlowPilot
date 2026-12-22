"""Credential-only sign-in, account isolation and asynchronous LAN sign-in."""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QDialog, QLabel, QLineEdit, QTabWidget

from flowpilot_desktop.collaboration.accounts import AccountStore
from flowpilot_desktop.collaboration.recovery import PasswordRecovery
from flowpilot_desktop.connections import SignInDialog
from flowpilot_desktop.library_recovery import LibraryRecovery
from flowpilot_desktop.password_recovery_dialog import PasswordRecoveryDialog
from tests.test_sign_in_options import _MemoryStore


class SignInWorkspaceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.first = Path(folder.name) / "first.json"
        self.second = Path(folder.name) / "second.json"
        self.memory = _MemoryStore()
        self.accounts = AccountStore(self.first)
        self.other = AccountStore(self.second)
        self.other.bootstrap("other", "second password", email="other@example.test")

    def authenticate(self, username, password):
        account = self.other.authenticate(username, password)
        return SimpleNamespace(account=account), str(self.second)

    def dialog(self, **options):
        dialog = SignInDialog(
            self.accounts, lambda account: (self.first, account.username), local_scope=str(self.first),
            remembered_sign_in=self.memory, **options,
        )
        self.addCleanup(dialog.close)
        dialog.show()
        return dialog

    def test_open_and_switch_ask_only_for_credentials(self):
        self.accounts.bootstrap("original", "first password")
        for switching in (False, True):
            with self.subTest(switching=switching):
                dialog = self.dialog(switching=switching, local_recovery=object())
                local = dialog.findChild(QTabWidget).currentWidget()
                self.assertFalse(local.findChildren(QComboBox))
                self.assertEqual([field for field in local.findChildren(QLineEdit) if field.isVisible()],
                                 [dialog.local_user, dialog.local_password])
                self.assertEqual(local.findChildren(QCheckBox), [dialog.local_memory.choice])
                self.assertTrue(dialog.local_memory.choice.isVisible())
                self.assertTrue(dialog.local_forgot.isVisible())
                for label in dialog.findChildren(QLabel):
                    if label.isVisible():
                        self.assertNotIn("workspace", label.text().casefold())
                dialog.close()

    def test_dialog_fits_the_current_tab_and_expands_for_wrapped_feedback(self):
        dialog = self.dialog(authenticate_local=self.authenticate, local_recovery=object())
        tabs = dialog.findChild(QTabWidget)
        local_height = dialog.height()
        with patch.object(dialog, "_discover"):
            tabs.setCurrentIndex(1)
            self.assertGreater(dialog.height(), local_height)
            tabs.setCurrentIndex(0)
            self.assertEqual(dialog.height(), local_height)
        feedback = dialog.local_feedback
        feedback.setText("Sign-in needs your attention. " * 10)
        for _ in range(5):
            self.app.processEvents()
        self.assertGreater(dialog.height(), local_height)
        self.assertGreaterEqual(feedback.height(), feedback.heightForWidth(feedback.width()))

    def test_first_setup_prompt_does_not_follow_the_user_to_lan(self):
        dialog = self.dialog()
        heading = dialog.heading.text()
        with patch.object(dialog, "_discover"):
            dialog.tabs.setCurrentIndex(1)
            self.assertNotEqual(dialog.heading.text(), heading)
            dialog.tabs.setCurrentIndex(0)
        self.assertEqual(dialog.heading.text(), heading)
        self.assertTrue(dialog.repeat.isVisible())
        self.assertTrue(dialog.local_email.isVisible())

    def test_one_return_runs_one_attempt_and_allows_retry(self):
        self.accounts.bootstrap("original", "first password")
        dialog = self.dialog()
        dialog.local_user.setText("original")
        dialog.local_password.setFocus()
        dialog.local_password.setText("wrong password")
        with patch.object(self.accounts, "authenticate", wraps=self.accounts.authenticate) as login:
            QTest.keyClick(dialog.local_password, Qt.Key.Key_Return)
            self.assertEqual(login.call_count, 1)
            self.assertIsNone(dialog.session)
            self.assertIn("password", dialog.local_feedback.text().casefold())
            dialog.local_password.setText("first password")
            QTest.keyClick(dialog.local_password, Qt.Key.Key_Enter)
            self.assertEqual(login.call_count, 2)
        self.assertEqual(dialog.session, (self.first, "original"))
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_deferred_login_never_reads_or_modifies_saved_credentials_before_authentication(self):
        self.accounts.bootstrap("other", "first password")
        self.memory.save(str(self.first), "other", "first password")
        with patch.object(self.memory, "load", wraps=self.memory.load) as load:
            dialog = self.dialog(authenticate_local=self.authenticate)
            self.assertEqual(dialog.local_user.text(), "")
            self.assertEqual(dialog.local_password.text(), "")
            self.assertTrue(dialog.local_memory.choice.isVisible())
            dialog.local_user.setText("Other")
            dialog.local_memory.choice.click()
            dialog.local_memory.choice.click()
            dialog.local_password.setText("first password")  # Valid only in the initial store.
            dialog.local_open.click()
            self.assertIsNone(dialog.session)
            self.assertIsNone(dialog.local_memory.scope)
            self.assertIn("password", dialog.local_feedback.text().casefold())
            self.assertNotIn("workspace", dialog.local_feedback.text().casefold())
            load.assert_not_called()
            self.assertEqual(self.memory.records, {str(self.first): ("other", "first password")})

        dialog.local_password.setText("second password")
        dialog.local_memory.choice.click()
        dialog.local_open.click()
        self.assertEqual(dialog.session.account.username, "other")
        self.assertTrue(dialog.remembered)
        self.assertEqual(self.memory.load(str(self.second)), ("other", "second password"))
        self.assertEqual(self.memory.load(str(self.first)), ("other", "first password"))
        self.assertEqual(dialog.local_password.text(), "")

    def test_switch_can_sign_in_without_bootstrapping_an_empty_initial_store(self):
        dialog = self.dialog(switching=True, authenticate_local=self.authenticate)
        self.assertFalse(dialog.repeat.isVisible())
        self.assertFalse(dialog.local_email.isVisible())
        dialog.local_user.setText("other")
        dialog.local_password.setText("second password")
        QTest.keyClick(dialog.local_password, Qt.Key.Key_Return)
        self.assertEqual(dialog.session.account.username, "other")
        self.assertFalse(self.accounts.has_accounts())

    def test_unremembered_username_preserves_another_users_vault_entry_at_target(self):
        self.memory.save(str(self.second), "another", "stored password")
        dialog = self.dialog(authenticate_local=self.authenticate)
        dialog.local_user.setText("other")
        dialog.local_password.setText("second password")
        dialog.local_open.click()
        self.assertEqual(dialog.session.account.username, "other")
        self.assertFalse(dialog.remembered)
        self.assertEqual(self.memory.load(str(self.second)), ("another", "stored password"))

    def test_recovery_cleans_only_the_scope_resolved_by_the_successful_reset(self):
        self.accounts.bootstrap("other", "first password", email="other@example.test")
        self.memory.save(str(self.first), "other", "first password")
        self.memory.save(str(self.second), "other", "second password")
        codes = []
        library = SimpleNamespace(named_path={"First": self.first, "Second": self.second}.__getitem__)

        def services(path):
            recovery = PasswordRecovery(AccountStore(path), lambda _, code: codes.append(code))
            return SimpleNamespace(recovery=recovery, scope=str(path))

        dialog = self.dialog(authenticate_local=self.authenticate, local_recovery=LibraryRecovery(library, services))
        dialog.local_user.setText("other")
        dialog.local_password.setText("wrong password")
        dialog.local_memory.choice.click()

        def reset(form):
            name = "First" if not codes else "Second"
            form.workspace_name.setText(name)
            args = (form.username.text(), "other@example.test")
            form.request_code(*args, form.workspace_name.text())
            if name == "First":
                return QDialog.DialogCode.Rejected
            form.reset_password(*args, codes[-1], "replacement password", form.workspace_name.text())
            return QDialog.DialogCode.Accepted

        with patch.object(PasswordRecoveryDialog, "exec", reset):
            dialog.local_forgot.click()
            self.assertEqual(len(codes), 1)
            self.assertEqual(dialog.local_password.text(), "wrong password")
            dialog.local_forgot.click()
        self.assertEqual(len(codes), 2)
        self.assertEqual(self.memory.load(str(self.first)), ("other", "first password"))
        self.assertIsNone(self.memory.load(str(self.second)))
        self.assertIsNone(dialog.local_memory.scope)
        self.assertEqual(dialog.local_password.text(), "")
        self.assertFalse(dialog.local_memory.choice.isChecked())
        dialog.local_password.setText("replacement password")
        dialog.local_open.click()
        self.assertEqual(dialog.session.account.username, "other")

    def test_recovery_without_a_resolved_scope_does_not_clear_a_previous_login(self):
        self.memory.save(str(self.first), "other", "first password")
        recovery = SimpleNamespace(request=Mock(), reset=Mock(), reset_scope=None)
        dialog = self.dialog(authenticate_local=self.authenticate, local_recovery=recovery)
        dialog.local_user.setText("other")
        dialog.local_password.setText("wrong password")
        with patch.object(PasswordRecoveryDialog, "exec", lambda form: QDialog.DialogCode.Accepted):
            dialog.local_forgot.click()
        self.assertEqual(self.memory.load(str(self.first)), ("other", "first password"))
        self.assertEqual(dialog.local_password.text(), "")

    def test_returning_to_local_workspace_discards_late_lan_session(self):
        dialog = self.dialog(authenticate_local=self.authenticate)
        tabs = dialog.findChild(QTabWidget)
        with patch.object(dialog, "_discover"), patch.object(dialog.join_job, "start"):
            tabs.setCurrentIndex(1)
            QTest.keyClick(dialog.remote_password, Qt.Key.Key_Return)
            dialog.join_job.start.assert_called_once()
            dialog.join_job.running = True
            tabs.setCurrentIndex(0)
            late = Mock()
            dialog.join_job.finished.emit(late, None)
        late.close.assert_called_once_with()
        self.assertIsNone(dialog.session)
        self.assertTrue(dialog.isVisible())
        dialog.local_user.setText("other")
        dialog.local_password.setText("second password")
        QTest.keyClick(dialog.local_password, Qt.Key.Key_Return)
        self.assertEqual(dialog.session.account.username, "other")
