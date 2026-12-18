"""Local workspace selection, account isolation and asynchronous LAN sign-in."""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QTabWidget, QToolButton

from flowpilot_desktop.collaboration.accounts import AccountStore
from flowpilot_desktop.connections import SignInDialog
from flowpilot_desktop.core import WorkspaceError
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
        self.choices = [(self.first, "Original"), (self.second, "New workspace")]
        self.memory = _MemoryStore()
        self.accounts = AccountStore(self.first)
        self.other = AccountStore(self.second)
        self.other.bootstrap("other", "second password")
        self.recovery = object()

    def select(self, key):
        return SimpleNamespace(
            accounts=AccountStore(key), scope=str(key), recovery=self.recovery if key == self.second else None,
            session=lambda account: (key, account.username),
        )

    def dialog(self, **options):
        dialog = SignInDialog(
            self.accounts, lambda account: (self.first, account.username), local_scope=str(self.first),
            remembered_sign_in=self.memory, local_choices=self.choices, **options,
        )
        self.addCleanup(dialog.close)
        dialog.show()
        return dialog

    def test_choices_without_selector_display_current_workspace_only(self):
        dialog = self.dialog()
        self.assertFalse(dialog.local_picker.isEnabled())
        self.assertEqual(dialog.local_picker.currentData(), self.first)
        self.assertEqual(dialog.local_picker.currentText(), "Original")

    def test_switch_resets_bootstrap_form_and_reads_only_selected_credentials(self):
        self.memory.save(str(self.second), "other", "second password")
        dialog = self.dialog(select_local=self.select)
        self.assertTrue(dialog.local_picker.isEnabled())
        self.assertTrue(dialog.setup)
        dialog.local_user.setText("pending")
        dialog.local_email.setText("first@example.com")
        for field in (dialog.local_password, dialog.repeat):
            field.setText("pending password")
            field.findChild(QToolButton).click()
        dialog.local_feedback.setText("First workspace feedback")

        dialog.local_picker.setCurrentIndex(1)
        self.assertFalse(dialog.setup)
        self.assertTrue(dialog.local_forgot.isVisible())
        self.assertIs(dialog.local_recovery, self.recovery)
        self.assertEqual(dialog.local_feedback.text(), "")
        self.assertEqual(dialog.local_user.text(), "other")
        self.assertEqual(dialog.local_password.text(), "second password")
        self.assertTrue(dialog.local_memory.choice.isChecked())
        for field in (dialog.local_password, dialog.repeat):
            self.assertEqual(field.echoMode(), QLineEdit.EchoMode.Password)
        for field in (dialog.repeat, dialog.local_email):
            self.assertFalse(field.isVisible())
            self.assertEqual(field.text(), "")

        dialog.local_picker.setCurrentIndex(0)
        self.assertTrue(dialog.setup)
        self.assertFalse(dialog.local_forgot.isVisible())
        self.assertFalse(dialog.local_memory.choice.isChecked())
        for field in (dialog.local_user, dialog.local_password, dialog.repeat, dialog.local_email):
            self.assertTrue(field.isVisible())
            self.assertEqual(field.text(), "")
        dialog.local_picker.setCurrentIndex(1)
        dialog.local_open.click()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.session, (self.second, "other"))
        self.assertFalse(self.accounts.has_accounts())
        self.assertIsNone(self.memory.load(str(self.first)))

    def test_failed_selection_restores_previous_choice_and_sign_in(self):
        self.accounts.bootstrap("original", "first password")
        self.choices.append((Path("missing"), "Unavailable"))
        select = Mock(side_effect=self.select)
        dialog = self.dialog(select_local=select)
        dialog.local_picker.setCurrentIndex(1)
        dialog.local_user.setText("other")
        dialog.local_password.setText("second password")
        for error in (OSError, ValueError, WorkspaceError):
            select.side_effect = error("Unavailable")
            dialog.local_picker.setCurrentIndex(2)
            self.assertEqual(dialog.local_picker.currentData(), self.second)
            self.assertIn("Unavailable", dialog.local_feedback.text())
            self.assertEqual(dialog.local_scope, str(self.second))
        dialog.local_open.click()
        self.assertEqual(dialog.session, (self.second, "other"))

    def test_returning_to_local_workspace_discards_late_lan_session(self):
        dialog = self.dialog(select_local=self.select)
        tabs = dialog.findChild(QTabWidget)
        with patch.object(dialog, "_discover"), patch.object(dialog.join_job, "start"):
            tabs.setCurrentIndex(1)
            dialog.join.click()
            dialog.join_job.running = True
            tabs.setCurrentIndex(0)
            dialog.local_picker.setCurrentIndex(1)
            late = Mock()
            dialog.join_job.finished.emit(late, None)
        late.close.assert_called_once_with()
        self.assertIsNone(dialog.session)
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.local_picker.currentData(), self.second)
