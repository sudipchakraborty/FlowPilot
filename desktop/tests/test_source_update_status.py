"""Startup outcomes remain visible even after the source process restarts."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time_ns
from unittest.mock import patch

from flowpilot_desktop import source_updates as updates
from flowpilot_desktop.core.repository import _acquire_lock
from flowpilot_desktop.source_policy import validate_content


class StartupUpdateTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.directory = self.root / ".git"
        self.directory.mkdir()
        self.status = self.directory / "flowpilot-update-status.json"

    def test_offline_keeps_current_app_and_reports_the_reason(self):
        with patch.object(updates, "pull_updates", side_effect=updates.UpdateBlocked("Network unavailable")):
            self.assertFalse(updates.check_at_startup(self.root))
        self.assertIn("Network unavailable", updates.status_message(self.root))
        self.assertFalse(json.loads(self.status.read_text())["ok"])
        self.assertFalse((self.directory / "flowpilot-source.enabled").exists())

    def test_status_write_failure_does_not_suppress_restart(self):
        self.status.mkdir()
        with patch.object(updates, "pull_updates", return_value=True):
            self.assertTrue(updates.check_at_startup(self.root))

    def test_current_and_updated_results_are_distinguishable(self):
        with patch.object(updates, "pull_updates", side_effect=[False, True]):
            self.assertFalse(updates.check_at_startup(self.root))
            current = updates.status_message(self.root)
            self.assertTrue(updates.check_at_startup(self.root))
        self.assertNotEqual(current, updates.status_message(self.root))
        self.assertTrue(json.loads(self.status.read_text())["ok"])

    def test_no_checkout_does_not_create_git_metadata(self):
        self.directory.rmdir()
        self.assertFalse(updates.check_at_startup(self.root))
        self.assertFalse(self.directory.exists())
        self.assertIn("Git", updates.status_message(self.root))

    def test_concurrent_launch_cannot_start_using_files_during_an_update(self):
        with (self.directory / "flowpilot-source.lock").open("a+b") as other:
            _acquire_lock(other)
            with self.assertRaisesRegex(updates.StartupConflict, "Another"):
                updates.check_at_startup(self.root)

    def test_process_loading_during_another_update_yields_to_its_restart(self):
        started = time_ns()
        with patch.object(updates, "pull_updates", return_value=True):
            self.assertTrue(updates.check_at_startup(self.root))
            with self.assertRaises(updates.StartupConflict):
                updates.check_at_startup(self.root, started_ns=started)

    def test_public_test_fixtures_do_not_relax_the_outgoing_secret_checks(self):
        fixture = b'password = "' + b'x' * 20 + b'"'
        path = "desktop/tests/test_smtp_credentials.py"
        with self.assertRaises(ValueError):
            validate_content(path, fixture)
        updates._approve(path, fixture)
