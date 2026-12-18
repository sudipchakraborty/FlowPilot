import os
import unittest
from unittest.mock import Mock

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLineEdit

from flowpilot_desktop.core import WorkspaceError
from flowpilot_desktop.create_workspace_dialog import CreateWorkspaceDialog


class CreateWorkspaceDialogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.create = Mock()
        self.dialog = CreateWorkspaceDialog(self.create, username="owner", import_name="Imported")
        self.addCleanup(self.dialog.close)
        self.dialog.show()

    def test_new_workspace_needs_only_a_name_and_enter(self):
        dialog = CreateWorkspaceDialog(self.create, username="owner")
        self.addCleanup(dialog.close)
        dialog.show()
        self.assertEqual(dialog.findChildren(QLineEdit), [dialog.name])
        dialog.submit.click()
        self.assertTrue(dialog.isVisible())
        self.assertIn("workspace name", dialog.feedback.text())
        self.create.side_effect = WorkspaceError("Duplicate name")
        dialog.name.setText("Existing")
        dialog.submit.click()
        self.assertEqual(dialog.feedback.text(), "Duplicate name")
        self.assertTrue(dialog.isVisible())
        self.create.side_effect = None
        self.create.return_value = ("path", "account")
        dialog.name.setText("  New projects  ")
        QTest.keyClick(dialog.name, Qt.Key.Key_Return)
        self.assertEqual(dialog.created, ("path", "account"))
        self.create.assert_called_with("New projects")

    def test_enter_creates_once_with_trimmed_details_and_original_password(self):
        dialog = self.dialog
        self.assertEqual(dialog.username.text(), "owner")
        self.assertEqual(dialog.password.echoMode(), QLineEdit.EchoMode.Password)
        self.assertEqual(dialog.repeat.echoMode(), QLineEdit.EchoMode.Password)
        dialog.name.setText("  My projects  ")
        dialog.username.setText("  NewOwner ")
        dialog.email.setText(" owner@example.org  ")
        dialog.password.setText("  demo password  ")
        dialog.repeat.setText(dialog.password.text())
        QTest.keyClick(dialog.repeat, Qt.Key.Key_Return)
        self.create.assert_called_once_with("My projects", "NewOwner", "  demo password  ", "owner@example.org")
        self.assertIs(dialog.created, self.create.return_value)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual((dialog.password.text(), dialog.repeat.text()), ("", ""))

    def test_invalid_entries_keep_the_form_open_without_creating_files(self):
        dialog = self.dialog
        for name, user, password, repeat, message in (
            ("  ", "owner", "test password", "test password", "workspace name"),
            ("Team", " ", "test password", "test password", "username"),
            ("Team", "owner", "short", "short", "10"),
            ("Team", "owner", "test password", "different", "do not match"),
        ):
            with self.subTest(message=message):
                dialog.name.setText(name)
                dialog.username.setText(user)
                dialog.password.setText(password)
                dialog.repeat.setText(repeat)
                dialog.submit.click()
                self.assertIn(message, dialog.feedback.text())
                self.assertTrue(dialog.isVisible())
                self.assertIsNone(dialog.created)
                self.create.assert_not_called()

    def test_creator_errors_can_be_corrected_without_reentering_the_password(self):
        dialog = self.dialog
        dialog.name.setText("Team")
        dialog.password.setText("test password")
        dialog.repeat.setText(dialog.password.text())
        for failure in (ValueError("Duplicate name"), OSError("Disk full"), WorkspaceError("Invalid username")):
            self.create.side_effect = failure
            dialog.submit.click()
            self.assertTrue(dialog.isVisible())
            self.assertEqual(dialog.feedback.text(), str(failure))
            self.assertIsNone(dialog.created)
        self.create.side_effect = None
        dialog.name.setText("Second team")
        dialog.submit.click()
        self.create.assert_called_with("Second team", "owner", "test password", "")
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_cancel_clears_credentials_without_invoking_the_creator(self):
        dialog = self.dialog
        dialog.name.setText("My projects")
        dialog.password.setText("test password")
        dialog.repeat.setText(dialog.password.text())
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Cancel).click()
        self.create.assert_not_called()
        self.assertIsNone(dialog.created)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        self.assertEqual((dialog.password.text(), dialog.repeat.text()), ("", ""))
