"""End-to-end checks for named users and a disposable LAN workspace."""

import tempfile
import unittest
from pathlib import Path

from flowpilot_desktop.attachments.store import AttachmentStore
from flowpilot_desktop.collaboration import AccountStore, LanWorkspaceHost, LocalWorkspace, RemoteWorkspace, discover_hosts
from flowpilot_desktop.core.errors import RevisionConflict, WorkspaceError
from flowpilot_desktop.core.repository import JsonWorkspaceRepository


_SEED = Path(__file__).resolve().parents[2] / "data" / "seed.json"
_PASSWORD = "disposable-test-password"


class CollaborationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.repository = JsonWorkspaceRepository(self.root / "workspace.json", _SEED)
        self.accounts = AccountStore(self.root / "accounts.json")
        self.owner = self.accounts.bootstrap("owner", _PASSWORD)
        self.accounts.save_account(self.owner, "editor", "editor", _PASSWORD)
        self.accounts.save_account(self.owner, "viewer", "viewer", _PASSWORD)

    def _start(self):
        service = LanWorkspaceHost(self.repository, self.accounts, self.root / "identity")
        service.start(port=0, discovery_port=None)
        self.addCleanup(service.stop)
        return service

    def _connect(self, service, username):
        return RemoteWorkspace.connect("127.0.0.1", service.port, service.fingerprint, username, _PASSWORD)

    def test_local_session_enforces_viewer_permissions_and_protects_admin(self):
        user = self.accounts.authenticate("VIEWER", _PASSWORD)
        viewer = LocalWorkspace(self.repository, self.accounts, user)
        self.assertEqual(viewer.read()["revision"], 0)
        with self.assertRaisesRegex(WorkspaceError, "permission"):
            viewer.apply_action({"type": "createItem", "item": {"title": "Forbidden", "kind": "project"}}, 0)
        with self.assertRaisesRegex(WorkspaceError, "administrator"):
            self.accounts.remove_account(self.owner, "owner")
        with self.assertRaisesRegex(WorkspaceError, "Sign in"):
            LocalWorkspace(self.repository, self.accounts).read()
        self.assertNotIn(_PASSWORD, (self.root / "accounts.json").read_text(encoding="utf-8"))

    def test_clients_share_revisions_and_host_enforces_roles_and_delete_confirmation(self):
        service = self._start()
        editor, viewer = [self._connect(service, user) for user in ("editor", "viewer")]
        revision = viewer.read()["revision"]
        current = editor.apply_action({"type": "createItem", "item": {"title": "Shared", "kind": "project"}}, revision)
        item = current["items"][0]
        self.assertEqual(viewer.read(), current)
        self.assertEqual(current["activity"][0]["actor"], "editor")
        with self.assertRaises(RevisionConflict):
            editor.apply_action({"type": "updateItem", "id": item["id"], "patch": {"title": "Stale"}}, revision)
        with self.assertRaisesRegex(WorkspaceError, "permission"):
            viewer.apply_action({"type": "updateItem", "id": item["id"], "patch": {"title": "Denied"}}, current["revision"])
        with self.assertRaisesRegex(WorkspaceError, "permission"):
            editor.apply_action({"type": "updateWorkspace", "name": "Denied"}, current["revision"])
        with self.assertRaisesRegex(WorkspaceError, "Type"):
            editor.apply_action({"type": "deleteItem", "id": item["id"]}, current["revision"])
        deleted = editor.apply_action({"type": "deleteItem", "id": item["id"], "confirmation": item["key"]}, current["revision"])
        self.assertEqual(deleted["items"], [])

    def test_local_attachment_rename_checks_current_role(self):
        store = AttachmentStore(self.root / "files", self.repository.read)
        owner = LocalWorkspace(self.repository, self.accounts, self.owner, store)
        viewer = LocalWorkspace(self.repository, self.accounts, self.accounts.authenticate("viewer", _PASSWORD), store)
        action = {"type": "createItem", "item": {"title": "Design", "kind": "project"}}
        item_id = owner.apply_action(action, 0)["items"][0]["id"]
        file_id = owner.attachments.add(item_id, "first.txt", b"content")["id"]
        renamed = owner.attachments.rename(item_id, file_id, "second.txt")
        with self.assertRaisesRegex(WorkspaceError, "permission"):
            viewer.attachments.rename(item_id, file_id, "denied.txt")
        self.assertEqual(viewer.attachments.list(item_id), [renamed])

    def test_editor_can_tick_a_saved_checklist_over_lan_and_viewer_cannot(self):
        service = self._start()
        editor, viewer = [self._connect(service, user) for user in ("editor", "viewer")]
        item = editor.apply_action({"type": "createItem", "item": {"title": "Test", "kind": "task"}}, 0)["items"][0]
        posted = editor.apply_action({"type": "addComment", "id": item["id"], "body": "- [ ] Review"}, 1)
        action = {"type": "setCommentCheck", "id": item["id"], "line": 0, "checked": True,
                  "commentId": posted["items"][0]["comments"][0]["id"]}
        with self.assertRaisesRegex(WorkspaceError, "permission"):
            viewer.apply_action(action, 2)
        with self.assertRaises(RevisionConflict):
            editor.apply_action(action, 1)
        saved = editor.apply_action(action, 2)
        self.assertEqual(saved["activity"][0]["actor"], "editor")
        self.assertEqual(viewer.read()["items"][0]["comments"][0]["body"], "- [x] Review")

    def test_pin_mismatch_is_rejected_and_account_change_revokes_old_session(self):
        service = self._start()
        with self.assertRaisesRegex(WorkspaceError, "fingerprint"):
            RemoteWorkspace.connect("127.0.0.1", service.port, "00" * 32, "owner", _PASSWORD)
        admin, editor = [self._connect(service, user) for user in ("owner", "editor")]
        self.assertEqual({account.username for account in admin.list_accounts()}, {"owner", "editor", "viewer"})
        with self.assertRaisesRegex(WorkspaceError, "permission"):
            editor.list_accounts()
        admin.save_account("editor", "viewer")
        with self.assertRaisesRegex(WorkspaceError, "Sign in"):
            editor.read()
        self.assertEqual(self._connect(service, "editor").account.role, "viewer")

    def test_discovery_advertises_persistent_identity_and_attachments_are_shared(self):
        service = LanWorkspaceHost(self.repository, self.accounts, self.root / "identity",
                                   AttachmentStore(self.root / "files", self.repository.read))
        service.start(port=0, discovery_port=0)
        self.addCleanup(service.stop)
        self.assertIsNotNone(service.discovery_port, service.discovery_warning)
        hosts = discover_hosts(service.discovery_port, timeout=0.25, targets=("127.0.0.1",))
        self.assertEqual([(host.host, host.port, host.fingerprint) for host in hosts],
                         [("127.0.0.1", service.port, service.fingerprint)])
        editor, viewer = [self._connect(service, username) for username in ("editor", "viewer")]
        snapshot = editor.apply_action({"type": "createItem", "item": {"title": "Assembly", "kind": "project"}}, 0)
        self.assertIsNone(viewer.read_if_changed(snapshot["revision"]))
        item_id = snapshot["items"][0]["id"]
        contents = b"%PDF-1.7\0assembly design"
        metadata = editor.attachments.add(item_id, "drawing.pdf", contents)
        self.assertEqual(viewer.attachments.list(item_id), [metadata])
        self.assertEqual(viewer.attachments.download(item_id, metadata["id"]), (metadata, contents))
        renamed = editor.attachments.rename(item_id, metadata["id"], "revised plan.pdf")
        self.assertEqual(renamed, {**metadata, "name": "revised plan.pdf"})
        with self.assertRaisesRegex(WorkspaceError, "permission"):
            viewer.attachments.rename(item_id, metadata["id"], "denied.pdf")
        with self.assertRaisesRegex(WorkspaceError, "valid filename"):
            editor.attachments.rename(item_id, metadata["id"], "../denied.pdf")
        self.assertEqual(viewer.attachments.list(item_id), [renamed])
        self.assertEqual(viewer.attachments.download(item_id, metadata["id"]), (renamed, contents))
        with self.assertRaisesRegex(WorkspaceError, "permission"):
            viewer.attachments.add(item_id, "denied.pdf", contents)
        with self.assertRaisesRegex(WorkspaceError, "permission"):
            viewer.attachments.remove(item_id, metadata["id"])
        editor.attachments.remove(item_id, metadata["id"])
        self.assertEqual(viewer.attachments.list(item_id), [])
        self.assertEqual(viewer.read_if_changed(0), snapshot)
        fingerprint = service.fingerprint
        service.stop()
        service.start(port=0, discovery_port=None)
        self.assertEqual(service.fingerprint, fingerprint)
        self.assertEqual(self._connect(service, "viewer").read(), snapshot)

    def test_a_second_host_cannot_share_the_same_listener(self):
        service = self._start()
        contender = LanWorkspaceHost(self.repository, self.accounts, self.root / "other-identity")
        self.addCleanup(contender.stop)
        with self.assertRaisesRegex(WorkspaceError, "Could not start"):
            contender.start(port=service.port, discovery_port=None)
        self.assertEqual(self._connect(service, "owner").read()["revision"], 0)
