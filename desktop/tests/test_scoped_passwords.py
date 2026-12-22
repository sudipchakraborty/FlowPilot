"""! Password changes for linked owners and group members in disposable workspace libraries."""

import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flowpilot_desktop.administration.service import SuperuserService
from flowpilot_desktop.collaboration import LanWorkspaceHost, LocalWorkspace, RemoteWorkspace, service
from flowpilot_desktop.collaboration.workspace_credentials import separate_login
from flowpilot_desktop.core import JsonWorkspaceRepository, WorkspaceError
from flowpilot_desktop.workspace_library import WorkspaceLibrary
from tests.test_core import seed_data
from tests.test_group_authorization import _LoopbackServer


class ScopedPasswordTests(unittest.TestCase):
    """! Exercise persisted logins, live grants and session revocation through desktop and LAN APIs."""

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.home = self.root / "home.json"
        self.home.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.library = WorkspaceLibrary(self.home, self.home)
        self.original = self.library.accounts(self.home)
        self.owner = self.original.bootstrap("founder", "initial password")
        self.identity = self.original.identity(self.owner, "")

    def local(self, path, actor):
        return LocalWorkspace(JsonWorkspaceRepository(path, None), self.library.accounts(path), actor)

    def host(self, path):
        """! Bind TLS only to loopback and disable discovery for this temporary workspace."""
        host = LanWorkspaceHost(JsonWorkspaceRepository(path, None), self.library.accounts(path),
                                self.root / "tls" / self.library.identifier(path))
        with patch.object(service, "_WorkspaceHTTPServer", _LoopbackServer):
            host.start(port=0, discovery_port=None)
        self.addCleanup(host.stop)
        return host

    def connect(self, host, name, password):
        session = RemoteWorkspace.connect("127.0.0.1", host.port, host.fingerprint, name, password)
        self.addCleanup(session.close)
        return session

    def denied(self, operation, *args):
        with self.assertRaises(WorkspaceError) as error:
            operation(*args)
        self.assertEqual(error.exception.status, 401)

    def test_local_change_isolates_one_child_from_home_and_sibling(self):
        first, owner = self.library.create_for("First", self.home, self.owner)
        second, sibling = self.library.create_for("Second", self.home, self.owner)
        session = self.local(first, owner)
        peer = self.local(first, self.library.accounts(first).authenticate("founder", "initial password"))
        updated = session.save_profile(current_password="initial password", new_password="first password")
        self.assertEqual(session.read()["revision"], 0)
        self.denied(peer.read)

        # Reopen from disk to rule out a password override that only lives in one session.
        reopened = WorkspaceLibrary(self.home, self.home)
        changed = reopened.accounts(first)
        self.assertEqual(changed.identity(updated, reopened.identifier(first)), self.identity)
        self.assertEqual(changed.authenticate("founder", "first password").role, "admin")
        self.denied(changed.authenticate, "founder", "initial password")
        for path, previous in ((self.home, self.owner), (second, sibling)):
            with self.subTest(workspace=path.name):
                unaffected = reopened.accounts(path)
                self.denied(unaffected.authenticate, "founder", "first password")
                self.assertEqual(unaffected.authenticate("founder", "initial password").role, "admin")
                self.assertEqual(unaffected.resolve(previous).role, "admin")
                self.denied(unaffected.resolve, updated)
                self.denied(changed.resolve, previous)

        with self.assertRaises(WorkspaceError) as error:
            session.save_profile(current_password="initial password", new_password="wrong change")
        self.assertEqual(error.exception.code, "invalid_current_password")
        session.save_profile(current_password="first password", new_password="second change")
        self.denied(changed.resolve, updated)
        fresh = changed.authenticate("founder", "second change")
        self.assertTrue(fresh.separate_login)
        self.assertEqual(fresh.role, "admin")

    def test_existing_child_owner_can_split_a_link_without_password_or_project_changes(self):
        source, owner = self.library.create("Source", "owner", "initial password")
        target, actor = self.library.create_for("Target", source, owner)
        original, linked = self.library.accounts(source), self.library.accounts(target)
        linked.save_account(actor, "colleague", "editor", "colleague password")
        key = self.library.identifier(target)
        preserved = {path: path.read_bytes() for path in (self.home, source, target, linked.path)}
        with original._locked_data() as data:
            record = separate_login(data.records["owner"], key)
            self.assertIs(separate_login(record, key), record)
            data.records["owner"] = record
            original._write(data)
        self.assertEqual(json.loads(original.path.read_text(encoding="utf-8"))["version"], 4)
        self.assertNotIn(b"initial password", original.path.read_bytes())
        self.denied(linked.resolve, actor)
        one = original.authenticate("owner", "initial password")
        two = linked.authenticate("owner", "initial password")
        self.assertEqual(self.library.personal_choices(source, one), [(source, "Source", True)])
        self.assertEqual(self.library.personal_choices(target, two), [(target, "Target", True)])
        updated = original.save_profile(one, current_password="initial password", new_password="fresh password")
        self.assertEqual(self.library.personal_choices(source, updated), [(source, "Source", True)])
        self.denied(original.authenticate, "owner", "initial password")
        self.denied(linked.authenticate, "owner", "fresh password")
        self.assertEqual(linked.authenticate("owner", "initial password").role, "admin")
        self.assertEqual(linked.authenticate("colleague", "colleague password").role, "editor")
        self.assertEqual({path: path.read_bytes() for path in preserved}, preserved)

    def test_malformed_or_downgraded_scoped_credentials_do_not_revert_to_shared_access(self):
        child, owner = self.library.create_for("Child", self.home, self.owner)
        accounts = self.library.accounts(child)
        accounts.save_profile(owner, current_password="initial password", new_password="new password")
        raw = self.original.path.read_text(encoding="utf-8")
        for bad in ("downgrade", "missing", "invalid_scope", "extra_role"):
            with self.subTest(bad=bad):
                data = json.loads(raw)
                rows = data["accounts"]["founder"]["workspaceLogins"]
                profile = rows[self.library.identifier(child)]
                if bad == "downgrade":
                    data["version"] = 3
                elif bad == "missing":
                    del profile["hash"]
                elif bad == "invalid_scope":
                    rows[""] = profile
                else:
                    profile["role"] = "admin"
                self.original.path.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(WorkspaceError) as error:
                    accounts.authenticate("founder", "initial password")
                self.assertEqual(error.exception.code, "invalid_accounts")

    def test_original_change_preserves_both_existing_children_and_their_sessions(self):
        children = [self.library.create_for(name, self.home, self.owner) for name in ("First", "Second")]
        updated = self.original.save_profile(self.owner, current_password="initial password",
                                             new_password="home password")
        self.denied(self.original.resolve, self.owner)
        self.denied(self.original.authenticate, "founder", "initial password")
        self.assertEqual(self.original.authenticate("founder", "home password").role, "admin")
        self.assertEqual(self.original.identity(updated, ""), self.identity)
        for path, previous in children:
            with self.subTest(workspace=path.parent.name):
                child = self.library.accounts(path)
                self.denied(child.authenticate, "founder", "home password")
                self.assertEqual(child.authenticate("founder", "initial password").role, "admin")
                self.assertEqual(child.identity(previous, self.library.identifier(path)), self.identity)
                self.assertTrue(child.resolve(previous).separate_login)
                self.denied(child.resolve, updated)
                # The old home session may have the same credential stamp as this preserved grant.
                self.denied(child.resolve, self.owner)
                self.denied(self.original.resolve, previous)

    def test_home_rotation_keeps_an_already_changed_child_and_an_unchanged_child_distinct(self):
        first, owner = self.library.create_for("First", self.home, self.owner)
        second, sibling = self.library.create_for("Second", self.home, self.owner)
        store = self.library.accounts(first)
        changed = store.save_profile(owner, current_password="initial password", new_password="first private")
        updated = self.original.save_profile(self.owner, current_password="initial password",
                                             new_password="home private")
        self.denied(self.original.resolve, changed)
        self.denied(store.resolve, updated)
        self.assertEqual(store.identity(changed, self.library.identifier(first)), self.identity)
        self.assertEqual(store.authenticate("founder", "first private").role, "admin")
        self.denied(store.authenticate, "founder", "home private")
        self.denied(store.authenticate, "founder", "initial password")
        unchanged = self.library.accounts(second)
        self.assertEqual(unchanged.resolve(sibling).role, "admin")
        self.assertEqual(unchanged.authenticate("founder", "initial password").role, "admin")
        self.denied(unchanged.authenticate, "founder", "first private")
        self.denied(unchanged.authenticate, "founder", "home private")

    def group_workspace(self):
        """! Assign a group-only login whose name collides with the local workspace owner."""
        self.original.save_account(self.owner, "sam", "viewer", "member password")
        member = self.original.authenticate("sam", "member password")
        key = self.original.identity(member, "")
        target, local_owner = self.library.create("Design", "sam", "design password")
        admin = SuperuserService(self.library, self.home, self.owner, "initial password")
        group = admin.save_group(None, "Designers", {key})
        workspace = next(row for row in admin.directory().workspaces if row.key == self.library.identifier(target))
        admin.set_group_policy(workspace, admin.group_policy(workspace), {group.id: "write"})
        self.assertEqual(self.library.login_for(self.home, member, target), "sam.2")
        return target, local_owner, admin, group, member, key

    def test_lan_group_change_only_expires_other_sessions_in_the_selected_workspace(self):
        path, owner, admin, group, member, key = self.group_workspace()
        store = self.library.accounts(path)
        home_host, host = self.host(self.home), self.host(path)
        home = self.connect(home_host, "sam", "member password")
        local = self.local(path, store.authenticate("sam.2", "member password"))
        peer = self.connect(host, "sam.2", "member password")
        session = self.connect(host, "SAM.2", "member password")
        updated = session.save_profile(current_password="member password", new_password="design member")
        self.assertTrue(updated.is_group_alias)
        self.assertEqual((updated.username, updated.role), ("sam.2", "editor"))
        self.assertEqual(session.read()["revision"], 0)
        self.denied(local.read)
        self.denied(peer.read)
        self.denied(self.connect, host, "sam.2", "member password")
        self.denied(self.connect, home_host, "sam", "design member")
        self.assertEqual(home.read()["revision"], 0)
        self.assertEqual(self.original.resolve(member).role, "viewer")
        self.assertEqual(store.resolve(owner).role, "admin")
        self.assertEqual(store.authenticate("sam", "design password").role, "admin")
        self.denied(store.authenticate, "sam", "design member")

        fresh = store.authenticate("sam.2", "design member")
        self.assertEqual(store.identity(fresh, self.library.identifier(path)), key)
        self.assertTrue(fresh.separate_login)
        self.denied(store.resolve, replace(member, username="sam.2"))
        self.denied(self.original.resolve, replace(fresh, username="sam"))
        reconnected = self.connect(host, "sam.2", "design member")
        self.assertEqual(reconnected.account.role, "editor")
        admin.save_group(group, group.name, set())
        self.denied(store.resolve, fresh)
        self.denied(session.read)
        self.denied(reconnected.read)
        self.denied(self.connect, host, "sam.2", "design member")
        self.assertEqual(home.read()["revision"], 0)

    def test_reassigned_group_alias_does_not_inherit_another_members_password(self):
        path, _, admin, group, _, _ = self.group_workspace()
        store = self.library.accounts(path)
        first = store.authenticate("sam.2", "member password")
        changed = store.save_profile(first, current_password="member password", new_password="first private")
        other, other_owner = self.library.create("Other", "sam", "other password")
        replacement = self.library.accounts(other).identity(other_owner, self.library.identifier(other))
        admin.save_group(group, group.name, {replacement})
        self.denied(store.resolve, changed)
        self.denied(store.authenticate, "sam.2", "first private")
        current = store.authenticate("sam.2", "other password")
        self.assertEqual(store.identity(current, self.library.identifier(path)), replacement)
        self.assertEqual(self.original.authenticate("sam", "member password").role, "viewer")

    def test_original_member_change_preserves_existing_group_only_sign_in(self):
        path, _, _, _, member, key = self.group_workspace()
        store = self.library.accounts(path)
        existing = store.authenticate("sam.2", "member password")
        updated = self.original.save_profile(member, current_password="member password",
                                             new_password="private original")
        self.denied(store.authenticate, "sam.2", "private original")
        self.assertEqual(store.authenticate("sam.2", "member password").role, "editor")
        self.assertEqual(store.identity(existing, self.library.identifier(path)), key)
        self.denied(store.resolve, replace(member, username="sam.2"))
        self.denied(self.original.resolve, replace(existing, username="sam"))
        self.assertEqual(self.original.identity(updated, ""), key)

    def test_child_member_with_group_access_to_home_has_an_independent_home_alias(self):
        # The library home has an empty identifier, which must still select its own credential.
        path, member = self.library.create("Studio", "founder", "studio password")
        source = self.library.accounts(path)
        key = source.identity(member, self.library.identifier(path))
        admin = SuperuserService(self.library, self.home, self.owner, "initial password")
        group = admin.save_group(None, "Reviewers", {key})
        home = next(row for row in admin.directory().workspaces if not row.key)
        admin.set_group_policy(home, admin.group_policy(home), {group.id: "read"})
        alias = self.original.authenticate("founder.2", "studio password")
        updated = self.original.save_profile(alias, current_password="studio password", new_password="review password")
        self.denied(source.authenticate, "founder", "review password")
        self.assertEqual(source.resolve(member).role, "admin")
        self.assertEqual(self.original.identity(updated, ""), key)
        self.assertEqual(self.original.authenticate("founder.2", "review password").role, "viewer")
        self.denied(self.original.authenticate, "founder.2", "studio password")
        self.denied(source.resolve, replace(updated, username="founder"))
        self.assertEqual(self.original.authenticate("founder", "initial password").role, "admin")
