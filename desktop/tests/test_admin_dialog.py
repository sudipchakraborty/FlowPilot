"""Exercise native administration with duplicate usernames and a disposable directory."""

import os
import unittest
from dataclasses import replace
from unittest.mock import Mock

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from flowpilot_desktop.administration.dialog import SuperuserDialog
from flowpilot_desktop.administration.models import Directory, Project, User, Workspace
from flowpilot_desktop.collaboration.accounts import OwnerLink
from flowpilot_desktop.core import WorkspaceError


def directory():
    owner = User(OwnerLink("", "owner", "1"), "Operations", "admin", "Sam", "", True, 1)
    member = User(OwnerLink("", "alex", "2"), "Operations", "viewer", "Alex Tan", "", False, 2)
    editor = User(OwnerLink("a", "alex", "3"), "Studio", "editor", "Alex Jones", "alex@example.test", False, 0)
    project = Project("p1", "FP-1", "Redesign <logo>", 4)
    home = Workspace("", "Operations", owner.key, 2, (project,))
    first = Workspace("a", "Studio", member.key, 3, ())
    second = Workspace("b", "Product", member.key, 2, ())
    return Directory((owner, member, editor), (home, first, second))


class AdminDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.data = directory()
        self.service = Mock()
        self.service.directory.return_value = self.data
        self.dialog = SuperuserDialog(self.service)
        self.addCleanup(self.dialog.close)
        self.dialog.show()
        self.app.processEvents()

    def modal(self, button, interact):
        failures = []

        def handle():
            popup = self.app.activeModalWidget()
            try:
                interact(popup)
            except Exception as error:
                failures.append(error)
            finally:
                if popup is not None and popup.isVisible():
                    popup.reject()

        QTimer.singleShot(0, handle)
        button.click()
        if failures:
            raise failures[0]

    def confirm(self, popup):
        self.assertIsInstance(popup, QMessageBox)
        self.assertEqual(popup.textFormat(), Qt.TextFormat.PlainText)
        self.assertEqual(popup.defaultButton(), popup.button(QMessageBox.StandardButton.Cancel))
        next(item for item in popup.buttons() if item != popup.defaultButton()).click()

    def test_filter_selects_right_account_and_delete_is_guarded(self):
        dialog = self.dialog
        dialog.users.search.setText("owner")
        self.assertFalse(dialog.delete_user.isEnabled())
        dialog.users.search.setText("Tan")
        self.assertFalse(dialog.delete_user.isEnabled())
        self.assertIn("Transfer", dialog.user_hint.text())
        dialog.users.search.setText("alex@example")
        self.assertTrue(dialog.delete_user.isEnabled())
        self.modal(dialog.delete_user, lambda popup: popup.reject())
        self.service.delete_user.assert_not_called()
        self.modal(dialog.delete_user, self.confirm)
        self.service.delete_user.assert_called_once_with(self.data.users[2])
        self.assertEqual(self.service.directory.call_count, 2)
        dialog.users.search.setText("not found")
        for action in (dialog.delete_user, dialog.edit_user, dialog.reset_password):
            self.assertFalse(action.isEnabled())

    def test_edit_member_and_create_user_in_original_workspace(self):
        self.dialog.users.search.setText("Jones")

        def edit(form):
            self.assertTrue(form.username.isReadOnly())
            form.display_name.setText("A. Jones")
            form.email.setText("new@example.test")
            form.role.setCurrentIndex(form.role.findData("viewer"))
            form.submit.click()

        self.modal(self.dialog.edit_user, edit)
        self.service.update_user.assert_called_once_with(self.data.users[2], "viewer", "A. Jones", "new@example.test")

        def create(form):
            form.origin.setCurrentIndex(0)
            form.username.setText("charlie")
            form.password.setText("temporary login")
            form.confirm.setText("temporary login")
            form.submit.click()
            self.assertEqual(form.password.text(), "")

        self.modal(self.dialog.add_user, create)
        self.service.create_user.assert_called_once_with(
            self.data.workspaces[0], "charlie", "viewer", "", "", "temporary login",
        )

    def test_reset_confirm_clear_and_self_sign_in(self):
        def reset(form):
            form.password.setText("temporary password")
            form.confirm.setText("not the same")
            form.submit.click()
            self.assertTrue(form.feedback.text())
            self.assertTrue(form.isVisible())
            form.confirm.setText(form.password.text())
            form.submit.click()
            self.assertEqual((form.password.text(), form.confirm.text()), ("", ""))

        self.dialog.users.search.setText("Jones")
        self.modal(self.dialog.reset_password, reset)
        self.service.reset_password.assert_called_once_with(self.data.users[2], "temporary password")
        self.assertFalse(self.dialog.sign_in_required)
        self.dialog.users.search.setText("owner")
        self.modal(self.dialog.edit_user, lambda form: self.assertFalse(form.role.isEnabled()))
        self.modal(self.dialog.reset_password, reset)
        self.assertTrue(self.dialog.sign_in_required)
        self.assertFalse(self.dialog.isVisible())

    def test_workspace_transfer_requires_explicit_recipient_and_confirmation(self):
        dialog = self.dialog
        dialog.tabs.setCurrentIndex(1)
        self.assertFalse(dialog.move_workspace.isEnabled())
        self.assertEqual(dialog.new_owner.count(), 2)
        dialog.new_owner.setCurrentIndex(0)
        self.assertTrue(dialog.move_workspace.isEnabled())
        self.service.transfer_workspace.return_value = "alex.2"
        self.modal(dialog.move_workspace, self.confirm)
        self.service.transfer_workspace.assert_called_once_with(self.data.workspaces[0], self.data.users[1])
        self.assertIn("alex.2", dialog.feedback.text())
        self.assertFalse(dialog.move_workspace.isEnabled())

    def test_role_changes_are_blocked_only_for_superuser_and_original_owner(self):
        self.dialog.users.search.setText("Tan")
        self.modal(self.dialog.edit_user, lambda form: self.assertTrue(form.role.isEnabled()))
        user = replace(self.data.users[1], role="admin")
        workspace = replace(self.data.workspaces[0], owner=user.key)
        self.service.directory.return_value = Directory((user,), (workspace,))
        self.dialog.refresh.click()
        self.modal(self.dialog.edit_user, lambda form: self.assertFalse(form.role.isEnabled()))

    def test_credential_errors_keep_form_open_and_cancellation_erases_draft(self):
        self.service.reset_password.side_effect = OSError("secret detail")

        def reset(form):
            form.password.setText("secret detail")
            form.confirm.setText("secret detail")
            form.submit.click()
            self.assertTrue(form.isVisible())
            self.assertNotIn("secret detail", form.feedback.text())
            form.reject()
            self.assertEqual((form.password.text(), form.confirm.text()), ("", ""))

        self.modal(self.dialog.reset_password, reset)
        self.assertFalse(self.dialog.sign_in_required)

    def test_long_recovery_address_does_not_expand_the_users_table(self):
        mailbox = "m" * 60 + "@" + ".".join(["p" * 60] * 3) + ".test"
        user = replace(self.data.users[2], email=mailbox)
        self.service.directory.return_value = Directory((user,), self.data.workspaces)
        self.dialog.refresh.click()
        self.dialog.resize(820, 550)
        self.app.processEvents()
        self.assertLessEqual(self.dialog.width(), 820)
        self.assertLessEqual(self.dialog.height(), 550)

    def test_move_project_to_existing_or_new_recipient_workspace(self):
        dialog = self.dialog
        dialog.tabs.setCurrentIndex(2)
        dialog.source.setCurrentIndex(1)
        for user, name in [(self.data.users[1], ""), (self.data.users[2], "New workspace")]:
            dialog.recipient.setCurrentIndex(dialog.recipient.findText(f"{user.key.username} · {user.origin}"))
            if name:
                self.assertEqual(dialog.destination.count(), 1)
                dialog.destination.setCurrentIndex(0)
                self.assertFalse(dialog.move_project.isEnabled())
                dialog.new_name.setText(name)
                destination = None
            else:
                self.assertEqual(dialog.destination.count(), 3)
                dialog.destination.setCurrentIndex(dialog.destination.findText("Product"))
                destination = self.data.workspaces[2]
            self.assertTrue(dialog.move_project.isEnabled())
            self.service.transfer_project.return_value = 4

            def send(popup):
                self.assertIn("4 items", popup.text())
                self.assertIn("Redesign <logo>", popup.text())
                self.confirm(popup)

            self.modal(dialog.move_project, send)
            for _ in range(100):
                QTest.qWait(10)
                if dialog.isEnabled():
                    break
            self.assertFalse(dialog.job.running)
            self.assertTrue(dialog.isEnabled())
            source = self.data.workspaces[0]
            self.service.transfer_project.assert_called_with(source, source.projects[0], user, destination, name)

    def test_failed_refresh_disables_mutations_until_reload(self):
        self.service.directory.side_effect = WorkspaceError("Directory unavailable")
        self.dialog.refresh.click()
        self.assertIn("unavailable", self.dialog.feedback.text())
        self.assertFalse(self.dialog.tabs.isEnabled())
        self.service.directory.side_effect = None
        self.dialog.refresh.click()
        self.assertTrue(self.dialog.tabs.isEnabled())
