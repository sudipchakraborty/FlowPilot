"""Library group administration and identity boundaries in disposable account stores."""

import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from flowpilot_desktop.administration.service import SuperuserService
from flowpilot_desktop.core import WorkspaceError
from flowpilot_desktop.workspace_library import WorkspaceLibrary, account_file
from tests.test_core import seed_data


class GroupManagementTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve() / "home.json"
        self.home.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.lib = WorkspaceLibrary(self.home, self.home)
        self.store = self.lib.accounts(self.home)
        self.admin = self.store.bootstrap("lead", "lead password")
        self.store.save_account(self.admin, "jay", "editor", "example password")
        self.jay = self.store.authenticate("jay", "example password")
        self.key = self.store.identity(self.jay, "")
        self.service = SuperuserService(self.lib, self.home, self.admin, "lead password")
        self.home_row = self.service.directory().workspaces[0]

    def restrict(self, workspace, grants):
        policy = self.service.group_policy(workspace)
        self.service.set_group_policy(workspace, policy, grants)

    def test_creation_requires_authority_and_revalidates_selected_users(self):
        with self.assertRaises(WorkspaceError):
            SuperuserService(self.lib, self.home, self.jay, "example password")
        for name in ("", "  ", "a" * 81, "Hidden\nName"):
            with self.assertRaises(WorkspaceError):
                self.service.save_group(None, name, {self.key})
        group = self.service.save_group(None, "  Design  ", {self.key})
        self.assertEqual(group.name, "Design")
        self.assertEqual(group.members, {self.key})
        with self.assertRaises(WorkspaceError):
            self.service.save_group(None, "dESIgn", set())
        with self.assertRaises(WorkspaceError):
            self.store.remove_account(self.admin, "jay")
        new = self.service.save_group(group, "Planning", set())
        with self.assertRaises(WorkspaceError):
            self.service.delete_group(group)
        self.store.remove_account(self.admin, "jay")
        self.store.save_account(self.admin, "jay", "viewer", "another password")
        with self.assertRaises(WorkspaceError):
            self.service.save_group(new, new.name, {self.key})
        self.service.delete_group(new)
        self.assertEqual(self.service.groups(), ())
        self.store.save_profile(self.admin, current_password="lead password", new_password="changed password")
        with self.assertRaises(WorkspaceError):
            self.service.save_group(None, "Unauthorized", set())

    def test_policy_rejects_stale_edits_unknown_groups_and_elevated_roles(self):
        group = self.service.save_group(None, "Staff", {self.key})
        policy = self.service.group_policy(self.home_row)
        for grants in ({group.id: "admin"}, {"fake": "read"}, {group.id: ""}):
            with self.assertRaises(WorkspaceError):
                self.service.set_group_policy(self.home_row, policy, grants)
        self.restrict(self.home_row, {group.id: "read"})
        with self.assertRaises(WorkspaceError):
            self.service.set_group_policy(self.home_row, policy, {})
        with self.assertRaises(WorkspaceError):
            self.service.delete_group(group)
        self.assertEqual(self.store.resolve(self.admin).role, "admin")
        reader = self.store.authenticate("jay", "example password")
        self.assertEqual(reader.role, "viewer")
        fresh = self.store.save_profile(reader, current_password="example password", new_password="rotated password")
        self.assertEqual(fresh.role, "viewer")
        self.restrict(self.home_row, {})
        self.assertEqual(self.store.authenticate("jay", "rotated password").role, "editor")
        for old in (self.jay, reader, fresh):
            with self.assertRaises(WorkspaceError):
                self.store.resolve(old)

    def test_same_name_group_login_is_distinct_and_uses_the_original_profile(self):
        target, owner = self.lib.create("Studio", "jay", "target password")
        workspace = next(w for w in self.service.directory().workspaces if w.key)
        group = self.service.save_group(None, "Team", {self.key})
        grants = {group.id: "view"}
        logins = self.service.group_logins(workspace, grants)
        self.assertEqual(logins[self.key], "jay.2")
        self.assertEqual(logins[workspace.owner], "jay")
        self.restrict(workspace, grants)
        accounts = self.lib.accounts(target)
        self.assertEqual(self.lib.login_for(self.home, self.jay, target), "jay.2")
        linked = accounts.resolve(replace(self.jay, username="jay.2"))
        self.assertEqual(linked.role, "view")
        self.assertEqual(accounts.identity(linked, workspace.key), self.key)
        self.assertEqual(accounts.resolve(owner).role, "admin")
        accounts.save_profile(linked, display_name="Guest Jay")
        self.assertEqual(self.store.resolve(self.jay).display_name, "Guest Jay")
        self.assertEqual(accounts.resolve(owner).display_name, "")
        self.assertEqual(accounts.authenticate("jay.2", "example password").role, "view")
        self.assertEqual(self.lib.login_for(target, linked, self.home), "jay")

    def test_local_block_wins_and_unchanged_members_keep_their_session(self):
        self.store.save_account(self.admin, "other", "viewer", "other password")
        other = self.store.identity(self.store.authenticate("other", "other password"), "")
        group = self.service.save_group(None, "Team", {self.key, other})
        self.restrict(self.home_row, {group.id: "write"})
        member = self.store.authenticate("jay", "example password")
        self.service.save_group(group, "Team", {self.key})
        self.assertEqual(self.store.resolve(member).role, "editor")
        rows = self.service.permissions(self.home_row)
        self.service.set_permissions(self.home_row, rows, {"lead", "other"})
        with self.assertRaises(WorkspaceError):
            self.store.authenticate("jay", "example password")
        with self.assertRaises(WorkspaceError):
            self.store.resolve(member)
        with self.assertRaises(WorkspaceError):
            self.store.authenticate("other", "other password")

    def test_child_previously_opened_as_a_library_keeps_only_its_workspace_owner(self):
        child, owner = self.lib.create("Review", "boss", "owner password")
        standalone = WorkspaceLibrary(child, self.home).accounts(child)
        standalone.save_account(owner, "outsider", "admin", "outsider password")
        self.assertEqual(standalone._read().library_admin, "boss")
        row = next(w for w in self.service.directory().workspaces if w.key)
        group = self.service.save_group(None, "Staff", {self.key})
        self.restrict(row, {group.id: "view"})
        accounts = self.lib.accounts(child)
        self.assertEqual(accounts.resolve(owner).role, "admin")
        self.assertIsNone(accounts._read().library_admin)
        self.assertEqual(accounts.authenticate("jay", "example password").role, "view")
        with self.assertRaises(WorkspaceError):
            accounts.authenticate("outsider", "outsider password")

    def test_workspace_admin_cannot_take_over_group_credentials_and_reset_leaves_aliases_intact(self):
        self.store.save_account(self.admin, "deputy", "admin", "deputy password")
        deputy = self.store.authenticate("deputy", "deputy password")
        target, _ = self.lib.create("Studio", "jay", "target password")
        row = next(w for w in self.service.directory().workspaces if w.key)
        group = self.service.save_group(None, "Staff", {self.key})
        self.restrict(row, {group.id: "read"})
        for changes in ({"email": "other@example.org"}, {"password": "new user password"}):
            with self.assertRaises(WorkspaceError) as denied:
                self.store.save_account(deputy, "jay", "editor", **changes)
            self.assertEqual(denied.exception.status, 403)
        cleared = []
        service = SuperuserService(self.lib, self.home, self.admin, "lead password",
                                   forget=lambda path, login: cleared.append((path, login)))
        user = next(u for u in service.directory().users if u.key == self.key)
        service.reset_password(user, "changed group password")
        self.assertEqual(cleared, [(self.home, "jay")])
        self.assertEqual(self.lib.accounts(target).authenticate("jay.2", "example password").role, "viewer")
        with self.assertRaises(WorkspaceError):
            self.lib.accounts(target).authenticate("jay.2", "changed group password")

    def test_bad_group_data_is_rejected_instead_of_reverting_to_direct_roles(self):
        team = self.service.save_group(None, "Team", {self.key})
        self.restrict(self.home_row, {team.id: "read"})
        file = account_file(self.home)
        raw = file.read_text(encoding="utf-8")
        self.assertEqual(json.loads(raw)["version"], 3)
        for key, bad in (("grants", {team.id: "admin"}), ("groups", None), ("revision", "")):
            data = json.loads(raw)
            data["groupAccess"][key] = bad
            file.write_text(json.dumps(data))
            with self.assertRaises(WorkspaceError) as errors:
                self.store.resolve(self.jay)
            self.assertEqual(errors.exception.code, "invalid_accounts")
