"""! Keep colliding sign-ins separate when a workspace moves to a different owner."""

import json
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from flowpilot_desktop.administration.service import SuperuserService
from flowpilot_desktop.core import WorkspaceError
from flowpilot_desktop.desktop_workspaces import DesktopWorkspaces, LocalServices
from flowpilot_desktop.notifications import NotificationService, SmtpSettings
from flowpilot_desktop.workspace_library import WorkspaceLibrary, account_file
from tests.test_core import seed_data


class OwnerAliasTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve() / "home.json"
        self.home.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.library = WorkspaceLibrary(self.home, self.home)
        self.original = self.library.accounts(self.home)
        self.owner = self.original.bootstrap("admin", "owner password", "owner@example.test")
        self.link = self.original.identity(self.owner, "")
        self.other, self.member = self.library.create("Transferred", "admin", "other password", "local@example.test")
        self.file = account_file(self.other)
        data = json.loads(self.file.read_text(encoding="utf-8"))
        data.pop("workspaceOwner", None)
        data["accounts"]["admin.2"] = {
            "role": "admin", "ownerWorkspace": self.link.workspace, "ownerUsername": self.link.username,
            "identity": self.link.identity,
        }
        self.file.write_text(json.dumps(data), encoding="utf-8")
        self.store = self.library.accounts(self.other)

    def test_alias_preserves_original_authority_and_separate_local_identity(self):
        self.assertEqual(self.store.owner_link(), self.link)
        self.assertEqual(self.store.owner_login(), "admin.2")
        alias = self.store.authenticate("ADMIN.2", "owner password")
        self.assertEqual(alias.username, "admin.2")
        self.assertEqual(self.store.identity(alias, self.other.parent.name), self.link)
        self.assertFalse(self.library.can_switch(self.other, self.member, self.home))
        self.assertNotEqual(self.store.identity(self.member, self.other.parent.name), self.link)
        with self.assertRaises(WorkspaceError):
            self.store.authenticate("admin", "owner password")
        with self.assertRaises(WorkspaceError):
            self.store.authenticate("admin.2", "other password")
        fresh = self.store.save_profile(alias, display_name="Owner", current_password="owner password",
                                        new_password="updated password")
        self.assertEqual((fresh.username, fresh.display_name), ("admin.2", "Owner"))
        self.assertEqual(self.original.authenticate("admin", "owner password").display_name, self.owner.display_name)
        with self.assertRaises(WorkspaceError):
            self.original.authenticate("admin", "updated password")
        self.assertFalse(SuperuserService.available(self.library, self.other, fresh))
        self.store.save_profile(self.member, display_name="Local")
        self.assertEqual(self.store.authenticate("admin", "other password").display_name, "Local")
        self.assertEqual(self.store.resolve(fresh).display_name, "Owner")
        with self.assertRaises(WorkspaceError):
            self.store.resolve(alias)

    def test_switch_both_directions_and_create_another_workspace_under_original_name(self):
        desktop = DesktopWorkspaces(self.library, self.home, settings_factory=Mock, restore=False)
        home = desktop._services(self.home)
        other = desktop._services(self.other)
        desktop.window = SimpleNamespace(workspace_path=self.home, repository=home.session(self.owner))
        transferred = desktop._resume(other)
        self.assertEqual(transferred.account.username, "admin.2")
        desktop.window = SimpleNamespace(workspace_path=self.other, repository=transferred)
        self.assertEqual(desktop._resume(home).account.username, "admin")
        new, actor = self.library.create_for("Another", self.other, transferred.account)
        self.assertEqual(actor.username, "admin")
        self.assertEqual(self.library.accounts(new).owner_link(), self.link)
        self.assertEqual(desktop._resume(desktop._services(new)).account.username, "admin")
        desktop.window.repository = other.session(self.member)
        self.assertIsNone(desktop._resume(home))
        self.assertIsNone(desktop._resume(desktop._services(new)))

    def test_real_transfer_does_not_grant_library_access_to_a_matching_local_login(self):
        service = SuperuserService(self.library, self.home, self.owner, "owner password")
        directory = service.directory()
        target = next(workspace for workspace in directory.workspaces if workspace.key)
        local = next(user for user in directory.users if user.key.workspace)
        original = next(user for user in directory.users if not user.key.workspace)
        service.transfer_workspace(target, local)
        self.assertFalse(self.library.can_switch(self.home, self.owner, self.other))
        target = next(workspace for workspace in service.directory().workspaces if workspace.key)
        login = service.transfer_workspace(target, original)
        self.assertNotEqual(login, local.key.username)
        alias = self.store.authenticate(login, "owner password")
        self.assertTrue(SuperuserService.available(self.library, self.other, alias))
        self.assertFalse(SuperuserService.available(self.library, self.other, self.member))
        self.assertEqual(SuperuserService(self.library, self.other, alias, "owner password").directory(), directory)

    def test_alias_mail_routes_recovery_to_its_own_provider_and_fails_after_transfer(self):
        local = LocalServices(self.other, library=self.library)
        home = LocalServices(self.home, library=self.library)
        owner = local.session(self.store.authenticate("admin.2", "owner password"))
        relay, _, validate = local.owner_mail_settings(owner)
        self.assertEqual(relay.path, home.notifications.path)
        validate()
        with self.assertRaises(WorkspaceError):
            local.owner_mail_settings(local.session(self.member))
        relay.save_settings(SmtpSettings(host="owner.example.test", sender="from@example.test"))
        local.notifications.save_settings(SmtpSettings(host="team.example.test", sender="other@example.test"))
        with patch("flowpilot_desktop.notifications.smtp.smtplib.SMTP") as smtp:
            local.recovery.request("admin", "local@example.test")
            self.assertEqual(smtp.call_args.args[0], "team.example.test")
            local.recovery.request("ADMIN.2", "owner@example.test")
            self.assertEqual(smtp.call_args.args[0], "owner.example.test")
            message = smtp.return_value.send_message.call_args.args[0]
            code = re.search(r"\b[0-9A-F]{4}(?:-[0-9A-F]{4}){5}\b", message.get_content()).group()
            local.recovery.reset("admin.2", "owner@example.test", code, "reset password")
            self.original.authenticate("admin", "owner password")
            with self.assertRaises(WorkspaceError):
                self.original.authenticate("admin", "reset password")
            self.store.authenticate("admin.2", "reset password")
            self.store.authenticate("admin", "other password")
            data = json.loads(self.file.read_text(encoding="utf-8"))
            del data["accounts"]["admin.2"]
            self.file.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(WorkspaceError):
                local.recovery.request("admin.2", "owner@example.test")
            with self.assertRaises(WorkspaceError):
                validate()

    def test_only_remembered_logins_with_matching_alias_receive_the_new_password(self):
        from tests.test_sign_in_options import _MemoryStore

        vault = _MemoryStore()
        desktop = DesktopWorkspaces(self.library, self.home, settings_factory=Mock, remember=vault, restore=False)
        home = desktop._services(self.home)
        other = desktop._services(self.other)
        alias = self.store.authenticate("admin.2", "owner password")
        vault.save(home.scope, "admin", "owner password")
        vault.save(other.scope, "admin.2", "owner password")
        with (patch("flowpilot_desktop.desktop_workspaces.WorkspaceWindow") as window,
              patch.object(NotificationService, "start")):
            desktop._activate(other.session(alias), other, remembered=True)
        self.addCleanup(desktop._resources.close)
        update = window.call_args.kwargs["on_password_changed"]
        update(alias.username, "new password")
        self.assertEqual(vault.load(other.scope), ("admin.2", "new password"))
        self.assertEqual(vault.load(home.scope), ("admin", "owner password"))
        vault.save(other.scope, "admin", "other password")
        update(alias.username, "another password")
        self.assertEqual(vault.load(other.scope), ("admin", "other password"))
        self.assertEqual(vault.load(home.scope), ("admin", "owner password"))
