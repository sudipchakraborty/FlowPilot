"""Verify the packaged launcher without using a real Windows user library."""

import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flowpilot_desktop.__main__ import _launch_options
from flowpilot_desktop.core import JsonWorkspaceRepository
from flowpilot_desktop.paths import resource_root, workspace_paths


class WindowsLaunchTests(unittest.TestCase):
    def test_workspace_survives_a_new_extraction_folder(self):
        source = resource_root() / "data" / "seed.json"
        with TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            user = base / "Local AppData"
            with patch.dict(os.environ, LOCALAPPDATA=str(user)), patch.object(sys, "frozen", True, create=True):
                expected = user / "FlowPilot" / "data" / "desktop-workspace.json"
                for name in ("first", "after upgrade"):
                    bundle = base / name
                    seed = bundle / "data" / "seed.json"
                    seed.parent.mkdir(parents=True)
                    seed.write_bytes(source.read_bytes())
                    with patch.object(sys, "_MEIPASS", str(bundle), create=True):
                        path, initial = workspace_paths(resource_root())
                    self.assertEqual(path, expected)
                    self.assertEqual(initial, seed)
                    self.assertEqual(path.exists(), name != "first")
                    self.assertEqual(JsonWorkspaceRepository(path, initial).read()["items"], [])
                    self.assertEqual(list(seed.parent.iterdir()), [seed])
                    with self.assertRaisesRegex(ValueError, "seed.json"):
                        workspace_paths(bundle, seed)

    def test_library_switch_overrides_inherited_environment_without_disabling_restore(self):
        with patch.dict(os.environ, FLOWPILOT_DESKTOP_WORKSPACE="other.json", FLOWPILOT_DESKTOP_IMPORT_FROM="old.json"):
            args = _launch_options(["--library", "existing workspace.json"])
            self.assertEqual(args.library, Path("existing workspace.json"))
            self.assertIsNone(args.workspace)
            self.assertIsNone(args.import_from)
            normal = _launch_options([])
            self.assertEqual(normal.workspace, Path("other.json"))
            self.assertEqual(normal.import_from, Path("old.json"))
