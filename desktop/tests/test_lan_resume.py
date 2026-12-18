"""Automatic LAN sign-in against a disposable TLS host and an in-memory vault."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from flowpilot_desktop.collaboration import AccountStore, LanWorkspaceHost, RemoteWorkspace
from flowpilot_desktop.collaboration.lan_resume import lan_target, resume_lan
from flowpilot_desktop.core import JsonWorkspaceRepository
from tests.test_core import seed_data


class LanResumeTests(unittest.TestCase):
    def setUp(self):
        self.target = {"host": "127.0.0.1", "port": 45318, "fingerprint": "ab" * 32}
        self.vault = Mock(available=True)
        self.vault.load.return_value = ("owner", "temporary password")

    def test_target_retains_only_normalized_connection_coordinates(self):
        session = SimpleNamespace(is_remote=True, host=" 127.0.0.1 ", port=45318,
                                  fingerprint=":".join(["AB"] * 32), _token="private", account="private")
        self.assertEqual(lan_target(session), self.target)
        self.assertIsNone(lan_target(SimpleNamespace(data_path="workspace.json")))

    def test_invalid_routes_do_not_read_credentials_or_connect(self):
        with patch.object(RemoteWorkspace, "connect") as connect:
            for bad in ({"host": "https://other/path"}, {"host": ""}, {"port": True}, {"port": 65536},
                        {"port": "45318"}, {"fingerprint": None}, {"fingerprint": "z" * 64}):
                with self.subTest(bad=bad):
                    target = {**self.target, **bad}
                    self.assertIsNone(lan_target(SimpleNamespace(is_remote=True, **target)))
                    self.assertIsNone(resume_lan(target, self.vault, "owner"))
            for invalid in (None, [], {}):
                self.assertIsNone(resume_lan(invalid, self.vault, "owner"))
            self.assertIsNone(resume_lan(self.target, self.vault, ""))
        connect.assert_not_called()
        self.vault.load.assert_not_called()

    def test_missing_mismatched_or_unavailable_vault_never_attempts_a_login(self):
        with patch.object(RemoteWorkspace, "connect") as connect:
            self.assertIsNone(resume_lan(self.target, None, "owner"))
            self.assertIsNone(resume_lan(self.target, Mock(available=False), "owner"))
            for entry in (None, ("different", "valid password"), ("owner", ""), ("owner",), (None, None)):
                self.vault.load.return_value = entry
                self.assertIsNone(resume_lan(self.target, self.vault, "owner"))
            self.vault.load.side_effect = OSError("vault unavailable")
            self.assertIsNone(resume_lan(self.target, self.vault, "owner"))
        connect.assert_not_called()

    def test_transport_failure_or_wrong_returned_account_does_not_resume(self):
        with patch.object(RemoteWorkspace, "connect", side_effect=TimeoutError) as connect:
            self.assertIsNone(resume_lan(self.target, self.vault, "owner"))
        connect.assert_called_once()
        wrong = Mock()
        wrong.account.username = "someone"
        with patch.object(RemoteWorkspace, "connect", return_value=wrong):
            self.assertIsNone(resume_lan(self.target, self.vault, "owner"))
        wrong.close.assert_called_once()
        self.vault.forget.assert_not_called()

    def test_real_host_checks_the_pin_before_login_and_authenticates_again_on_startup(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        workspace = root / "workspace.json"
        workspace.write_text(json.dumps(seed_data()), encoding="utf-8")
        accounts = AccountStore(root / "accounts.json")
        owner = accounts.bootstrap("owner", "temporary password")
        host = LanWorkspaceHost(JsonWorkspaceRepository(workspace, None), accounts, root / "identity")
        host.start(port=0, discovery_port=None)
        self.addCleanup(host.stop)
        target = {**self.target, "port": host.port, "fingerprint": host.fingerprint}
        with patch.object(accounts, "authenticate", wraps=accounts.authenticate) as authenticate:
            self.assertIsNone(resume_lan({**target, "fingerprint": "00" * 32}, self.vault, "owner"))
            authenticate.assert_not_called()
            session = resume_lan({**target, "fingerprint": host.fingerprint.upper()}, self.vault, "OWNER")
            self.assertIsInstance(session, RemoteWorkspace)
            self.addCleanup(session.close)
            self.assertEqual(lan_target(session), target)
            self.assertEqual(session.read(), seed_data())
            self.vault.load.assert_called_with(f"lan:{host.fingerprint}")
            authenticate.assert_called_once_with("owner", "temporary password")
        accounts.save_profile(owner, current_password="temporary password", new_password="replacement password")
        self.assertIsNone(resume_lan(target, self.vault, "owner"))
