"""! Exercise a single manual sign-in across a disposable local library, without Qt or a vault."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flowpilot_desktop.administration.service import SuperuserService
from flowpilot_desktop.collaboration import accounts
from flowpilot_desktop.core import WorkspaceError
from flowpilot_desktop.workspace_library import WorkspaceLibrary, account_file
from tests.test_core import seed_data


class LibrarySignInTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve() / "first.json"
        self.home.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.library = WorkspaceLibrary(self.home, self.home)
        self.users = self.library.accounts(self.home)
        self.owner = self.users.bootstrap("owner", "initial password")

    def rejected(self, login, secret):
        with self.assertRaises(WorkspaceError) as failed:
            self.library.authenticate(login, secret, preferred=self.home)
        self.assertEqual(failed.exception.code, "authentication_required")
        self.assertEqual(str(failed.exception), str(accounts.credentials_required()))

    def test_resolves_only_this_user_before_reading_any_project_names(self):
        self.users.save_account(self.owner, "writer", "editor", "writer password")
        writer = self.users.authenticate("writer", "writer password")
        one, _ = self.library.create_for("One", self.home, writer)
        two, _ = self.library.create_for("Two", self.home, writer)
        unrelated, _ = self.library.create("Unrelated", "another", "writer password")
        self.library.create_for("Private", self.home, self.owner)
        with patch.object(self.library, "choices", side_effect=AssertionError("Enumerated names")):
            path, actor = self.library.authenticate(" Writer ", "writer password", preferred=unrelated)
            self.rejected("missing", "writer password")
        self.assertEqual((path, actor.username, actor.role), (self.home, "writer", "editor"))
        self.assertEqual({p for p, _, _ in self.library.personal_choices(path, actor)}, {self.home, one, two})
        path, actor = self.library.authenticate("writer", "writer password", preferred=two)
        self.assertEqual((path, actor.role), (two, "admin"))

    def test_owner_password_changes_route_independently_of_last_open_workspace(self):
        a, actor = self.library.create("Personal", "owner", "private password")
        b, linked = self.library.create_for("Business", a, actor)
        other = self.library.accounts(b)
        other.save_account(linked, "second", "admin", "colleague password")
        other.save_profile(linked, current_password="private password", new_password="business password")
        for preferred, expected, login, password in (
                (a, b, "owner", "business password"), (b, a, "owner", "private password"),
                (b, self.home, "owner", "initial password"), (a, b, "second", "colleague password")):
            with self.subTest(expected=expected):
                path, account = self.library.authenticate(login, password, preferred=preferred)
                self.assertEqual(path, expected)
                self.assertEqual([p for p, _, _ in self.library.personal_choices(path, account)], [expected])
        self.rejected("second", "business password")
        self.rejected("owner", "colleague password")

    def test_unrelated_owners_with_identical_credentials_do_not_merge(self):
        other, _ = self.library.create("Other", "owner", "initial password")
        for preferred in (other, self.home):
            path, account = self.library.authenticate("owner", "initial password", preferred=preferred)
            self.assertEqual(path, preferred)
            self.assertEqual([p for p, _, _ in self.library.personal_choices(path, account)], [preferred])

    def test_group_alias_uses_its_live_role_and_revocation_wins_over_the_last_destination(self):
        self.users.save_account(self.owner, "reader", "viewer", "reader password")
        reader = self.users.authenticate("reader", "reader password")
        member = self.users.identity(reader, "")
        other, lead = self.library.create("Team", "lead", "team password")
        team = self.library.accounts(other)
        team.save_account(lead, "reader", "admin", "different password")
        admin = SuperuserService(self.library, self.home, self.owner, "initial password")
        group = admin.save_group(None, "Members", {member})
        workspace = next(w for w in admin.directory().workspaces if w.key == self.library.identifier(other))
        admin.set_group_policy(workspace, admin.group_policy(workspace), {group.id: "view"})
        alias = team.login_for(member)
        self.assertNotEqual(alias, "reader")
        self.rejected("reader", "different password")
        found, actor = self.library.authenticate(alias, "reader password", preferred=self.home)
        self.assertEqual((found, actor.role), (other, "view"))
        self.assertEqual({p for p, *_ in self.library.personal_choices(found, actor)}, {self.home, other})
        admin.set_group_policy(workspace, admin.group_policy(workspace), {})
        self.rejected(alias, "reader password")
        with self.assertRaises(WorkspaceError):
            team.resolve(actor)

    def test_failed_login_checks_shared_credential_once_and_unknown_user_does_password_work(self):
        for label in ("One", "Two", "Three"):
            self.library.create_for(label, self.home, self.owner)
        with patch.object(accounts, "_password_hash", wraps=accounts._password_hash) as verify:
            self.rejected("owner", "wrong password")
            self.assertEqual(verify.call_count, 1)
            self.rejected("stranger", "wrong password")
            self.assertEqual(verify.call_count, 2)

    def test_disabled_login_and_broken_sibling_do_not_grant_access_or_hide_healthy_login(self):
        self.users.save_account(self.owner, "staff", "viewer", "former password")
        with self.users._locked_data() as data:
            self.users._set_local_access(data.records["staff"], False)
            self.users._write(data)
        broken, _ = self.library.create("Broken", "staff", "other password")
        account_file(broken).write_text("broken", encoding="utf-8")
        healthy, _ = self.library.create("Working", "staff", "current password")
        self.rejected("staff", "former password")
        chosen, actor = self.library.authenticate("staff", "current password", preferred=broken)
        self.assertEqual((chosen, actor.username), (healthy, "staff"))
        self.assertEqual(account_file(broken).read_text(encoding="utf-8"), "broken")
