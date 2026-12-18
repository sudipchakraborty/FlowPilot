import json
import tempfile
import unittest
from pathlib import Path

from flowpilot_desktop.core import JsonWorkspaceRepository, WorkspaceError
from flowpilot_desktop.core.transfer import create_workspace_backup, export_workspace, read_workspace_export

from tests.test_core import perform, seed_data


class WorkspaceTransferTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="flowpilot-transfer-test-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.export_path = self.root / "FlowPilot export.json"

    def test_restores_a_configured_workspace_in_an_independent_repository(self):
        source = perform(seed_data(), "addComment", id="nested", body="Ready for review")
        source = perform(source, "saveStatus", id="todo", name="Review", color="#112233")
        source = perform(source, "updateWorkspace", name="Engineering – কলকাতা")
        source["revision"] = 14
        preferences = {
            "theme": "dark", "projectId": "first", "view": "board",
            "filters": {"status": "todo", "assignee": "owner", "priority": "medium", "upcoming": True},
        }

        export_workspace(self.export_path, source, preferences)
        imported, imported_preferences = read_workspace_export(str(self.export_path))

        self.assertEqual(imported, source)
        self.assertEqual(imported_preferences, preferences)
        seed = self.root / "receiver-seed.json"
        seed.write_text(json.dumps(seed_data()), encoding="utf-8")
        destination = self.root / "receiver" / "workspace.json"
        saved = JsonWorkspaceRepository(destination, seed).transact(0, lambda _: imported)
        self.assertEqual(saved, {**source, "revision": 1})
        self.assertEqual(JsonWorkspaceRepository(destination, seed).read(), saved)

    def test_rejects_malformed_or_incompatible_exports(self):
        bundle = {
            "format": "flowpilot-desktop-workspace",
            "version": 1,
            "snapshot": seed_data(),
            "preferences": {},
        }
        dangling_parent = seed_data()
        dangling_parent["items"][2]["parentId"] = "absent"
        invalid = [
            "{partial",
            json.dumps(seed_data()),
            json.dumps({**bundle, "version": True}),
            json.dumps({**bundle, "version": 2}),
            json.dumps({**bundle, "snapshot": dangling_parent}),
            json.dumps({**bundle, "preferences": []}),
            json.dumps({**bundle, "preferences": {"value": float("inf")}}),
            json.dumps(bundle).replace('"version": 1', '"version": 2, "version": 1', 1),
            json.dumps(bundle).replace('"preferences": {}', '"preferences": {"value": 1e999}'),
        ]
        for fixture in invalid:
            with self.subTest(fixture=fixture[:90]):
                self.export_path.write_text(fixture, encoding="utf-8")
                with self.assertRaises(WorkspaceError) as failure:
                    read_workspace_export(self.export_path)
                self.assertEqual(failure.exception.code, "invalid_export")

    def test_failed_export_keeps_the_previous_export_readable(self):
        export_workspace(self.export_path, seed_data(), {"theme": "system"})
        before = self.export_path.read_bytes()

        with self.assertRaises(WorkspaceError):
            export_workspace(self.export_path, seed_data(), {"futureSetting": float("nan")})

        self.assertEqual(self.export_path.read_bytes(), before)
        self.assertEqual(list(self.root.iterdir()), [self.export_path])

    def test_repeated_backups_keep_independent_recovery_files_beside_workspace(self):
        workspace_path = self.root / "desktop-workspace.json"
        before = seed_data()
        after = perform(before, "updateWorkspace", name="Later")
        first = create_workspace_backup(workspace_path, before, {"theme": "system"})
        second = create_workspace_backup(workspace_path, after, {"theme": "light"})

        self.assertNotEqual(first, second)
        self.assertEqual(first.parent, workspace_path.parent)
        self.assertEqual(second.parent, workspace_path.parent)
        self.assertEqual(read_workspace_export(first), (before, {"theme": "system"}))
        self.assertEqual(read_workspace_export(second), (after, {"theme": "light"}))
