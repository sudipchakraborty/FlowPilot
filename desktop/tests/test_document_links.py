"""! Project document shortcut commands, portable paths and storage validation."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from flowpilot_desktop.collaboration import AccountStore
from flowpilot_desktop.collaboration.accounts import permits
from flowpilot_desktop.collaboration.workspace import LocalWorkspace
from flowpilot_desktop.core import JsonWorkspaceRepository, RevisionConflict, WorkspaceError, validate_snapshot
from flowpilot_desktop.core.document_links import change_document_links, path_key, validate_document_path
from tests.test_core import perform, seed_data


_MOVIE = {"name": "Visit.mp4", "path": r"D:\Project Files\Visit.mp4"}
_SHARED = {"name": "Visit.mp4", "path": r"\\fileserver\Team Docs\Visit.mp4"}


class DocumentLinksTests(unittest.TestCase):
    def test_multiple_paths_with_same_filename_and_windows_duplicate_variants(self):
        raw = seed_data()
        alternate = {"name": "other name", "path": "d:/PROJECT files/./Draft/../visit.MP4"}
        source = [_MOVIE.copy(), alternate, _SHARED.copy()]
        saved = perform(raw, "addDocumentLinks", id="first", links=source)
        source[0]["name"] = "Edited later"
        self.assertEqual(saved["items"][0]["documentLinks"], [_MOVIE, _SHARED])
        self.assertNotIn("documentLinks", saved["items"][1])
        self.assertEqual(raw, seed_data())
        self.assertEqual(perform(saved, "addDocumentLinks", id="first", links=[alternate, _SHARED]), saved)
        self.assertEqual(len(saved["activity"]), 1)
        self.assertNotIn("Visit.mp4", saved["activity"][0]["detail"])
        self.assertEqual(path_key(_SHARED["path"]), path_key("//FILESERVER/team docs/visit.MP4"))
        self.assertNotEqual(path_key("/project/Doc.pdf"), path_key("/project/doc.pdf"))
        validate_snapshot(saved)

    def test_rename_relink_and_remove_affect_metadata_only(self):
        saved = perform(seed_data(), "addDocumentLinks", id="first", links=[_MOVIE, _SHARED])
        alias = "Évaluation 2026.mp4"
        renamed = perform(saved, "renameDocumentLink", id="first", path=_MOVIE["path"].upper(), name=alias)
        self.assertEqual(renamed["items"][0]["documentLinks"][0], {**_MOVIE, "name": alias})
        with self.assertRaises(WorkspaceError):
            perform(renamed, "relinkDocument", id="first", path=_MOVIE["path"], newPath=_SHARED["path"])
        target = "/external/video/new recording.mp4"
        replaced = perform(renamed, "relinkDocument", id="first", path=_MOVIE["path"], newPath=target)
        self.assertEqual(replaced["items"][0]["documentLinks"], [{"name": alias, "path": target}, _SHARED])
        with self.assertRaises(WorkspaceError):
            perform(replaced, "removeDocumentLink", id="first", path=_MOVIE["path"])
        removed = perform(replaced, "removeDocumentLink", id="first", path=target)
        self.assertEqual(removed["items"][0]["documentLinks"], [_SHARED])
        self.assertEqual(saved["items"][0]["documentLinks"], [_MOVIE, _SHARED])
        validate_snapshot(removed)

    def test_bulk_removal_preserves_order_and_records_one_activity(self):
        lower = {"name": "doc.pdf", "path": "/project/doc.pdf"}
        upper = {"name": "Doc.pdf", "path": "/project/Doc.pdf"}
        links = [_MOVIE, upper, lower, _SHARED]
        saved = perform(seed_data(), "addDocumentLinks", id="first", links=links)
        result = perform(saved, "removeDocumentLinks", id="first", paths=[lower["path"], "d:/project files/VISIT.MP4"])
        self.assertEqual(result["items"][0]["documentLinks"], [upper, _SHARED])
        self.assertEqual(saved["items"][0]["documentLinks"], links)
        event, *earlier = result["activity"]
        self.assertEqual(earlier, saved["activity"])
        self.assertEqual(event["detail"], "Removed 2 document shortcuts.")
        self.assertEqual(event["itemId"], "first")
        validate_snapshot(result)

    def test_bulk_removal_rejects_invalid_duplicate_or_missing_paths_before_any_change(self):
        links = [_MOVIE, _SHARED]
        item = {"kind": "project", "documentLinks": links.copy()}
        path = _MOVIE["path"]
        for bad in (None, [], path, [None], [path, 1], [path, "../relative"], [path, path.upper()],
                    [path, "D:/missing.pdf"]):
            with self.subTest(paths=bad):
                with self.assertRaises(WorkspaceError):
                    change_document_links(item, {"type": "removeDocumentLinks", "paths": bad})
                self.assertEqual(item["documentLinks"], links)

    def test_bulk_removal_enforces_access_and_one_revision_for_all_shortcuts(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        path = root / "project.json"
        snapshot = perform(seed_data(), "addDocumentLinks", id="first", links=[_MOVIE, _SHARED])
        path.write_text(json.dumps(snapshot), encoding="utf-8")
        repository = JsonWorkspaceRepository(path, None)
        accounts = AccountStore(root / "accounts.json")
        owner = accounts.bootstrap("owner", "disposable password")
        sessions = {}
        for role in ("viewer", "editor"):
            accounts.save_account(owner, role, role, "disposable password")
            sessions[role] = LocalWorkspace(repository, accounts, accounts.authenticate(role, "disposable password"))
        action = {"type": "removeDocumentLinks", "id": "first", "paths": [_MOVIE["path"], _SHARED["path"]]}
        with self.assertRaisesRegex(WorkspaceError, "permission"):
            sessions["viewer"].apply_action(action, 0)
        removed = sessions["editor"].apply_action(action, 0)
        self.assertEqual(removed["revision"], 1)
        self.assertEqual(removed["activity"][0]["actor"], "editor")
        self.assertEqual(repository.read()["items"][0]["documentLinks"], [])
        with self.assertRaises(RevisionConflict):
            sessions["editor"].apply_action(action, 0)

    def test_kind_change_keeps_existing_links_manageable(self):
        with self.assertRaises(WorkspaceError):
            perform(seed_data(), "addDocumentLinks", id="epic", links=[_MOVIE])
        saved = perform(seed_data(), "addDocumentLinks", id="first", links=[_MOVIE])
        changed = perform(saved, "updateItem", id="first", patch={"kind": "task"})
        validate_snapshot(changed)
        self.assertEqual(changed["items"][0]["documentLinks"], [_MOVIE])
        removed = perform(changed, "removeDocumentLink", id="first", path=_MOVIE["path"])
        self.assertFalse(removed["items"][0].get("documentLinks"))
        validate_snapshot(removed)

    def test_reject_relative_paths_devices_urls_streams_and_malformed_names(self):
        for path in (None, 15, [], "", "demo.mp4", "D:demo.mp4", r"\folder\demo.mp4", "https://example.com/home",
                     "file:///C:/demo.mp4", r"\\?\D:\a.txt", r"\\.\pipe\thing", r"\\server\share",
                     r"\\host\pipe\test", r"/\host\share\test", r"D:\notes.txt:secret", "C:/CON.pdf", "D:/folder/nul/x", "C:/",
                     "D:/file.", "D:/name\x00.pdf", "D:/file\ud800", "D:/file/..", "/tmp/"):
            with self.subTest(path=path), self.assertRaises(WorkspaceError):
                validate_document_path(path)
        for name in ([], "", " ", "nul.txt", "../thing", "bad:stream", "x" * 256):
            with self.subTest(name=name), self.assertRaises(WorkspaceError):
                perform(seed_data(), "addDocumentLinks", id="first", links=[{**_MOVIE, "name": name}])

    def test_bad_records_cannot_hide_content_or_partially_add(self):
        original = seed_data()
        for bad in (None, 1, {}, [None], [_MOVIE, {"name": "x"}], [_MOVIE, {**_SHARED, "content": "abc"}],
                    [_MOVIE, {**_SHARED, "path": "../file"}]):
            with self.subTest(bad=bad):
                with self.assertRaises(WorkspaceError):
                    perform(original, "addDocumentLinks", id="first", links=bad)
                stored = seed_data()
                stored["items"][0]["documentLinks"] = bad
                with self.assertRaises(WorkspaceError) as raised:
                    validate_snapshot(stored)
                self.assertEqual(raised.exception.code, "invalid_snapshot")
        self.assertEqual(original, seed_data())
        duplicate = seed_data()
        duplicate["items"][0]["documentLinks"] = [_MOVIE, {**_MOVIE, "path": _MOVIE["path"].upper()}]
        with self.assertRaises(WorkspaceError):
            validate_snapshot(duplicate)

    def test_only_editors_can_change_links_and_repeating_an_add_keeps_the_original_author(self):
        for command in ("addDocumentLinks", "renameDocumentLink", "removeDocumentLink", "removeDocumentLinks",
                        "relinkDocument"):
            self.assertTrue(permits("admin", command))
            self.assertTrue(permits("editor", command))
            self.assertFalse(permits("viewer", command))
        root = Path(self.enterContext(TemporaryDirectory()))
        path = root / "project.json"
        path.write_text(json.dumps(seed_data()), encoding="utf-8")
        repository = JsonWorkspaceRepository(path, None)
        accounts = AccountStore(root / "accounts.json")
        owner = accounts.bootstrap("owner", "disposable password")
        accounts.save_account(owner, "editor", "editor", "disposable password")
        editor = accounts.authenticate("editor", "disposable password")
        action = {"type": "addDocumentLinks", "id": "first", "links": [_MOVIE]}
        original = LocalWorkspace(repository, accounts, owner).apply_action(action, 0)
        again = LocalWorkspace(repository, accounts, editor).apply_action(action, 1)
        self.assertEqual(again["activity"], original["activity"])
        self.assertEqual(again["activity"][0]["actor"], "owner")
        self.assertEqual(repository.read()["items"][0]["documentLinks"], [_MOVIE])
