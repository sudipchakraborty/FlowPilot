"""Check startup route persistence independently of visible Qt windows."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import QSettings

from flowpilot_desktop.administration.service import SuperuserService
from flowpilot_desktop.collaboration import LanWorkspaceHost, RemoteWorkspace, service
from flowpilot_desktop.core import JsonWorkspaceRepository
from flowpilot_desktop.desktop_workspaces import LocalServices
from flowpilot_desktop.startup_session import StartupSession, local_scope
from flowpilot_desktop.workspace_library import WorkspaceLibrary
from tests.test_core import seed_data
from tests.test_sign_in_options import _MemoryStore


class _LoopbackServer(service._WorkspaceHTTPServer):
    def server_bind(self):
        self.server_address = ("127.0.0.1", self.server_address[1])
        super().server_bind()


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

    def test_password_change_in_an_original_workspace_keeps_linked_vault_entries(self):
        personal, _ = self.library.create_for("Team", self.home, self.owner)
        self.vault.save(local_scope(personal), "owner", "original password")
        route = self.startup()
        workspace, _ = route.resume(self.home, self.services)
        route.activated(workspace, None)
        updated = workspace.save_profile(current_password="original password", new_password="changed password")
        route.password_changed(workspace, updated.username, "changed password")
        self.assertEqual(self.vault.load(local_scope(personal)), ("owner", "original password"))
        reopened, _ = self.startup().resume(self.home, self.services)
        self.assertEqual(reopened.account.username, "owner")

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

    def lan_host(self):
        host = LanWorkspaceHost(JsonWorkspaceRepository(self.home, None), self.accounts, self.root / "host")
        with patch.object(service, "_WorkspaceHTTPServer", _LoopbackServer):
            host.start(port=0, discovery_port=None)
        self.addCleanup(host.stop)
        return host

    def test_lan_resume_requires_the_same_person_after_a_group_alias_is_reassigned(self):
        # Both original accounts have identical login text and password but independent identities.
        for name in ("North", "South"):
            self.library.create(name, "sam", "shared test password")
        admin = SuperuserService(self.library, self.home, self.owner, "original password")
        directory = admin.directory()
        first, second = [user.key for user in directory.users if user.key.username == "sam"]
        home = next(row for row in directory.workspaces if not row.key)
        group = admin.save_group(None, "Reviewers", {first})
        admin.set_group_policy(home, admin.group_policy(home), {group.id: "read"})
        host = self.lan_host()
        self.vault.save(f"lan:{host.fingerprint}", "sam", "shared test password")
        remote = RemoteWorkspace.connect("127.0.0.1", host.port, host.fingerprint, "sam", "shared test password")
        self.addCleanup(remote.close)
        self.startup().activated(remote, True)
        reopened, _ = self.startup().resume(self.home, self.services)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.document_scope, remote.document_scope)
        admin.save_group(group, group.name, {second})
        self.assertEqual(self.accounts.login_for(second), "sam")
        self.assertIsNone(self.startup().resume(self.home, self.services))

    def test_lan_password_change_refreshes_only_the_pinned_destination(self):
        host = self.lan_host()
        self.vault.save(f"lan:{host.fingerprint}", "owner", "original password")
        remote = RemoteWorkspace.connect("127.0.0.1", host.port, host.fingerprint, "owner", "original password")
        self.addCleanup(remote.close)
        route = self.startup()
        route.activated(remote, True)
        updated = remote.save_profile(current_password="original password", new_password="changed password")
        route.password_changed(remote, updated.username, "changed password")
        self.assertEqual(self.vault.load(local_scope(self.home)), ("owner", "original password"))
        opened, _ = self.startup().resume(self.home, self.services)
        self.addCleanup(opened.close)
        self.assertEqual(opened.fingerprint, host.fingerprint)

    def test_late_lan_password_callback_cannot_replace_a_recreated_login(self):
        host = self.lan_host()
        self.accounts.save_account(self.owner, "member", "viewer", "first password")
        prior = RemoteWorkspace.connect("127.0.0.1", host.port, host.fingerprint, "member", "first password")
        self.addCleanup(prior.close)
        self.accounts.remove_account(self.owner, "member")
        self.accounts.save_account(self.owner, "member", "viewer", "second password")
        current = RemoteWorkspace.connect("127.0.0.1", host.port, host.fingerprint, "member", "second password")
        self.addCleanup(current.close)
        scope = f"lan:{host.fingerprint}"
        self.vault.save(scope, "member", "second password")
        route = self.startup()
        route.activated(current, True)
        route.password_changed(prior, "member", "changed password")
        self.assertEqual(self.vault.load(scope), ("member", "second password"))

    def test_legacy_lan_host_can_resume_until_a_stable_identity_is_remembered(self):
        host = self.lan_host()
        self.vault.save(f"lan:{host.fingerprint}", "owner", "original password")
        login = host._login

        def legacy_login(address, payload):
            result = login(address, payload)
            result.pop("documentScope")
            return result

        with patch.object(host, "_login", legacy_login):
            remote = RemoteWorkspace.connect("127.0.0.1", host.port, host.fingerprint, "owner", "original password")
            self.addCleanup(remote.close)
            self.startup().activated(remote, True)
            legacy, _ = self.startup().resume(self.home, self.services)
            self.addCleanup(legacy.close)
            self.assertIsNone(legacy.document_scope)
        upgraded = self.startup()
        current, _ = upgraded.resume(self.home, self.services)
        self.addCleanup(current.close)
        upgraded.activated(current, None)
        with patch.object(host, "_login", legacy_login):
            self.assertIsNone(self.startup().resume(self.home, self.services))

    def test_lan_route_opens_only_the_pinned_host_and_never_falls_through_to_local(self):
        host = self.lan_host()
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
