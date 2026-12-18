"""Portable workspace files, bad input handling, and atomic import publication."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile

from flowpilot_desktop.attachments.store import AttachmentStore, attachment_root
from flowpilot_desktop.core import WorkspaceError
from flowpilot_desktop.workspace_library import WorkspaceLibrary, account_file
from flowpilot_desktop.workspace_package import export_package, open_workspace_package
from tests.test_core import seed_data


class PackageTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.home = self.root / "original.json"
        self.package = self.root / "planning.flowpilot"
        self.snapshot = seed_data()
        self.home.write_text(json.dumps(self.snapshot), encoding="utf-8")
        self.library = WorkspaceLibrary(self.home, self.home)
        self.store = AttachmentStore(attachment_root(self.home), lambda: self.snapshot)
        self.repo = SimpleNamespace(read=lambda: self.snapshot, attachments=self.store)

    def test_only_live_files_travel_and_identifiers_utc_timestamps_and_names_round_trip(self):
        account_file(self.home).parent.mkdir()
        account_file(self.home).write_bytes(b"private host data")
        self.store.add("peer", "deleted.dxf", b"hidden file")
        self.snapshot["items"].pop()
        first = self.store.add("first", "আঁকা.dxf", b"original")
        second = self.store.add("first", "আঁকা.dxf", b"")
        self.assertEqual(export_package(self.package, self.repo, {"theme": "light"}), 2)
        self.assertNotIn(b"private host data", self.package.read_bytes())
        self.assertNotIn(b"hidden file", self.package.read_bytes())
        with open_workspace_package(self.package) as source:
            self.assertEqual(source.snapshot, self.snapshot)
            self.assertEqual(source.preferences, {"theme": "light"})
            saved, _ = self.library.create("Separate", "owner", "new password", source=source)
        restored = AttachmentStore(attachment_root(saved), lambda: self.snapshot)
        self.assertEqual(restored.download("first", first["id"]), (first, b"original"))
        self.assertEqual(restored.download("first", second["id"]), (second, b""))
        self.assertEqual(account_file(self.home).read_bytes(), b"private host data")

    def test_an_export_failure_does_not_overwrite_an_existing_package(self):
        self.package.write_bytes(b"previous")
        self.repo.read = Mock(side_effect=[self.snapshot, {**self.snapshot, "revision": 2}])
        with self.assertRaises(WorkspaceError):
            export_package(self.package, self.repo, {})
        self.assertEqual(self.package.read_bytes(), b"previous")
        self.assertFalse(list(self.root.glob("*.tmp")))

    def test_untrusted_file_paths_sizes_item_references_and_extra_members_are_rejected(self):
        self.store.add("first", "document.txt", b"data")
        export_package(self.package, self.repo, {})
        with ZipFile(self.package) as archive:
            raw = archive.read("workspace.json")
        for name, fields in (
            ("../escaped", {}), ("files/0", {"id": "../escape"}), ("files/0", {"name": "NUL.txt"}),
            ("files/0", {"size": 0}), ("files/0", {"size": 1024 ** 3}), ("files/0", {"itemId": "gone"}),
            ("files/0", {"createdAt": None}), ("files/0", {"itemId": []}),
        ):
            with self.subTest(name=name, fields=fields):
                document = json.loads(raw)
                document["attachments"][0].update(fields)
                with ZipFile(self.package, "w") as archive:
                    archive.writestr("workspace.json", json.dumps(document))
                    archive.writestr(name, b"data")
                with self.assertRaises(WorkspaceError), open_workspace_package(self.package):
                    self.fail("Invalid package opened")
        self.assertFalse((self.root / "escaped").exists())
        self.assertFalse(self.library.directory.exists())

    def test_corrupt_file_bytes_abort_the_entire_import_before_publication(self):
        self.store.add("first", "drawing.dxf", b"unique original payload")
        export_package(self.package, self.repo, {})
        self.package.write_bytes(self.package.read_bytes().replace(b"unique original payload", b"unique modified payload"))
        with open_workspace_package(self.package) as source, self.assertRaises(WorkspaceError):
            self.library.create("Separate", "owner", "new password", source=source)
        self.assertEqual(list(self.library.directory.iterdir()), [])
        self.assertEqual(self.library.choices(self.home), [(self.home, "Example")])
