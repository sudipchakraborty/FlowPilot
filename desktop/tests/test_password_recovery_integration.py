"""Exercise password recovery over the real pinned HTTPS transport."""

import re
import tempfile
import unittest
from pathlib import Path
from queue import Queue

from flowpilot_desktop.collaboration import AccountStore, LanWorkspaceHost, RemoteWorkspace
from flowpilot_desktop.collaboration.recovery import PasswordRecovery
from flowpilot_desktop.core import JsonWorkspaceRepository, WorkspaceError
from flowpilot_desktop.notifications import NotificationService, SmtpSettings
from flowpilot_desktop.notifications.recovery import RecoveryEmail


_SEED = Path(__file__).resolve().parents[2] / "data" / "seed.json"
_OLD_PASSWORD = "existing-disposable-password"
_NEW_PASSWORD = "replacement-disposable-password"
_ADDRESS = "editor@example.test"


class PasswordRecoveryIntegrationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.repository = JsonWorkspaceRepository(self.root / "workspace.json", _SEED)
        self.accounts = AccountStore(self.root / "accounts.json")
        owner = self.accounts.bootstrap("owner", _OLD_PASSWORD)
        self.accounts.save_account(owner, "editor", "editor", _OLD_PASSWORD)
        self.notifications = NotificationService(self.repository.data_path, self.repository.read)
        self.delivered = Queue()
        self.mail = RecoveryEmail(
            self.notifications.settings,
            transport=lambda settings, notice: self.delivered.put((settings, notice)),
        )
        self.recovery = PasswordRecovery(
            self.accounts, self.mail.send_code, require_delivery=self.mail.require_available,
        )
        self.host = LanWorkspaceHost(
            self.repository, self.accounts, self.root / "identity", password_recovery=self.recovery,
        )
        self.host.start(port=0, discovery_port=None)
        self.addCleanup(self.host.stop)
        self.connection = ("127.0.0.1", self.host.port, self.host.fingerprint)

    def test_admin_enrolls_email_and_only_a_verified_host_can_reset(self):
        self.notifications.save_settings(SmtpSettings(host="relay.example.test", sender="flowpilot@example.test"))
        admin = RemoteWorkspace.connect(*self.connection, "owner", _OLD_PASSWORD)
        self.assertEqual(admin.save_account("editor", "editor", email=_ADDRESS).email, _ADDRESS)
        self.assertEqual(next(account.email for account in admin.list_accounts() if account.username == "editor"), _ADDRESS)
        editor = RemoteWorkspace.connect(*self.connection, "editor", _OLD_PASSWORD)
        self.assertEqual(editor.account.email, "")
        with self.assertRaisesRegex(WorkspaceError, "permission"):
            editor.save_account("editor", "editor", email="someone@example.test")

        with self.assertRaisesRegex(WorkspaceError, "fingerprint"):
            RemoteWorkspace.request_password_reset(*self.connection[:2], "00" * 32, "editor", _ADDRESS)
        RemoteWorkspace.request_password_reset(*self.connection, "unknown", _ADDRESS)
        RemoteWorkspace.request_password_reset(*self.connection, "editor", "wrong@example.test")
        RemoteWorkspace.request_password_reset(*self.connection, "editor", _ADDRESS)
        settings, notice = self.delivered.get(timeout=5)
        self.assertTrue(self.delivered.empty())
        self.assertEqual(settings.security, "starttls")
        self.assertEqual(notice.recipient, _ADDRESS)
        self.assertNotIn(_OLD_PASSWORD, notice.body)
        code = re.search(r"\b[0-9A-F]{4}(?:-[0-9A-F]{4}){5}\b", notice.body, re.IGNORECASE).group()
        self.assertEqual(self.notifications.status().pending, 0)

        RemoteWorkspace.reset_password(*self.connection, "editor", _ADDRESS, code, _NEW_PASSWORD)
        with self.assertRaisesRegex(WorkspaceError, "Sign in"):
            editor.read()
        with self.assertRaisesRegex(WorkspaceError, "Sign in"):
            RemoteWorkspace.connect(*self.connection, "editor", _OLD_PASSWORD)
        fresh = RemoteWorkspace.connect(*self.connection, "editor", _NEW_PASSWORD)
        self.assertEqual(fresh.read()["revision"], 0)

    def test_mail_setup_error_is_the_same_before_account_lookup(self):
        self.notifications.save_settings(SmtpSettings(
            host="relay.example.test", sender="flowpilot@example.test", security="plain",
        ))
        for username in ("editor", "unknown"):
            with self.subTest(username=username), self.assertRaises(WorkspaceError) as caught:
                RemoteWorkspace.request_password_reset(*self.connection, username, _ADDRESS)
            self.assertEqual(caught.exception.code, "recovery_mail_unavailable")
        self.assertTrue(self.delivered.empty())
