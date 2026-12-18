"""Check startup route persistence independently of visible Qt windows."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import QSettings

from flowpilot_desktop.collaboration import LanWorkspaceHost, RemoteWorkspace
from flowpilot_desktop.core import JsonWorkspaceRepository
from flowpilot_desktop.desktop_workspaces import LocalServices
from flowpilot_desktop.startup_session import StartupSession, local_scope
from flowpilot_desktop.workspace_library import WorkspaceLibrary
from tests.test_core import seed_data
from tests.test_sign_in_options import _MemoryStore


class StartupRouteTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.home = self.root / "home.json"
        self.home.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.library = WorkspaceLibrary(self.home, self.home)
        self.vault = _MemoryStore()
        self.accounts = self.library.accounts(self.home)
        self.owner = self.accounts.bootstrap("owner", "original password")
        self.vault.save(local_scope(self.home), "owner", "original password")

    def startup(self):
        settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        return StartupSession(self.library, settings, "session", self.vault)

    def services(self, path):
        return LocalServices(path, library=self.library)

    def test_upgrade_reopens_single_linked_account_using_existing_original_credential(self):
        personal, _ = self.library.create_for("Personal", self.home, self.owner)
        workspace, local = self.startup().resume(personal, self.services)
        self.assertEqual(workspace.account.username, "owner")
        self.assertEqual(workspace.data_path, personal)
        self.assertIsNone(self.vault.load(local.scope))

    def test_upgrade_does_not_guess_user_in_a_shared_workspace(self):
        personal, actor = self.library.create_for("Team", self.home, self.owner)
        self.library.accounts(personal).save_account(actor, "second", "editor", "second password")
        self.assertIsNone(self.startup().resume(personal, self.services))

    def test_deleted_and_recreated_login_is_not_the_original_user(self):
        self.accounts.save_account(self.owner, "member", "viewer", "member password")
        self.vault.save(local_scope(self.home), "member", "member password")
        route = self.startup()
        workspace, local = route.resume(self.home, self.services)
        route.activated(workspace, None)
        self.accounts.remove_account(self.owner, "member")
        self.accounts.save_account(self.owner, "member", "viewer", "member password")
        self.assertIsNone(self.startup().resume(self.home, self.services))

    def test_damaged_settings_do_not_enable_legacy_autologin(self):
        route = self.startup()
        route.settings.setValue("session", "invalid json")
        route.settings.sync()
        self.assertIsNone(self.startup().resume(self.home, self.services))

    def test_lan_route_opens_only_the_pinned_host_and_never_falls_through_to_local(self):
        host = LanWorkspaceHost(JsonWorkspaceRepository(self.home, None), self.accounts, self.root / "host")
        host.start(port=0, discovery_port=None)
        self.addCleanup(host.stop)
        self.vault.save(f"lan:{host.fingerprint}", "owner", "original password")
        remote = RemoteWorkspace.connect("127.0.0.1", host.port, host.fingerprint, "owner", "original password")
        self.addCleanup(remote.close)
        route = self.startup()
        route.activated(remote, True)
        saved = route.settings.value("session")
        self.assertNotIn(remote._token, saved)
        self.assertNotIn("original password", saved)
        session, local = self.startup().resume(self.home, self.services)
        self.addCleanup(session.close)
        self.assertIsNone(local)
        self.assertEqual(session.read(), seed_data())
        with patch.object(RemoteWorkspace, "connect", side_effect=TimeoutError) as connect:
            self.assertIsNone(self.startup().resume(self.home, self.services, explicit=True))
            connect.assert_not_called()
            self.assertIsNone(self.startup().resume(self.home, self.services))
            connect.assert_called_once()
        route.sign_out()
        with patch.object(RemoteWorkspace, "connect") as connect:
            self.assertIsNone(self.startup().resume(self.home, self.services))
            connect.assert_not_called()
