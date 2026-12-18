"""Verify automatic import keeps the browser and desktop workspaces independent."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from flowpilot_desktop.core import JsonWorkspaceRepository, apply_action
from flowpilot_desktop.paths import workspace_paths


class WorkspacePathTests(unittest.TestCase):
    def test_default_desktop_file_copies_web_once(self):
        source_seed = Path(__file__).resolve().parents[2] / "data" / "seed.json"
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            data = root / "data"
            data.mkdir()
            (data / "seed.json").write_bytes(source_seed.read_bytes())
            browser = data / "workspace.json"
            browser_repository = JsonWorkspaceRepository(browser, source_seed)
            original = browser_repository.read()
            saved = browser_repository.transact(original["revision"], lambda snapshot: apply_action(snapshot, {
                "type": "createItem", "item": {"title": "Existing project", "kind": "project", "parentId": None},
            }))
            before = browser.read_bytes()

            desktop, initialization = workspace_paths(root)
            self.assertEqual(initialization, browser)
            repository = JsonWorkspaceRepository(desktop, initialization)
            self.assertEqual(repository.read(), saved)
            repository.transact(saved["revision"], lambda snapshot: apply_action(snapshot, {
                "type": "updateWorkspace", "name": "Desktop workspace",
            }))
            self.assertEqual(browser.read_bytes(), before)
            self.assertEqual(json.loads(desktop.read_text(encoding="utf-8"))["workspace"]["name"], "Desktop workspace")
            self.assertEqual(workspace_paths(root), (desktop, data / "seed.json"))
            with self.assertRaises(ValueError):
                workspace_paths(root, browser)
            with self.assertRaises(ValueError):
                workspace_paths(root, data / "seed.json")

    def test_explicit_import_requires_a_new_destination(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            source = root / "original.json"
            destination = root / "native.json"
            source.touch()
            self.assertEqual(workspace_paths(root, destination, source), (destination, source))
            destination.touch()
            with self.assertRaisesRegex(ValueError, "already exists"):
                workspace_paths(root, destination, source)
