"""Library administration with isolated accounts and disk-backed workspaces."""

import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flowpilot_desktop.administration.service import SuperuserService
from flowpilot_desktop.collaboration.accounts import AccountStore
from flowpilot_desktop.core import WorkspaceError
from flowpilot_desktop.workspace_library import WorkspaceLibrary, account_file
from tests.test_core import seed_data


class AdministrationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve() / "library.json"
        self.home.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.library = WorkspaceLibrary(self.home, self.home)
        # Existing libraries predate the superuser fields.
        self.admin = AccountStore(account_file(self.home)).bootstrap("alex", "original password")
        self.accounts = self.library.accounts(self.home)
        self.accounts.save_account(self.admin, "sam", "viewer", "another password")
        self.sam = self.accounts.authenticate("sam", "another password")
        self.service = self.unlock(self.home, self.admin)

    def unlock(self, path, actor, password="original password"):
        return SuperuserService(self.library, path, actor, password)

    def user(self, name, path=None):
        key = self.library.identifier(path or self.home)
        return next(u for u in self.service.directory().users if u.key.username == name and u.key.workspace == key)

    def workspace(self, path):
        return next(w for w in self.service.directory().workspaces if w.key == self.library.identifier(path))

    def test_only_original_library_administrator_can_open_and_reauthorization_is_live(self):
        self.accounts.save_account(self.admin, "other", "admin", "other password")
        other = self.accounts.authenticate("other", "other password")
        independent, twin = self.library.create("Other", "alex", "original password")
        personal, owner = self.library.create_for("Mine", self.home, self.admin)
        self.assertEqual(self.unlock(personal, owner).directory(), self.service.directory())
        for path, user, password in ((independent, twin, "original password"), (self.home, other, "other password"),
                                     (self.home, self.sam, "another password"), (self.home, self.admin, "wrong password")):
            with self.assertRaises(WorkspaceError):
                self.unlock(path, user, password)
        with self.assertRaises(WorkspaceError):
            self.accounts.save_account(other, "alex", "admin", "stolen password")
        with self.assertRaises(WorkspaceError):
            self.accounts.save_account(other, "alex", "admin", email="other@example.test")
        with self.assertRaises(WorkspaceError):
            self.accounts.remove_account(other, "alex")
        me = self.user("alex")
        self.assertTrue(me.is_superuser)
        with self.assertRaises(WorkspaceError):
            self.service.delete_user(replace(me, is_superuser=False, owned=0))
        with self.assertRaises(WorkspaceError):
            self.service.update_user(me, "viewer", "", "")
        self.service.reset_password(me, "replacement password")
        with self.assertRaises(WorkspaceError):
            self.service.directory()
        with self.assertRaises(WorkspaceError):
            self.service.reset_password(me, "another password")
        updated = self.accounts.authenticate("alex", "replacement password")
        self.assertTrue(self.unlock(self.home, updated, "replacement password").directory().users)

    def test_manage_independent_accounts_and_reject_recycled_name(self):
        other, actor = self.library.create("Independent", "alex", "another password")
        row = self.workspace(other)
        self.service.create_user(row, "sam", "editor", "Sam", "sam@example.test", "temporary password")
        store = self.library.accounts(other)
        original = store.authenticate("sam", "temporary password")
        self.assertEqual(original.display_name, "Sam")
        with self.assertRaises(WorkspaceError):
            self.service.create_user(row, "sam", "admin", "", "", "overwritten password")
        self.service.update_user(self.user("sam", other), "admin", "Sam B", "new@example.test")
        sam = self.user("sam", other)
        self.assertEqual((sam.display_name, sam.email, sam.role), ("Sam B", "new@example.test", "admin"))
        self.assertEqual(self.accounts.resolve(self.sam).role, "viewer")
        self.service.reset_password(sam, "new secret password")
        with self.assertRaises(WorkspaceError):
            store.resolve(original)
        with self.assertRaises(WorkspaceError):
            store.authenticate("sam", "temporary password")
        store.authenticate("sam", "new secret password")
        self.service.delete_user(sam)
        store.save_account(actor, "sam", "editor", "new user password")
        with self.assertRaises(WorkspaceError):
            self.service.delete_user(sam)
        store.authenticate("sam", "new user password")

    def test_workspace_transfer_moves_only_ownership_and_blocks_stale_actions(self):
        path, owner = self.library.create_for("Planning", self.home, self.admin)
        store = self.library.accounts(path)
        store.save_account(owner, "member", "viewer", "member password")
        before = path.read_bytes()
        old = self.workspace(path)
        self.service.transfer_workspace(old, self.user("sam"))
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(store.resolve(self.sam).role, "admin")
        self.assertEqual(self.accounts.resolve(self.sam).role, "viewer")
        self.assertTrue(self.library.can_switch(self.home, self.sam, path))
        self.assertFalse(self.library.can_switch(self.home, self.admin, path))
        with self.assertRaises(WorkspaceError):
            store.resolve(owner)
        with self.assertRaises(WorkspaceError):
            self.service.transfer_workspace(old, self.user("member", path))
        with self.assertRaises(WorkspaceError):
            self.service.delete_user(replace(self.user("sam"), owned=0))
        with self.assertRaises(WorkspaceError):
            self.accounts.remove_account(self.admin, "sam")
        self.service.transfer_workspace(self.workspace(path), self.user("member", path))
        self.assertEqual(store.authenticate("member", "member password").role, "admin")
        self.assertEqual(self.workspace(path).owner, self.user("member", path).key)
        self.service.delete_user(self.user("sam"))
        with self.assertRaises(WorkspaceError):
            self.accounts.resolve(self.sam)

    def test_home_and_imported_workspaces_are_transferable_and_founder_is_protected(self):
        other, actor = self.library.create("Other", "alex", "independent password")
        other_alex = self.user("alex", other)
        self.service.transfer_workspace(self.workspace(self.home), other_alex)
        self.assertEqual(self.workspace(self.home).owner, other_alex.key)
        self.assertEqual(self.accounts.authenticate("alex", "original password").username, "alex")
        self.assertTrue(self.library.can_switch(other, actor, self.home))
        self.assertTrue(self.user("alex").is_superuser)
        self.assertFalse(self.user("alex", other).is_superuser)
        self.service.transfer_workspace(self.workspace(other), self.user("sam"))
        self.assertTrue(self.library.can_switch(self.home, self.sam, other))
        self.service.transfer_workspace(self.workspace(self.home), self.user("alex"))
        self.assertFalse(self.library.can_switch(other, actor, self.home))
        self.service.delete_user(other_alex)
        self.assertTrue(self.user("alex").is_superuser)

    def test_project_moves_to_a_recipient_owned_destination_only_and_checks_revisions(self):
        path, _ = self.library.create_for("Sam's projects", self.home, self.sam)
        source, dest = self.workspace(self.home), self.workspace(path)
        project = source.projects[0]
        self.assertEqual(project.count, 3)
        with self.assertRaises(WorkspaceError):
            self.service.transfer_project(source, project, self.user("alex"), dest, "")
        self.assertEqual(self.service.transfer_project(source, project, self.user("sam"), dest, ""), 3)
        self.assertEqual(len(self.workspace(self.home).projects), 1)
        self.assertEqual(self.workspace(path).projects[0].title, project.title)
        with self.assertRaises(WorkspaceError):
            self.service.transfer_project(source, source.projects[1], self.user("sam"), dest, "")
        source = self.workspace(self.home)
        self.assertEqual(self.service.transfer_project(source, source.projects[0], self.user("sam"), None, "Delivery"), 2)
        created = next(w for w in self.service.directory().workspaces if w.name == "Delivery")
        self.assertEqual(created.owner, self.user("sam").key)
        self.assertEqual(created.projects[0].count, 2)
        self.assertFalse(self.workspace(self.home).projects)

    def test_failed_move_leaves_no_new_empty_workspace(self):
        source = self.workspace(self.home)
        with patch("flowpilot_desktop.administration.service.move_project", side_effect=WorkspaceError("busy")):
            with self.assertRaises(WorkspaceError):
                self.service.transfer_project(source, source.projects[0], self.user("sam"), None, "Planning")
        self.assertEqual(self.service.directory().workspaces, (source,))

    def test_preflight_rejects_external_links_before_allocating_a_workspace(self):
        sample = seed_data()
        sample["items"][2]["predecessorIds"] = ["peer"]
        self.home.write_text(json.dumps(sample), encoding="utf-8")
        source = self.workspace(self.home)
        with self.assertRaisesRegex(WorkspaceError, "dependency"):
            self.service.transfer_project(source, source.projects[0], self.user("sam"), None, "Delivery")
        self.assertFalse(self.library.directory.exists())

    def test_reset_retires_matching_saved_sign_ins_and_never_copies_a_secret(self):
        child, _ = self.library.create_for("Personal", self.home, self.sam)
        other, _ = self.library.create("Team", "sam", "team account")
        forgotten = []
        service = SuperuserService(self.library, self.home, self.admin, "original password",
                                   forget=lambda path, login: forgotten.append((path, login)))
        service.transfer_workspace(self.workspace(other), self.user("sam"))
        service.reset_password(self.user("sam"), "replacement password")
        self.assertEqual(forgotten, [(self.home, "sam")])
        self.assertEqual(self.library.accounts(other).authenticate("sam", "team account").username, "sam")
        for path in (self.home, child, other):
            self.assertNotIn("replacement password", account_file(path).read_text(encoding="utf-8"))
        with self.assertRaises(WorkspaceError):
            self.library.accounts(other).authenticate("sam.2", "replacement password")
        self.assertEqual(self.library.accounts(other).authenticate("sam.2", "another password").role, "admin")

    def test_nested_projects_have_complete_counts_and_can_move_independently(self):
        sample = seed_data()
        sample["items"][1]["parentId"] = "epic"
        self.home.write_text(json.dumps(sample), encoding="utf-8")
        source = self.workspace(self.home)
        self.assertEqual([p.count for p in source.projects], [5, 2])
        self.assertEqual(self.service.transfer_project(source, source.projects[1], self.user("sam"), None, "New"), 2)
        self.assertEqual(self.workspace(self.home).projects[0].count, 3)
