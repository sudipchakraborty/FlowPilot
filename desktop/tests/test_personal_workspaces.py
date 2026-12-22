"""Check linked owners, isolation and session revocation using temporary libraries."""

import json
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flowpilot_desktop.collaboration.accounts import AccountStore
from flowpilot_desktop.core import WorkspaceError
from flowpilot_desktop.desktop_workspaces import LocalServices
from flowpilot_desktop.notifications import SmtpSettings
from flowpilot_desktop.workspace_library import WorkspaceLibrary, account_file
from tests.test_core import seed_data


class PersonalWorkspacesTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve() / "original.json"
        self.home.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.library = WorkspaceLibrary(self.home, self.home)
        self.accounts = AccountStore(account_file(self.home))
        self.user = self.accounts.bootstrap("admin", "original password", "admin@example.org")
        self.user = self.accounts.save_profile(self.user, display_name="Ada")

    def test_name_only_creation_is_flat_and_does_not_copy_credentials_or_teammates(self):
        self.accounts.save_account(self.user, "colleague", "editor", "someone else")
        original = account_file(self.home).read_bytes()
        first, actor = self.library.create_for("First", self.home, self.user)
        second, _ = self.library.create_for("Second", first, actor)
        fresh = WorkspaceLibrary(self.home, self.home)
        store = fresh.accounts(second)
        account = store.authenticate("admin", "original password")
        self.assertEqual((account.display_name, account.email, account.role), ("Ada", "admin@example.org", "admin"))
        self.assertEqual([a.username for a in store.list_accounts(account)], ["admin"])
        self.assertEqual(account_file(self.home).read_bytes(), original)
        self.assertFalse(json.loads(first.read_text(encoding="utf-8"))["items"])
        for path in (first, second):
            raw = account_file(path).read_text(encoding="utf-8")
            for secret in ("original password", '"hash"', '"salt"', '"stamp"', "admin@example.org", "Ada"):
                self.assertNotIn(secret, raw)
        self.assertEqual({key for key, _, _ in fresh.personal_choices(second, account)}, {self.home, first, second})
        self.assertEqual(fresh.accounts(first).resolve(account).display_name, "Ada")

    def test_password_rotation_separates_the_workspace_and_keeps_the_original_intact(self):
        child, actor = self.library.create_for("Child", self.home, self.user)
        store = self.library.accounts(child)
        before = account_file(child).read_bytes()
        fresh = store.save_profile(actor, display_name="Grace", current_password="original password",
                                   new_password="rotated password")
        self.assertEqual(fresh.display_name, "Grace")
        self.assertEqual(self.accounts.resolve(self.user).display_name, "Ada")
        with self.assertRaises(WorkspaceError):
            self.accounts.resolve(fresh)
        self.assertEqual(account_file(child).read_bytes(), before)
        with self.assertRaises(WorkspaceError):
            store.authenticate("admin", "original password")
        with self.assertRaises(WorkspaceError):
            self.accounts.authenticate("admin", "rotated password")
        self.assertEqual(store.authenticate("admin", "rotated password").display_name, "Grace")
        self.assertFalse(self.library.can_switch(self.home, self.user, child))
        self.assertFalse(self.library.can_switch(child, fresh, self.home))

    def test_identical_names_and_passwords_never_grant_unrelated_access(self):
        other, separate = self.library.create("Separate", "admin", "original password")
        child, actor = self.library.create_for("Independent child", other, separate)
        self.assertFalse(self.library.can_switch(self.home, self.user, other))
        self.assertFalse(self.library.can_switch(self.home, self.user, child))
        self.assertEqual([row[0] for row in self.library.personal_choices(self.home, self.user)], [self.home])
        self.assertTrue(self.library.can_switch(child, actor, other))
        self.assertFalse(self.library.can_switch(child, actor, self.home))
        with self.assertRaises(WorkspaceError):
            self.library.accounts(child).resolve(self.user)

    def test_owner_recovery_uses_the_original_relay_and_member_recovery_stays_local(self):
        child, actor = self.library.create_for("Child", self.home, self.user)
        original = LocalServices(self.home, library=self.library)
        local = LocalServices(child, library=self.library)
        local.accounts.save_account(actor, "teammate", "editor", "test password", email="team@example.org")
        original.notifications.save_settings(SmtpSettings(host="source.example.test", sender="from@example.org"))
        local.notifications.save_settings(SmtpSettings(host="child.example.test", sender="other@example.org"))
        with patch("flowpilot_desktop.notifications.smtp.smtplib.SMTP") as smtp:
            local.recovery.request("ADMIN", "admin@example.org")
            self.assertEqual(smtp.call_args.args[0], "source.example.test")
            sent = smtp.return_value.send_message.call_args.args[0]
            self.assertEqual(sent["To"], "admin@example.org")
            code = re.search(r"\b[0-9A-F]{4}(?:-[0-9A-F]{4}){5}\b", sent.get_content()).group()
            with self.assertRaises(WorkspaceError):
                original.recovery.reset("admin", "admin@example.org", code, "new user password")
            local.recovery.reset("admin", "admin@example.org", code, "new user password")
            with self.assertRaises(WorkspaceError):
                local.accounts.resolve(actor)
            self.accounts.authenticate("admin", "original password")
            with self.assertRaises(WorkspaceError):
                self.accounts.authenticate("admin", "new user password")
            local.accounts.authenticate("admin", "new user password")
            local.recovery.request("teammate", "team@example.org")
            self.assertEqual(smtp.call_args.args[0], "child.example.test")
            self.assertEqual(smtp.return_value.send_message.call_args.args[0]["To"], "team@example.org")

    def test_local_member_can_own_private_workspace_without_changing_original_role(self):
        self.accounts.save_account(self.user, "member", "viewer", "viewer password")
        member = self.accounts.authenticate("member", "viewer password")
        child, actor = self.library.create_for("Viewer projects", self.home, member)
        self.assertEqual(actor.role, "admin")
        self.assertEqual(self.accounts.resolve(actor).role, "viewer")
        self.assertFalse(self.library.can_switch(self.home, self.user, child))
        store = self.library.accounts(child)
        store.save_account(actor, "second", "admin", "another secret")
        second = store.authenticate("second", "another secret")
        with self.assertRaises(WorkspaceError):
            store.save_account(second, "member", "admin", "taken over")
        with self.assertRaises(WorkspaceError):
            store.remove_account(second, "member")
        self.accounts.remove_account(self.user, "member")
        self.accounts.save_account(self.user, "member", "viewer", "viewer password")
        replacement = self.accounts.authenticate("member", "viewer password")
        self.assertFalse(self.library.can_switch(self.home, replacement, child))
        with self.assertRaises(WorkspaceError):
            store.resolve(actor)
        with self.assertRaises(WorkspaceError):
            store.authenticate("member", "viewer password")
        self.assertEqual(store.resolve(second).role, "admin")
        with self.assertRaises(WorkspaceError):
            store.remove_account(second, "second")
        with self.assertRaises(WorkspaceError):
            store.save_account(second, "second", "viewer")
