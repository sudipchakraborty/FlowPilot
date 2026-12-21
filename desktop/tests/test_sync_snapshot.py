"""Portable project sync snapshots using disposable repositories and attachment files."""

import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch
from zipfile import ZipFile

from flowpilot_desktop.attachments.store import AttachmentStore, attachment_root
from flowpilot_desktop.core import JsonWorkspaceRepository, WorkspaceError
from flowpilot_desktop.core.transfer import export_workspace
from flowpilot_desktop.git_sync.snapshot import LocalAttachments, WorkspaceSnapshot, digest_package
from flowpilot_desktop.workspace_library import account_file
from flowpilot_desktop.workspace_package import export_package, open_workspace_package
from tests.test_core import seed_data


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.local = self.root / "mine.json"
        self.remote = self.root / "other.json"
        self.package = self.root / "incoming.flowpilot"
        self.copy = self.root / "outgoing.flowpilot"
        self.local.write_text(json.dumps(seed_data()), encoding="utf8")
        self.remote.write_text(json.dumps({**seed_data(), "revision": 512}), encoding="utf8")
        self.source = WorkspaceSnapshot(self.local)
        self.peer = WorkspaceSnapshot(self.remote)
        self.repository = JsonWorkspaceRepository(self.local, None)
        self.files = LocalAttachments(self.repository)
        self.incoming = LocalAttachments(JsonWorkspaceRepository(self.remote, None))

    def test_portable_digest_includes_all_project_data_but_ignores_local_only_state(self):
        account_file(self.local).parent.mkdir()
        account_file(self.local).write_bytes(b"sensitive host credentials")
        first = self.source.capture(self.copy)
        self.assertEqual(first, self.peer.capture(self.package))
        self.assertEqual(first, digest_package(self.copy))
        self.assertNotIn(b"sensitive host credentials", self.copy.read_bytes())
        with open_workspace_package(self.copy) as data:
            self.assertEqual(data.snapshot, seed_data())
            self.assertFalse(data.preferences)
        export_package(self.copy, self.repository, {"theme": "dark"})
        self.assertEqual(digest_package(self.copy), first)
        self.repository.transact(0, lambda old: {**old, "workspace": {"name": "New name"}})
        self.assertNotEqual(first, self.source.capture(self.copy))

    def test_attachment_only_changes_affect_both_signature_and_digest(self):
        previous, initial = self.source.signature(), self.source.capture(self.copy)
        file = self.files.add("first", "a.txt", b"content")
        added, digest = self.source.signature(), self.source.capture(self.copy)
        self.assertNotEqual(previous, added)
        self.assertNotEqual(initial, digest)
        self.assertEqual(digest, digest_package(self.copy))
        folder = self.files._record_directory("first", file["id"])
        (folder / "content").write_bytes(b"changed")
        self.assertNotEqual(added, self.source.signature())
        before_rename, previous_digest = self.source.signature(), self.source.capture(self.copy)
        self.assertNotEqual(digest, previous_digest)
        renamed = self.files.rename("first", file["id"], "b.txt")
        self.assertNotEqual(before_rename, self.source.signature())
        new_digest = self.source.capture(self.copy)
        self.assertNotEqual(previous_digest, new_digest)
        self.assertEqual(digest_package(self.copy), new_digest)
        self.peer.apply(self.copy, expected_digest=self.peer.capture(self.package))
        self.assertEqual(self.incoming.download("first", file["id"]), (renamed, b"changed"))
        self.files.remove("first", file["id"])
        self.assertEqual(initial, self.source.capture(self.copy))

    def test_remote_apply_preserves_local_credentials_revision_and_raw_recovery_data(self):
        account_file(self.local).parent.mkdir()
        account_file(self.local).write_bytes(b"my accounts")
        old = self.files.add("first", "private.txt", b"previous content")
        self.files.add("peer", "retired.txt", b"retired file")
        self.repository.transact(0, lambda doc: {**doc, "items": doc["items"][:-1]})
        previous = self.local.read_bytes()
        expected = self.source.capture(self.copy)
        self.assertNotIn(b"retired file", self.copy.read_bytes())
        new = self.incoming.add("first", "notes.txt", b"incoming")
        incoming = self.peer.capture(self.package)
        self.source.apply(self.package, expected_digest=expected)
        self.assertEqual(self.repository.read()["revision"], 2)
        self.assertEqual(self.files.list("first"), [new])
        self.assertEqual(self.files.list("peer"), [])
        self.assertEqual(self.files.download("first", new["id"]), (new, b"incoming"))
        self.assertEqual(account_file(self.local).read_bytes(), b"my accounts")
        self.assertEqual(incoming, self.source.capture(self.copy))
        backup, = (self.root / "mine.json.sync-backups").glob("*/workspace.json")
        self.assertEqual(backup.read_bytes(), previous)
        files = AttachmentStore(attachment_root(backup), seed_data)
        self.assertEqual(files.download("first", old["id"]), (old, b"previous content"))
        self.assertEqual(files.list("peer")[0]["name"], "retired.txt")
        self.incoming.remove("first", new["id"])
        self.peer.capture(self.package)
        self.source.apply(self.package, expected_digest=incoming)
        self.assertEqual(self.files.list("first"), [])

    def test_stale_local_attachment_or_project_cancels_apply(self):
        self.incoming.add("first", "notes.txt", b"incoming")
        self.peer.capture(self.package)
        expected = self.source.capture(self.copy)
        local_file = self.files.add("first", "local.txt", b"local")
        with self.assertRaises(WorkspaceError) as error:
            self.source.apply(self.package, expected_digest=expected)
        self.assertEqual(error.exception.code, "sync_local_changed")
        self.assertEqual(self.files.list("first"), [local_file])
        current = self.source.capture(self.copy)
        self.repository.transact(0, lambda doc: {**doc, "workspace": {"name": "Later"}})
        with self.assertRaises(WorkspaceError):
            self.source.apply(self.package, expected_digest=current)
        self.assertEqual(self.repository.read()["workspace"]["name"], "Later")

    def test_external_writer_during_capture_keeps_previous_output(self):
        expected = self.source.capture(self.copy)
        original = self.copy.read_bytes()

        def external_edit(*args):
            export_package(*args)
            self.local.write_text(json.dumps({**seed_data(), "workspace": {"name": "Changed"}}), encoding="utf8")

        with patch("flowpilot_desktop.git_sync.snapshot.export_package", side_effect=external_edit):
            with self.assertRaises(WorkspaceError) as error:
                self.source.capture(self.copy)
        self.assertEqual(error.exception.code, "sync_local_changed")
        self.assertEqual(self.copy.read_bytes(), original)
        self.assertEqual(digest_package(self.copy), expected)
        self.assertEqual(self.repository.read()["workspace"]["name"], "Changed")

    def test_partial_json_export_cannot_replace_project_or_clear_attachments(self):
        self.files.add("first", "notes.txt", b"local")
        expected = self.source.capture(self.copy)
        partial = self.root / "legacy.json"
        export_workspace(partial, seed_data(), {})
        with self.assertRaises(WorkspaceError):
            digest_package(partial)
        with self.assertRaises(WorkspaceError):
            self.source.apply(partial, expected_digest=expected)
        self.assertEqual(self.source.capture(self.copy), expected)
        self.assertFalse(self.source.backups.exists())

    def test_failure_after_attachment_swap_restores_local_files(self):
        self.files.add("first", "local.txt", b"local")
        self.incoming.add("first", "received.txt", b"remote")
        expected = self.source.capture(self.copy)
        self.peer.capture(self.package)
        initial = self.local.read_bytes()
        with patch("flowpilot_desktop.git_sync.snapshot.write_json_atomically", side_effect=OSError("full disk")):
            with self.assertRaises(WorkspaceError):
                self.source.apply(self.package, expected_digest=expected)
        self.assertEqual(self.local.read_bytes(), initial)
        self.assertEqual(self.source.capture(self.copy), expected)

    def test_damaged_content_and_traversal_are_rejected_before_apply(self):
        self.incoming.add("first", "file.txt", b"original payload")
        self.peer.capture(self.package)
        expected = self.source.capture(self.copy)
        with ZipFile(self.package) as archive:
            manifest = json.loads(archive.read("workspace.json"))
        self.package.write_bytes(self.package.read_bytes().replace(b"original payload", b"modified payload"))

        def rejected():
            with self.assertRaises(WorkspaceError):
                digest_package(self.package)
            with self.assertRaises(WorkspaceError):
                self.source.apply(self.package, expected_digest=expected)
            self.assertEqual(self.source.capture(self.copy), expected)

        rejected()
        with ZipFile(self.package, "w") as archive:
            archive.writestr("../escaped", b"original payload")
            archive.writestr("workspace.json", json.dumps(manifest))
        rejected()
        self.assertFalse((self.root / "escaped").exists())
        manifest["snapshot"]["items"][0]["parentId"] = "nonexistent"
        with ZipFile(self.package, "w") as archive:
            archive.writestr("files/0", b"original payload")
            archive.writestr("workspace.json", json.dumps(manifest))
        rejected()

    def test_attachment_add_waits_for_workspace_lock_and_checks_new_membership(self):
        ready = Event()

        def upload():
            ready.set()
            return self.files.add("peer", "late.txt", b"late")

        with ThreadPoolExecutor() as executor:
            with self.repository._locked():
                future = executor.submit(upload)
                self.assertTrue(ready.wait(2))
                self.assertFalse(future.done())
                self.local.write_text(json.dumps({**seed_data(), "items": seed_data()["items"][:-1]}), encoding="utf8")
            with self.assertRaises(WorkspaceError):
                future.result()
        self.assertFalse(attachment_root(self.local).exists())
