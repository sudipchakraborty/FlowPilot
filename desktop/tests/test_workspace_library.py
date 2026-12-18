"""Exercise local workspace creation without Qt or the user's files."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flowpilot_desktop.collaboration.accounts import AccountStore
from flowpilot_desktop.core import WorkspaceError
from flowpilot_desktop.workspace_library import WorkspaceLibrary, account_file
from tests.test_core import seed_data


class WorkspaceLibraryTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve() / "original.json"
        self.seed = self.base.with_name("seed.json")
        for path in (self.seed, self.base):
            path.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.library = WorkspaceLibrary(self.base, self.seed)

    def test_creates_blank_isolated_workspace_with_its_own_administrator(self):
        before = self.base.read_bytes()
        path, account = self.library.create("  East / West  ", "owner", "example password", "owner@example.test")
        self.assertEqual(path.parent.parent, self.library.directory)
        self.assertEqual(self.base.read_bytes(), before)
        self.assertFalse(account_file(self.base).exists())
        snapshot = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(snapshot["workspace"], {"name": "East / West"})
        self.assertEqual(snapshot["statuses"], seed_data()["statuses"])
        self.assertEqual(snapshot["revision"], 0)
        self.assertEqual(snapshot["nextItemNumber"], 1)
        for field in ("items", "activity", "members"):
            self.assertEqual(snapshot[field], [])
        self.assertNotIn("preservedField", snapshot)
        store = AccountStore(account_file(path))
        self.assertEqual(store.resolve(account).role, "admin")
        self.assertEqual(store.authenticate("owner", "example password").email, "owner@example.test")
        self.assertEqual(self.library.choices(path), [(path, "East / West"), (self.base, "Example")])
        self.assertEqual(self.library.restore(self.library.identifier(path)), path)
        self.assertEqual(self.library.restore("../../../outside"), self.base)

    def test_empty_duplicate_and_failed_setup_never_publish_a_workspace(self):
        for name in ("  ", "eXample ", "x" * 81):
            with self.subTest(name=name), self.assertRaises(WorkspaceError):
                self.library.create(name, "admin", "a test password")
        with self.assertRaises(WorkspaceError):
            self.library.create("Test", "bad username", "a test password")
        with patch("flowpilot_desktop.workspace_library.write_json_atomically", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.library.create("Test", "admin", "a test password")
        self.assertEqual(self.library.choices(self.base), [(self.base, "Example")])
        self.assertFalse(list(self.library.directory.iterdir()))

    def test_names_follow_renames_and_missing_files_are_never_reinitialized(self):
        path, _ = self.library.create("Other", "owner", "a test password")
        key = self.library.identifier(path)
        snapshot = json.loads(path.read_text(encoding="utf-8"))
        snapshot["workspace"]["name"] = "Renamed"
        path.write_text(json.dumps(snapshot), encoding="utf-8")
        self.assertEqual(self.library.choices(path)[0], (path, "Renamed"))
        with self.assertRaises(WorkspaceError):
            self.library.create("Renamed", "another", "another password")
        path.unlink()
        self.assertEqual(self.library.restore(key), self.base)
        self.assertEqual(self.library.choices(self.base), [(self.base, "Example")])
        self.assertFalse(path.exists())
