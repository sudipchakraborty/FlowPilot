"""Group grants exercised through real account stores, local sessions and loopback TLS."""

import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flowpilot_desktop.administration.service import SuperuserService
from flowpilot_desktop.attachments.store import AttachmentStore
from flowpilot_desktop.collaboration import AccountStore, LanWorkspaceHost, LocalWorkspace, RemoteWorkspace, service
from flowpilot_desktop.core import JsonWorkspaceRepository, WorkspaceError
from flowpilot_desktop.workspace_library import WorkspaceLibrary, account_file
from tests.test_core import seed_data


class _LoopbackServer(service._WorkspaceHTTPServer):
    """Keep the disposable TLS listener off all external interfaces."""

    def server_bind(self):
        self.server_address = ("127.0.0.1", self.server_address[1])
        super().server_bind()


class GroupAuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.home = self.root / "home.json"
        self.home.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.library = WorkspaceLibrary(self.home, self.home)
        self.accounts = self.library.accounts(self.home)
        self.admin = self.accounts.bootstrap("founder", "founder password")
        self.accounts.save_account(self.admin, "sam", "viewer", "member password")
        self.sam = self.accounts.authenticate("sam", "member password")
        self.service = SuperuserService(self.library, self.home, self.admin, "founder password")
        self.member = self.accounts.identity(self.sam, "")

    def policy(self, path, grants):
        key = self.library.identifier(path)
        workspace = next(row for row in self.service.directory().workspaces if row.key == key)
        original = self.service.group_policy(workspace)
        self.service.set_group_policy(workspace, original, grants)

    def host(self, path):
        repository = JsonWorkspaceRepository(path, None)
        files = AttachmentStore(self.root / "files", repository.read)
        host = LanWorkspaceHost(repository, self.library.accounts(path), self.root / "tls", files)
        with patch.object(service, "_WorkspaceHTTPServer", _LoopbackServer):
            host.start(port=0, discovery_port=None)
        self.addCleanup(host.stop)
        return repository, files, host

    def connect(self, host):
        remote = RemoteWorkspace.connect("127.0.0.1", host.port, host.fingerprint, "sam", "member password")
        self.addCleanup(remote.close)
        return remote

    def denied(self, status, operation, *args):
        with self.assertRaises(WorkspaceError) as caught:
            operation(*args)
        self.assertEqual(caught.exception.status, status)

    def test_only_members_can_open_another_workspace_and_its_owner_remains_admin(self):
        path, owner = self.library.create("Design", "lead", "design password")
        store = self.library.accounts(path)
        store.save_account(owner, "guest", "admin", "guest password")
        guest = store.authenticate("guest", "guest password")
        self.assertFalse(self.library.can_switch(self.home, self.sam, path))
        group = self.service.save_group(None, "Delivery", {self.member})
        self.policy(path, {group.id: "write"})
        login = self.library.login_for(self.home, self.sam, path)
        self.assertIsNotNone(login)
        switched = store.resolve(replace(self.sam, username=login))
        self.assertEqual(switched.role, "editor")
        self.assertEqual(store.identity(switched, self.library.identifier(path)), self.member)
        self.assertTrue(self.library.can_switch(path, switched, self.home))
        self.assertIn((path, "Design", False), self.library.personal_choices(self.home, self.sam))
        self.assertEqual(store.authenticate("sam", "member password").role, "editor")
        self.assertEqual(store.authenticate("lead", "design password").role, "admin")
        self.denied(401, store.resolve, guest)
        self.denied(401, store.authenticate, "guest", "guest password")
        self.assertEqual(self.accounts.resolve(self.sam).role, "viewer")
        other, twin = self.library.create("Independent", "sam", "member password")
        self.assertFalse(self.library.can_switch(other, twin, path))
        self.assertNotIn(path, [p for p, *_ in self.library.personal_choices(other, twin)])
        self.policy(path, {})
        self.assertEqual(store.authenticate("guest", "guest password").role, "admin")
        self.denied(401, store.authenticate, "sam", "member password")

    def test_group_levels_enforce_download_and_write_permissions_locally_and_over_lan(self):
        # The login's direct admin role must not leak through any grant.
        self.accounts.save_account(self.admin, "sam", "admin")
        group = self.service.save_group(None, "Team", {self.member})
        repository, files, host = self.host(self.home)
        document = files.add("first", "plan.txt", b"Plan")
        link = {"name": "Plan", "path": str(self.root / "private-folder" / "plan.txt")}
        owner = LocalWorkspace(repository, self.accounts, self.admin)
        owner.apply_action({"type": "addDocumentLinks", "id": "first", "links": [link]}, 0)
        create = {"type": "createItem", "item": {"kind": "project", "title": "New project"}}
        for level, expected in (("view", "view"), ("read", "viewer"), ("write", "editor")):
            with self.subTest(level=level):
                self.policy(self.home, {group.id: level})
                actor = self.accounts.authenticate("sam", "member password")
                local = LocalWorkspace(repository, self.accounts, actor, files)
                remote = self.connect(host)
                for session in (local, remote):
                    self.assertEqual(session.account.role, expected)
                    snapshot = session.read()
                    revision = snapshot["revision"]
                    project = next(item for item in snapshot["items"] if item["id"] == "first")
                    self.denied(403, session.list_accounts)
                    self.denied(403, session.save_account, "outsider", "admin", "guest password")
                    download = session.attachments.download
                    if level == "view":
                        self.assertNotIn("documentLinks", project)
                        self.assertNotIn("private-folder", json.dumps(snapshot))
                        self.denied(403, session.attachments.list, "first")
                        self.denied(403, download, "first", document["id"])
                    else:
                        self.assertEqual(project["documentLinks"], [link])
                        self.assertEqual(session.attachments.list("first"), [document])
                        self.assertEqual(download("first", document["id"]), (document, b"Plan"))
                    if level == "write":
                        result = session.apply_action(create, revision)
                        self.assertEqual(result["revision"], revision + 1)
                    else:
                        self.denied(403, session.apply_action, create, revision)
                        self.denied(403, session.attachments.remove, "first", document["id"])
        self.assertEqual(repository.read()["revision"], 3)

    def test_direct_open_without_parent_library_cannot_restore_unrelated_admin_access(self):
        # A linked owner has no local password. Even the first local admin cannot
        # become the founder by opening the workspace as a new library root.
        path, owner = self.library.create_for("Restricted", self.home, self.admin)
        store = self.library.accounts(path)
        store.save_account(owner, "guest", "admin", "guest password")
        self.assertEqual(store.authenticate("guest", "guest password").role, "admin")
        group = self.service.save_group(None, "Project staff", {self.member})
        self.policy(path, {group.id: "write"})
        self.denied(401, store.authenticate, "guest", "guest password")
        with self.assertRaises(WorkspaceError):
            WorkspaceLibrary(path, path).accounts(path).authenticate("guest", "guest password")
        with self.assertRaises(WorkspaceError):
            AccountStore(account_file(path)).authenticate("guest", "guest password")

    def test_downgrade_and_restore_do_not_resurrect_old_write_sessions(self):
        writers = self.service.save_group(None, "Contributors", {self.member})
        readers = self.service.save_group(None, "Observers", {self.member})
        both = {writers.id: "write", readers.id: "view"}
        self.policy(self.home, both)
        repository, files, host = self.host(self.home)
        actor = self.accounts.authenticate("sam", "member password")
        local = LocalWorkspace(repository, self.accounts, actor, files)
        remote = self.connect(host)
        self.assertEqual(remote.account.role, "editor")
        self.assertEqual(local.account.role, "editor")
        self.policy(self.home, {readers.id: "view"})
        self.assertEqual(self.connect(host).account.role, "view")
        create = {"type": "createItem", "item": {"kind": "project", "title": "Denied"}}
        for session in (local, remote):
            self.denied(401, session.apply_action, create, 0)
        self.policy(self.home, both)
        self.denied(401, local.read)
        self.denied(401, remote.read_if_changed, 0)
        self.assertEqual(self.connect(host).read()["revision"], 0)

    def test_cross_workspace_membership_revocation_ends_old_local_and_lan_sessions(self):
        path, _ = self.library.create_for("Private", self.home, self.admin)
        group = self.service.save_group(None, "Project team", {self.member})
        self.policy(path, {group.id: "read"})
        repository, files, host = self.host(path)
        store = self.library.accounts(path)
        local = LocalWorkspace(repository, store, store.authenticate("sam", "member password"), files)
        remote = self.connect(host)
        self.assertTrue(local.account.is_group_alias)
        self.assertTrue(remote.account.is_group_alias)
        self.assertTrue(remote.read_profile().is_group_alias)
        self.assertEqual(remote.read(), local.read())
        founder = self.accounts.identity(self.admin, "")
        changed = self.service.save_group(group, group.name, {founder})
        self.assertFalse(self.library.can_switch(self.home, self.sam, path))
        self.denied(401, store.authenticate, "sam", "member password")
        self.denied(401, self.connect, host)
        self.denied(401, local.read)
        self.denied(401, remote.read)
        self.service.save_group(changed, group.name, {self.member})
        self.denied(401, local.read)
        self.denied(401, remote.read)
        self.assertEqual(self.connect(host).read(), repository.read())
        self.assertEqual(store.authenticate("founder", "founder password").role, "admin")

    def test_explicit_block_overrides_group_grant_and_founder_keeps_administration(self):
        home = self.service.directory().workspaces[0]
        founder = self.accounts.identity(self.admin, "")
        group = self.service.save_group(None, "All staff", {self.member, founder})
        self.service.set_permissions(home, self.service.permissions(home), {"founder"})
        self.policy(self.home, {group.id: "write"})
        self.denied(401, self.accounts.authenticate, "sam", "member password")
        self.assertEqual(self.accounts.authenticate("founder", "founder password").role, "admin")

    def test_remote_password_change_cannot_make_a_temporary_grant_permanent(self):
        group = self.service.save_group(None, "Contributors", {self.member})
        self.policy(self.home, {group.id: "write"})
        _, _, host = self.host(self.home)
        member = self.connect(host)
        updated = member.save_profile(current_password="member password", new_password="new password")
        self.assertEqual(updated.role, "editor")
        self.assertEqual(member.read()["revision"], 0)
        self.policy(self.home, {})
        self.denied(401, member.read)
        self.assertEqual(self.accounts.authenticate("sam", "new password").role, "viewer")
