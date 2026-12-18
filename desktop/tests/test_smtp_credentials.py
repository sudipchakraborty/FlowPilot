"""Configure recovery delivery with disposable mailboxes, a memory vault and fake SMTP."""

import os
import re
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QLineEdit, QScrollArea, QTabWidget, QWidget

from flowpilot_desktop.collaboration import AccountStore
from flowpilot_desktop.collaboration.recovery import PasswordRecovery
from flowpilot_desktop.core import WorkspaceError
from flowpilot_desktop.dialogs import WorkspaceSettingsDialog
from flowpilot_desktop.notifications import NotificationService, NotificationSettingsPane, SmtpSettings
from flowpilot_desktop.notifications.recovery import RecoveryEmail
from flowpilot_desktop.notifications.settings import SMTP_PASSWORD_ENV
from tests.test_core import seed_data


class _Vault:
    available = True

    def __init__(self):
        self.entries = {}

    def save(self, scope, user, password):
        self.entries[scope] = (user, password)

    def load(self, scope):
        return self.entries.get(scope)

    def forget(self, scope):
        self.entries.pop(scope, None)


class RecoveryCredentialsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.enterContext(patch.dict(os.environ, {SMTP_PASSWORD_ENV: ""}))
        self.vault = _Vault()
        self.snapshot = {"workspace": {"name": "Test"}, "statuses": [], "members": [], "items": []}
        self.settings = SmtpSettings(host="relay.example.test", sender="from@example.test", username="mailbox")
        self.secret = "disposable-app-password"
        self.service = self._service()

    def _service(self, name="test.json"):
        return NotificationService(self.root / name, lambda: self.snapshot, vault=self.vault)

    @staticmethod
    def _mail(service):
        return RecoveryEmail(service.settings, credentials=service.credentials)

    def _open(self, **options):
        pane = NotificationSettingsPane(self.service, self.snapshot, **options)
        self.addCleanup(pane.close)
        pane.show()
        self.app.processEvents()
        return pane

    def test_admin_can_configure_recovery_then_reset_after_restart_without_notification_rules(self):
        pane = self._open()
        self.assertEqual(pane.password.echoMode(), QLineEdit.EchoMode.Password)
        pane.host.setText(self.settings.host)
        pane.sender.setText(self.settings.sender)
        pane.username.setText(self.settings.username)
        pane.password.setText(self.secret)
        pane.save_button.click()
        self.assertEqual(pane.password.text(), "")
        pane.close()
        service = self._service()
        self.assertEqual(service.settings(), self.settings)
        self.assertNotIn(self.secret.encode(), service.path.read_bytes())
        reopened = self._open()
        self.assertEqual(reopened.password.text(), "")
        self.assertTrue(reopened.forget_password.isVisible())
        self.assertIn("Recovery", reopened.queue_status.text())
        reopened.save_button.click()  # A blank password must keep the existing login.

        accounts = AccountStore(self.root / "accounts.json")
        accounts.bootstrap("owner", "disposable original", email="owner@example.test")
        mail = self._mail(service)
        recovery = PasswordRecovery(accounts, mail.send_code, require_delivery=mail.require_available)
        with patch("flowpilot_desktop.notifications.smtp.smtplib.SMTP") as smtp:
            recovery.request("owner", "owner@example.test")
        smtp.assert_called_once_with(self.settings.host, 587, timeout=10)
        client = smtp.return_value
        client.starttls.assert_called_once()
        client.login.assert_called_once_with("mailbox", self.secret)
        message = client.send_message.call_args.args[0]
        self.assertEqual(message["From"], self.settings.sender)
        self.assertEqual(message["To"], "owner@example.test")
        self.assertNotIn(self.secret, str(message))
        code = re.search(r"\b[0-9A-F]{4}(?:-[0-9A-F]{4}){5}\b", message.get_content()).group()
        recovery.reset("owner", "owner@example.test", code, "new disposable password")
        self.assertEqual(accounts.authenticate("owner", "new disposable password").username, "owner")
        self.assertEqual(service.status().pending, 0)

    def test_relay_login_is_scoped_to_workspace_and_destination(self):
        self.service.save_settings(self.settings, password=self.secret)
        for change in ({"host": "different.example.test"}, {"port": 125}, {"security": "tls"}, {"username": "other"}):
            with self.subTest(change=change):
                self.assertFalse(self.service.credentials.password(replace(self.settings, **change)))
        other = self._service("another.json")
        other.save_settings(self.settings)
        with self.assertRaises(WorkspaceError):
            self._mail(other).require_available()
        self.service.save_settings(replace(self.settings, host="different.example.test"))
        with self.assertRaises(WorkspaceError):
            self._mail(self.service).require_available()
        self.assertFalse(self.vault.entries)

    def test_tls_and_password_replacement_removal_and_environment_fallback(self):
        settings = replace(self.settings, security="tls", port=465)
        self.service.save_settings(settings, password=self.secret)
        mail = self._mail(self.service)
        pane = self._open()
        pane.password.setText("replacement")
        pane.save_button.click()
        with patch("flowpilot_desktop.notifications.smtp.smtplib.SMTP_SSL") as smtp:
            mail.send_code("owner@example.test", "code")
            smtp.return_value.login.assert_called_once_with("mailbox", "replacement")
            pane.forget_password.setChecked(True)
            pane.save_button.click()
            self.assertFalse(self.vault.entries)
            with self.assertRaises(WorkspaceError):
                mail.require_available()
            with patch.dict(os.environ, {SMTP_PASSWORD_ENV: "environment-password"}):
                mail.send_code("owner@example.test", "code")
                smtp.return_value.login.assert_called_with("mailbox", "environment-password")

    def test_expired_admin_session_cannot_write_or_remove_password(self):
        self.service.save_settings(self.settings, password=self.secret)

        def denied():
            raise WorkspaceError("Sign in as administrator.", status=403)

        pane = self._open(authorize=denied)
        pane.password.setText("replacement")
        pane.save_button.click()
        self.assertIn("Sign in", pane.message.text())
        self.assertEqual(pane.password.text(), "")
        pane.forget_password.setChecked(True)
        pane.save_button.click()
        self.assertEqual(self.service.credentials.password(self.settings), self.secret)

    def test_linked_owner_action_rechecks_role_without_applying_local_edits(self):
        opened = []
        allowed = True

        def authorize():
            if not allowed:
                raise WorkspaceError("Administrator access required.", status=403)

        self.assertIsNone(self._open().owner_recovery)
        pane = self._open(authorize=authorize, open_owner_recovery=lambda: opened.append(True))
        pane.host.setText(self.settings.host)
        pane.owner_recovery.click()
        self.assertEqual(opened, [True])
        self.assertFalse(self.service.settings().host)
        allowed = False
        pane.owner_recovery.click()
        self.assertEqual(opened, [True])
        self.assertIn("Administrator", pane.message.text())

    def test_missing_original_workspace_reports_error_without_exposing_its_path(self):
        def unavailable():
            raise FileNotFoundError("private-original-workspace.json")

        pane = self._open(open_owner_recovery=unavailable)
        pane.owner_recovery.click()
        self.assertTrue(pane.message.isVisible())
        self.assertIn("original workspace", pane.message.text())
        self.assertNotIn("private-original-workspace.json", pane.message.text())

    def test_outgoing_notifications_use_same_vault_login_and_keep_secret_out_of_queue(self):
        self.snapshot["statuses"] = [{"id": "open", "name": "Open"}]
        self.snapshot["items"] = [{"id": "1", "statusId": "open", "isIssue": True, "key": "FP-1", "title": "Test"}]
        self.service.save_settings(replace(self.settings, auto_issue_enabled=True, issue_recipient="issues@example.test"),
                                   password=self.secret)
        with patch.dict(os.environ, {SMTP_PASSWORD_ENV: "legacy"}):
            with patch("flowpilot_desktop.notifications.smtp.smtplib.SMTP") as smtp:
                self.service.run_once()
        smtp.return_value.login.assert_called_once_with("mailbox", self.secret)
        self.assertEqual(self.service.status().sent, 1)
        self.assertNotIn(self.secret.encode(), self.service.path.read_bytes())

    def test_host_settings_shows_password_and_discards_unsaved_secret_on_close(self):
        snapshot = seed_data()
        pane = NotificationSettingsPane(self.service, snapshot)
        tabs = [("Email && notifications", pane), ("Collaboration", QWidget())]
        dialog = WorkspaceSettingsDialog(snapshot, None, extra_tabs=tabs)
        self.addCleanup(dialog.close)
        tab_widget = dialog.findChild(QTabWidget)
        tab_widget.setCurrentWidget(pane)
        dialog.show()
        self.app.processEvents()
        viewport = pane.findChild(QScrollArea).viewport()
        bottom = pane.password.mapTo(viewport, pane.password.rect().bottomRight())
        if dialog.screen().availableGeometry().height() >= 600:
            self.assertTrue(viewport.rect().contains(bottom), (viewport.rect(), bottom))
        pane.password.setText("unsaved")
        tab_widget.setCurrentIndex(0)
        self.assertEqual(pane.password.text(), "unsaved")
        dialog.reject()
        self.assertFalse(pane.password.text())
        self.assertFalse(self.vault.entries)

    def test_invalid_login_or_failed_vault_write_keeps_previous_configuration(self):
        self.service.save_settings(self.settings, password=self.secret)
        for bad in (replace(self.settings, username=""), replace(self.settings, host=""),
                    replace(self.settings, security="plain")):
            with self.subTest(settings=bad), self.assertRaises(ValueError):
                self.service.save_settings(bad, password="replacement")
        with patch.object(self.vault, "save", side_effect=OSError("unavailable")):
            with self.assertRaises(OSError):
                self.service.save_settings(replace(self.settings, username="other"), password="replacement")
        self.assertEqual(self.service.settings(), self.settings)
        self.assertEqual(self.service.credentials.password(self.settings), self.secret)

    def test_failed_database_commit_restores_previous_vault_entry(self):
        class FailedCommit(sqlite3.Connection):
            def commit(self):
                raise sqlite3.OperationalError("Disk full")

        self.service.save_settings(self.settings, password=self.secret)
        connect = sqlite3.connect
        with patch.object(sqlite3, "connect", side_effect=lambda *a, **kw: connect(*a, factory=FailedCommit, **kw)):
            with self.assertRaises(sqlite3.OperationalError):
                self.service.save_settings(replace(self.settings, username="other"), password="replacement")
        self.assertEqual(self.service.settings(), self.settings)
        self.assertEqual(self.service.credentials.password(self.settings), self.secret)

    def test_no_vault_never_writes_secret_to_disk_and_can_use_environment(self):
        self.vault.available = False
        with self.assertRaises(OSError):
            self.service.save_settings(self.settings, password=self.secret)
        self.assertNotIn(self.secret.encode(), self.service.path.read_bytes())
        self.service.save_settings(self.settings)
        pane = self._open()
        self.assertFalse(pane.password.isEnabled())
        self.assertIn(SMTP_PASSWORD_ENV, pane.password_hint.text())
        mail = self._mail(self.service)
        with self.assertRaises(WorkspaceError):
            mail.require_available()
        with patch.dict(os.environ, {SMTP_PASSWORD_ENV: "from-environment"}):
            mail.require_available()
