"""Exercise local grants, transferred ownership and LAN revocation in a temporary library."""

import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from flowpilot_desktop.administration.service import SuperuserService
from flowpilot_desktop.collaboration import LanWorkspaceHost, LocalWorkspace, RemoteWorkspace
from flowpilot_desktop.core import JsonWorkspaceRepository, WorkspaceError
from flowpilot_desktop.workspace_library import WorkspaceLibrary, account_file
from tests.test_core import seed_data


class WorkspacePermissionTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve() / "home.json"
        self.home.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.library = WorkspaceLibrary(self.home, self.home)
        self.accounts = self.library.accounts(self.home)
        self.admin = self.accounts.bootstrap("founder", "founder password")
        self.accounts.save_account(self.admin, "sam", "viewer", "member password")
        self.member = self.accounts.authenticate("sam", "member password")
        self.forgotten = []
        self.service = SuperuserService(self.library, self.home, self.admin, "founder password",
                                        forget=lambda path, login: self.forgotten.append((path, login)))

    def workspace(self, path):
        key = self.library.identifier(path)
        return next(row for row in self.service.directory().workspaces if row.key == key)

    def user(self, name, path=None):
        key = self.library.identifier(path or self.home)
        return next(row for row in self.service.directory().users
                    if row.key.workspace == key and row.key.username == name)

    def set_access(self, path, *allowed):
        row = self.workspace(path)
        self.service.set_permissions(row, self.service.permissions(row), set(allowed))

    def denied(self, action, *args):
        with self.assertRaises(WorkspaceError) as result:
            action(*args)
        self.assertEqual(result.exception.status, 401)

    def test_denied_local_and_lan_sessions_do_not_revive_when_access_is_restored(self):
        repository = JsonWorkspaceRepository(self.home, None)
        local = LocalWorkspace(repository, self.accounts, self.member)
        host = LanWorkspaceHost(repository, self.accounts, self.home.parent / "lan")
        host.start(port=0, discovery_port=None)
        self.addCleanup(host.stop)

        def connect():
            return RemoteWorkspace.connect("127.0.0.1", host.port, host.fingerprint, "sam", "member password")

        remote = connect()
        self.addCleanup(remote.close)
        self.assertEqual(remote.read(), local.read())
        self.set_access(self.home, "founder")
        self.assertEqual(self.forgotten, [(self.home, "sam")])
        self.denied(connect)
        self.denied(local.read)
        self.denied(remote.read)
        self.denied(self.accounts.authenticate, "sam", "member password")
        self.set_access(self.home, "founder", "sam")
        self.denied(local.read)
        self.denied(remote.read)
        fresh = connect()
        self.addCleanup(fresh.close)
        self.assertEqual(fresh.read(), seed_data())
        self.assertEqual(self.accounts.authenticate("sam", "member password").role, "viewer")
        self.assertRegex(fresh.document_scope, r"^[0-9a-f]{64}$")
        self.assertEqual(fresh.document_scope, remote.document_scope)
        # An account recreated under the same login must choose its own document folder.
        self.accounts.remove_account(self.admin, "sam")
        self.accounts.save_account(self.admin, "sam", "viewer", "member password")
        replacement = connect()
        self.addCleanup(replacement.close)
        self.assertNotEqual(replacement.document_scope, fresh.document_scope)
        self.denied(fresh.read)

    def test_local_revocation_keeps_other_owned_workspaces_and_same_named_accounts_independent(self):
        project, actor = self.library.create_for("My work", self.home, self.member)
        local = self.library.accounts(project)
        independent, twin = self.library.create("Other", "sam", "member password")
        original = self.user("sam").key
        self.assertTrue(self.accounts.local_access(original))
        self.assertFalse(self.accounts.local_access(replace(original, workspace=self.library.identifier(project))))
        self.assertFalse(self.accounts.local_access(self.user("sam", independent).key))
        self.set_access(self.home, "founder")
        self.assertEqual([u.username for u in self.accounts.list_accounts(self.admin)], ["founder"])
        self.assertFalse(self.accounts.local_access(original))
        self.assertFalse(self.library.can_switch(project, actor, self.home))
        self.assertEqual(self.library.personal_choices(project, actor), [(project, "My work", True)])
        self.assertEqual(local.resolve(actor).role, "admin")
        self.assertEqual(self.library.accounts(independent).resolve(twin).role, "admin")
        self.assertEqual(local.authenticate("sam", "member password").role, "admin")
        child, other = self.library.create_for("Second", project, actor)
        self.assertTrue(self.library.can_switch(child, other, project))
        self.denied(self.accounts.save_profile, self.member)
        refreshed = local.save_profile(actor, display_name="Sam", current_password="member password",
                                       new_password="changed password")
        self.assertEqual(refreshed.display_name, "Sam")
        self.denied(self.accounts.authenticate, "sam", "changed password")
        self.library.accounts(child).authenticate("sam", "member password")
        self.denied(self.library.accounts(child).authenticate, "sam", "changed password")
        self.set_access(self.home, "founder", "sam")
        self.assertFalse(self.library.can_switch(project, refreshed, self.home))
        self.denied(self.accounts.resolve, refreshed)
        self.assertEqual(self.accounts.authenticate("sam", "member password").role, "viewer")

    def test_permissions_reject_missing_protection_unknown_logins_and_stale_or_recycled_identities(self):
        row = self.workspace(self.home)
        original = self.service.permissions(row)
        self.assertEqual([(p.login, p.role, p.enabled, p.protected) for p in original],
                         [("founder", "admin", True, True), ("sam", "viewer", True, False)])
        self.assertNotIn(self.member._stamp, repr(original))
        before = account_file(self.home).read_bytes()
        for allowed in (set(), {"sam"}, {"founder", "outsider"}):
            with self.assertRaises(WorkspaceError):
                self.service.set_permissions(row, original, allowed)
        fake = (replace(original[0], protected=False), original[1])
        with self.assertRaises(WorkspaceError):
            self.service.set_permissions(row, fake, {"sam"})
        self.service.set_permissions(row, original, {"founder", "sam"})
        self.assertEqual(account_file(self.home).read_bytes(), before)
        self.service.set_permissions(row, original, {"founder"})
        self.set_access(self.home, "founder", "sam")
        with self.assertRaises(WorkspaceError):
            self.service.set_permissions(row, original, {"founder"})
        latest = self.service.permissions(row)
        self.accounts.remove_account(self.admin, "sam")
        self.accounts.save_account(self.admin, "sam", "viewer", "member password")
        with self.assertRaises(WorkspaceError):
            self.service.set_permissions(row, latest, {"founder"})
        self.assertEqual(self.accounts.authenticate("sam", "member password").role, "viewer")

    def test_transfer_disables_local_owner_only_and_can_return_ownership_without_restoring_old_session(self):
        path, previous = self.library.create("Design", "sam", "local password")
        store = self.library.accounts(path)
        store.save_account(previous, "team", "editor", "editor password")
        original = self.user("sam", path)
        other, other_login = self.library.create_for("Private", path, previous)
        old = self.workspace(path)
        before = path.read_bytes()
        login = self.service.transfer_workspace(old, self.user("sam"), revoke_previous=True)
        self.assertEqual(login, "sam.2")
        self.assertEqual(self.forgotten, [(path, "sam")])
        self.assertEqual(path.read_bytes(), before)
        self.denied(store.resolve, previous)
        self.denied(store.authenticate, "sam", "local password")
        self.assertEqual(store.authenticate("team", "editor password").role, "editor")
        self.assertEqual(self.library.accounts(other).resolve(other_login).role, "admin")
        linked = store.authenticate(login, "member password")
        with self.assertRaises(WorkspaceError):
            store.save_account(linked, "sam", "admin", "replacement password")
        with self.assertRaises(WorkspaceError):
            self.service.permissions(old)
        with self.assertRaises(WorkspaceError):
            self.set_access(path, "team")
        self.service.transfer_workspace(self.workspace(path), original, revoke_previous=True)
        self.denied(store.resolve, linked)
        self.denied(store.resolve, previous)
        self.assertEqual(store.authenticate("sam", "local password").role, "admin")
        self.assertEqual(self.forgotten, [(path, "sam"), (path, "sam.2")])
        self.service.transfer_workspace(self.workspace(path), self.user("sam"), revoke_previous=True)
        self.denied(store.resolve, linked)

    def test_founder_remains_protected_and_disabled_recipient_gets_local_ownership(self):
        self.set_access(self.home, "founder")
        self.service.transfer_workspace(self.workspace(self.home), self.user("sam"), revoke_previous=True)
        self.assertEqual(self.accounts.resolve(self.admin).role, "admin")
        self.assertEqual(self.accounts.authenticate("sam", "member password").role, "admin")
        self.assertTrue(all(p.protected and p.enabled for p in self.service.permissions(self.workspace(self.home))))
        for allowed in (("sam",), ("founder",)):
            with self.assertRaises(WorkspaceError):
                self.set_access(self.home, *allowed)
        self.service.transfer_workspace(self.workspace(self.home), self.user("founder"), revoke_previous=True)
        self.denied(self.accounts.authenticate, "sam", "member password")

    def test_invalid_access_data_fails_closed(self):
        self.set_access(self.home, "founder")
        path = account_file(self.home)
        raw = path.read_text(encoding="utf-8")
        self.assertEqual(json.loads(raw)["version"], 2)
        for login, invalid in (("sam", {"enabled": 0}), ("sam", {"accessStamp": "invalid"}),
                               ("founder", {"enabled": False, "accessStamp": "0" * 32})):
            data = json.loads(raw)
            data["accounts"][login].update(invalid)
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(WorkspaceError) as error:
                self.accounts.resolve(self.admin)
            self.assertEqual(error.exception.code, "invalid_accounts")
