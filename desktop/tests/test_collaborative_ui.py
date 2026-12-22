import json
import os
import tempfile
import unittest
from pathlib import Path
from time import monotonic
from unittest.mock import patch

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QMessageBox, QPushButton, QTabWidget, QToolButton

from flowpilot_desktop.app import WorkspaceWindow
from flowpilot_desktop.attachments.store import AttachmentStore, attachment_root
from flowpilot_desktop.collaboration.accounts import AccountStore
from flowpilot_desktop.collaboration.service import LanWorkspaceHost
from flowpilot_desktop.collaboration.workspace import LocalWorkspace
from flowpilot_desktop.connections import CollaborationPane, SignInDialog
from flowpilot_desktop.core import JsonWorkspaceRepository
from flowpilot_desktop.dialogs import WorkspaceSettingsDialog
from flowpilot_desktop.editor import ItemDialog
from flowpilot_desktop.notifications import NotificationService, NotificationSettingsPane
from tests.test_core import seed_data


class CollaborativeUiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        seed = root / "seed.json"
        seed.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.repository = JsonWorkspaceRepository(root / "workspace.json", seed)
        self.attachments = AttachmentStore(attachment_root(self.repository.data_path), self.repository.read)
        self.accounts = AccountStore(root / "accounts.json")
        self.admin = self.accounts.bootstrap("owner", "example password")

    def _window(self, role):
        password = "example collaborator password"
        self.accounts.save_account(self.admin, role, role, password)
        actor = self.accounts.authenticate(role, password)
        session = LocalWorkspace(self.repository, self.accounts, actor, self.attachments)
        window = WorkspaceWindow(session)
        self.addCleanup(window.close)
        window.show()
        return window

    def _during_modal(self, launch, expected_type, interact):
        observations = []
        errors = []

        def visit():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, expected_type)
                observations.append(dialog)
                interact(dialog)
            except BaseException as error:
                errors.append(error)
            finally:
                if isinstance(dialog, QDialog) and dialog.isVisible():
                    dialog.done(QDialog.DialogCode.Rejected)

        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(visit)
        timer.start(0)
        try:
            launch()
        finally:
            timer.stop()
        if errors:
            raise errors[0]
        self.assertEqual(len(observations), 1)

    def _wait_until(self, probe):
        deadline = monotonic() + 3
        while not probe() and monotonic() < deadline:
            QTest.qWait(10)
        self.assertTrue(probe())

    def test_viewer_project_details_keep_navigation_and_attachments_readable(self):
        self.attachments.add("first", "project.pdf", b"project document")
        self.attachments.add("epic", "schematic.dxf", b"child schematic")
        window = self._window("viewer")
        window.open_project("first")
        self.assertEqual(window.edit_project.text(), "Project details")
        self.assertFalse(window.new_item.isVisible())
        self.assertFalse(window.sidebar.settings_button.isVisible())
        self.assertFalse(window.views.list_view.tree.dragEnabled())

        def inspect(dialog):
            self.assertFalse(dialog.fields.isEnabled())
            visible = {button.text() for button in dialog.findChildren(QPushButton) if button.isVisible()}
            self.assertTrue(visible.isdisjoint({"Save changes", "Delete project", "Move item", "Add child Item"}))
            self.assertEqual(dialog.tabs.tabText(dialog.tabs.indexOf(dialog.attachments)), "Attachments")
            dialog.tabs.setCurrentWidget(dialog.attachments)
            panel = dialog.attachments
            self._wait_until(lambda: panel.table.rowCount() == 1)
            panel.table.selectRow(0)
            self.assertEqual(panel.table.item(0, 0).text(), "project.pdf")
            self.assertTrue(panel.save_button.isEnabled())
            self.assertFalse(panel.add_button.isEnabled())
            self.assertFalse(panel.remove_button.isEnabled())

            dialog.tabs.setCurrentWidget(dialog.children.parentWidget())
            dialog.children.setCurrentRow(0)
            dialog.open_child.click()
            self.assertIn("FP-3", dialog.heading.text())
            dialog.tabs.setCurrentWidget(panel)
            self._wait_until(lambda: panel.table.rowCount() == 1)
            self.assertEqual(panel.table.item(0, 0).text(), "schematic.dxf")

        self._during_modal(window.edit_project.click, ItemDialog, inspect)
        window.tools.console_button.click()
        window.tools.console.entry.setText('rename FP-1 "Unauthorized"')
        window.tools.console.send.click()
        self.assertIn("Viewer access", window.tools.console.output.toPlainText())
        self.assertEqual(self.repository.read()["revision"], 0)

    def test_project_delete_button_requires_both_confirmations_before_dispatch(self):
        window = self._window("editor")
        window.open_project("first")

        def respond(prompt, button):
            self.assertEqual(prompt.windowTitle(), "Delete project?")
            self.assertIn("2 descendant items", prompt.text())
            self.assertIs(prompt.defaultButton(), prompt.button(QMessageBox.StandardButton.Cancel))
            prompt.button(button).click()

        def attempt(dialog):
            self.assertEqual(dialog.delete_button.text(), "Delete project")
            input_path = "flowpilot_desktop.editor.confirmation.QInputDialog.getText"
            warning_path = "flowpilot_desktop.editor.confirmation.QMessageBox.warning"
            with patch(input_path) as typed:
                self._during_modal(dialog.delete_button.click, QMessageBox,
                                   lambda prompt: respond(prompt, QMessageBox.StandardButton.Cancel))
                typed.assert_not_called()
            self.assertEqual(self.repository.read()["revision"], 0)

            with patch(input_path, return_value=("FP-2", True)) as typed, patch(warning_path) as warning:
                self._during_modal(dialog.delete_button.click, QMessageBox,
                                   lambda prompt: respond(prompt, QMessageBox.StandardButton.Yes))
                typed.assert_called_once_with(dialog, "Confirm project deletion", "Type FP-1 to delete.")
                warning.assert_called_once()
            self.assertEqual(self.repository.read()["revision"], 0)

            with patch(input_path, return_value=("FP-1", True)):
                self._during_modal(dialog.delete_button.click, QMessageBox,
                                   lambda prompt: respond(prompt, QMessageBox.StandardButton.Yes))

        self._during_modal(window.edit_project.click, ItemDialog, attempt)
        snapshot = self.repository.read()
        self.assertEqual(snapshot["revision"], 1)
        self.assertEqual({item["id"] for item in snapshot["items"]}, {"second", "peer"})
        self.assertEqual(snapshot["activity"][0]["actor"], "editor")

    def test_console_delete_uses_same_confirmation_for_an_item(self):
        window = self._window("editor")
        window.tools.console_button.click()
        window.tools.console.entry.setText("delete FP-5")

        def continue_delete(prompt):
            self.assertEqual(prompt.windowTitle(), "Delete item?")
            self.assertIn("FP-5", prompt.text())
            prompt.button(QMessageBox.StandardButton.Yes).click()

        with patch("flowpilot_desktop.editor.confirmation.QInputDialog.getText", return_value=("FP-5", True)) as typed:
            self._during_modal(window.tools.console.send.click, QMessageBox, continue_delete)
            typed.assert_called_once_with(window, "Confirm item deletion", "Type FP-5 to delete.")
        self.assertIn("Workspace saved.", window.tools.console.output.toPlainText())
        self.assertEqual(self.repository.read()["revision"], 1)
        self.assertNotIn("peer", [item["id"] for item in self.repository.read()["items"]])

    def test_add_account_can_show_and_hide_password_without_changing_it(self):
        pane = CollaborationPane(LocalWorkspace(self.repository, self.accounts, self.admin))
        self.addCleanup(pane.close)
        add = next(button for button in pane.findChildren(QPushButton) if button.text() == "Add account")

        def inspect(dialog):
            field = dialog.password
            field.setText("example password")
            self.assertEqual(field.echoMode(), QLineEdit.EchoMode.Password)
            toggle = field.findChild(QToolButton)
            self.assertIsNotNone(toggle)
            self.assertTrue(toggle.isVisible())
            self.assertEqual(toggle.accessibleName(), "Show password")
            QTest.mouseClick(toggle, Qt.MouseButton.LeftButton)
            self.assertEqual(field.displayText(), "example password")
            self.assertEqual(toggle.accessibleName(), "Hide password")
            QTest.mouseClick(toggle, Qt.MouseButton.LeftButton)
            self.assertEqual(field.echoMode(), QLineEdit.EchoMode.Password)
            self.assertEqual(field.text(), "example password")

        self._during_modal(add.click, QDialog, inspect)

    def test_sign_in_can_reveal_and_mask_each_password_independently(self):
        accounts = AccountStore(self.repository.data_path.parent / "new-accounts.json")
        sign_in = SignInDialog(accounts, lambda actor: LocalWorkspace(self.repository, accounts, actor))
        self.addCleanup(sign_in.close)
        sign_in.show()
        tabs = sign_in.findChild(QTabWidget)
        fields = (sign_in.local_password, sign_in.repeat, sign_in.remote_password)
        for field in fields:
            field.setText("example password")

        for field, tab_index in zip(fields, (0, 0, 1)):
            with self.subTest(field=field.accessibleName()), patch.object(sign_in, "_discover"):
                tabs.setCurrentIndex(tab_index)
                self.assertEqual(field.echoMode(), QLineEdit.EchoMode.Password)
                self.assertNotEqual(field.displayText(), "example password")
                toggle = next((button for button in field.findChildren(QToolButton)
                               if button.accessibleName() == "Show password"), None)
                self.assertIsNotNone(toggle, "The password field needs an accessible show-password button")
                self.assertTrue(toggle.isVisible())

                QTest.mouseClick(toggle, Qt.MouseButton.LeftButton)
                self.assertEqual(field.echoMode(), QLineEdit.EchoMode.Normal)
                self.assertEqual(field.displayText(), "example password")
                self.assertEqual(toggle.accessibleName(), "Hide password")
                for other_field in fields:
                    if other_field is not field:
                        self.assertEqual(other_field.echoMode(), QLineEdit.EchoMode.Password)

                QTest.mouseClick(toggle, Qt.MouseButton.LeftButton)
                self.assertEqual(field.echoMode(), QLineEdit.EchoMode.Password)
                self.assertNotEqual(field.displayText(), "example password")
                self.assertEqual(field.text(), "example password")
                self.assertEqual(toggle.accessibleName(), "Show password")

    def test_join_form_connects_and_window_refreshes_after_another_user_saves(self):
        host = LanWorkspaceHost(self.repository, self.accounts, self.repository.data_path.parent / "tls", self.attachments)
        host.start(0, discovery_port=None)
        self.addCleanup(host.stop)
        self.accounts.save_account(self.admin, "designer", "editor", "test editor password")
        sign_in = SignInDialog(self.accounts, lambda actor: LocalWorkspace(self.repository, self.accounts, actor))
        self.addCleanup(sign_in.close)
        sign_in.show()
        sign_in.findChild(QTabWidget).setCurrentIndex(1)
        sign_in.ip.setText("127.0.0.1")
        sign_in.port.setValue(host.port)
        sign_in.fingerprint.setText(host.fingerprint)
        sign_in.remote_user.setText("designer")
        sign_in.remote_password.setText("test editor password")
        sign_in.join.click()
        self._wait_until(lambda: sign_in.session is not None)
        session = sign_in.session
        self.addCleanup(session.close)

        window = WorkspaceWindow(session, sync_ms=30)
        self.addCleanup(window.close)
        window.show()
        editor = LocalWorkspace(self.repository, self.accounts, self.admin)
        editor.apply_action({"type": "updateItem", "id": "first", "patch": {"title": "Updated remotely"}}, 0)
        self._wait_until(lambda: window.snapshot["revision"] == 1)
        self.assertEqual(window.snapshot["items"][0]["title"], "Updated remotely")
        self.assertEqual(window._run_command('rename FP-1 "Updated by designer"'), "Workspace saved.")
        saved = editor.read()
        self.assertEqual(saved["revision"], 2)
        self.assertEqual(saved["activity"][0]["actor"], "designer")

    def test_sidebar_and_prabha_from_bottom_bar(self):
        settings = QSettings(str(self.repository.data_path.parent / "preferences.ini"), QSettings.Format.IniFormat)
        window = WorkspaceWindow(self.repository, settings=settings)
        self.addCleanup(window.close)
        window.show()
        self.assertTrue(window.sidebar.isVisible())
        window.sidebar_toggle.click()
        self.assertTrue(window.sidebar.isHidden())
        window.tools.prabha_button.click()
        window.tools.prabha.entry.setText("Summarize FP-1")
        window.tools.prabha.send.click()
        self.assertIn(self.repository.read()["items"][0]["title"], window.tools.prabha.output.toPlainText())
        restored = WorkspaceWindow(self.repository, settings=settings)
        self.addCleanup(restored.close)
        restored.show()
        self.assertTrue(restored.sidebar.isHidden())

    def test_already_open_notification_pane_cannot_save_after_admin_revocation(self):
        password = "test admin password"
        self.accounts.save_account(self.admin, "temporary-admin", "admin", password)
        actor = self.accounts.authenticate("temporary-admin", password)
        session = LocalWorkspace(self.repository, self.accounts, actor)
        notifications = NotificationService(self.repository.data_path, self.repository.read)
        window = WorkspaceWindow(session, notifications=notifications)
        self.addCleanup(window.close)
        window.show()

        def revoke_and_try_to_save(dialog):
            pane = dialog.findChild(NotificationSettingsPane)
            dialog.findChild(QTabWidget).setCurrentWidget(pane)
            self.accounts.save_account(self.admin, actor.username, "viewer")
            pane.host.setText("smtp.local")
            pane.sender.setText("sender@example.test")
            pane.save_button.click()
            self.assertIn("Sign in", pane.message.text())
            self.assertFalse(notifications.settings().host)

        self._during_modal(window.open_settings, WorkspaceSettingsDialog, revoke_and_try_to_save)
