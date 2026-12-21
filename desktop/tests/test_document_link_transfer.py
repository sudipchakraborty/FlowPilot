"""! Keep project shortcuts independent of file storage across LAN and workspace transfers."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from flowpilot_desktop.administration.project_move import move_project
from flowpilot_desktop.attachments.shortcuts import link_batches, selected_links
from flowpilot_desktop.collaboration import AccountStore, LanWorkspaceHost, RemoteWorkspace
from flowpilot_desktop.core import JsonWorkspaceRepository, RevisionConflict, WorkspaceError
from flowpilot_desktop.core.transfer import export_workspace, read_workspace_export
from flowpilot_desktop.git_sync.snapshot import LocalAttachments, WorkspaceSnapshot, digest_package
from tests.test_core import perform, seed_data


class DocumentLinkTransferTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.video = self.root / "External project" / "Site walk-through.mp4"
        self.video.parent.mkdir()
        self.link = {"name": self.video.name, "path": str(self.video)}
        self.source, self.target = self.root / "source.json", self.root / "target.json"
        for path in (self.source, self.target):
            path.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.repo = JsonWorkspaceRepository(self.source, None)
        self.peer = JsonWorkspaceRepository(self.target, None)

    def _link(self):
        return self.repo.transact(0, lambda current: perform(
            current, "addDocumentLinks", id="first", links=[self.link],
        ))

    def test_package_sync_and_json_keep_paths_but_ignore_external_content_and_availability(self):
        self.video.write_bytes(b"private movie contents")
        source, peer = WorkspaceSnapshot(self.source), WorkspaceSnapshot(self.target)
        package = self.root / "sync.flowpilot"
        stored = LocalAttachments(self.repo).add("first", "existing.txt", b"stored attachment")
        before = source.capture(package)
        snapshot = self._link()
        digest = source.capture(package)
        self.assertNotEqual(digest, before)
        self.assertEqual(digest_package(package), digest)
        with ZipFile(package) as archive:
            self.assertCountEqual(archive.namelist(), ["workspace.json", "files/0"])
            self.assertEqual(archive.read("files/0"), b"stored attachment")
            manifest = archive.read("workspace.json")
            self.assertNotIn(b"private movie contents", manifest)
            self.assertEqual(json.loads(manifest)["snapshot"]["items"][0]["documentLinks"], [self.link])

        signature = source.signature()
        self.video.write_bytes(b"changed outside FlowPilot")
        self.assertEqual(source.signature(), signature)
        self.assertEqual(source.capture(package), digest)
        self.video.unlink()
        self.assertEqual(source.capture(package), digest)
        backup = self.root / "export.json"
        export_workspace(backup, self.repo.read(), {})
        self.assertEqual(read_workspace_export(backup)[0], snapshot)
        peer.apply(package, expected_digest=peer.capture(self.root / "before.flowpilot"))
        self.assertEqual(self.peer.read()["items"][0]["documentLinks"], [self.link])
        self.assertEqual(LocalAttachments(self.peer).download("first", stored["id"]), (stored, b"stored attachment"))
        self.assertFalse(self.video.exists())

    def test_workspace_move_remaps_project_identity_without_resolving_missing_file(self):
        self._link()
        move_project(self.source, self.target, "first", source_revision=1, destination_revision=0)
        moved, = (item for item in self.peer.read()["items"] if item.get("documentLinks"))
        self.assertNotEqual(moved["id"], "first")
        self.assertEqual(moved["documentLinks"], [self.link])
        self.assertFalse(any(item.get("documentLinks") for item in self.repo.read()["items"]))
        self.assertFalse(LocalAttachments(self.peer).root.exists())
        self.assertFalse(self.video.exists())

    def test_large_select_all_uses_small_lan_requests_without_losing_paths(self):
        paths = [self.video.parent / f"Site video {i:04d} 工程進度 📹.mp4" for i in range(1400)]
        links, duplicates, errors = selected_links([*paths, paths[0]], [])
        self.assertEqual((duplicates, errors), (1, []))
        batches = list(link_batches(links))
        self.assertGreater(len(batches), 1)
        snapshot = self.repo.read()
        for revision, batch in enumerate(batches):
            action = {"type": "addDocumentLinks", "id": "first", "links": batch}
            wire = json.dumps({"action": action, "expectedRevision": revision}, ensure_ascii=True)
            self.assertLess(len(wire), 128 * 1024)
            snapshot = perform(snapshot, "addDocumentLinks", id="first", links=batch)
        self.assertEqual([entry["path"] for entry in snapshot["items"][0]["documentLinks"]], list(map(str, paths)))
        self.assertFalse(LocalAttachments(self.repo).root.exists())

    def test_lan_link_actions_require_edit_rights_and_never_upload_file_bytes(self):
        accounts = AccountStore(self.root / "accounts.json")
        password = "disposable password"
        owner = accounts.bootstrap("owner", password)
        for role in ("editor", "viewer"):
            accounts.save_account(owner, role, role, password)
        files = LocalAttachments(self.repo)
        host = LanWorkspaceHost(self.repo, accounts, self.root / "identity", attachment_service=files)
        host.start(port=0, discovery_port=None)
        self.addCleanup(host.stop)
        editor, viewer = (RemoteWorkspace.connect("127.0.0.1", host.port, host.fingerprint, role, password)
                          for role in ("editor", "viewer"))
        new_path = str(self.video.with_name("Replacement.mp4"))
        self.video.write_bytes(b"untouched original")
        actions = [
            ({"type": "addDocumentLinks", "links": [self.link]}, [self.link]),
            ({"type": "renameDocumentLink", "path": self.link["path"], "name": "Site.mp4"},
             [{**self.link, "name": "Site.mp4"}]),
            ({"type": "relinkDocument", "path": self.link["path"], "newPath": new_path},
             [{"path": new_path, "name": "Site.mp4"}]),
            ({"type": "removeDocumentLink", "path": new_path}, []),
        ]
        for revision, (fields, expected) in enumerate(actions):
            action = {"id": "first", **fields}
            with self.subTest(command=action["type"]):
                with self.assertRaisesRegex(WorkspaceError, "permission"):
                    viewer.apply_action(action, revision)
                saved = editor.apply_action(action, revision)
                self.assertEqual(saved["revision"], revision + 1)
                self.assertEqual(saved["items"][0].get("documentLinks", []), expected)
                self.assertEqual(viewer.read_if_changed(revision), saved)
                with self.assertRaises(RevisionConflict):
                    editor.apply_action(action, revision)
                self.assertFalse(files.root.exists())
                self.assertEqual(self.video.read_bytes(), b"untouched original")
