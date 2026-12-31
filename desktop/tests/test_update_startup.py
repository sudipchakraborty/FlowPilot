"""Exercise automatic startup updates with no network, installer or real FlowPilot data."""

import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from unittest.mock import Mock, patch

from flowpilot_desktop import __main__ as program
from flowpilot_desktop.updater import startup
from flowpilot_desktop.updater.client import Release, UpdateError
from flowpilot_desktop.updater.release import VERSION


class _Progress:
    def __init__(self):
        self.stages = []

    def set_stage(self, text):
        self.stages.append(text)

    def wait_for(self, function, *args):
        return function(*args)


class StartupUpdateTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"LOCALAPPDATA": str(self.root)}))
        self.release = Release("9.0.0", 5 * 1024**2, "a" * 64, "b" * 40, "mock")
        self.file = self.root / "download.exe"
        self.check = self.enterContext(patch.object(startup, "check_update", return_value=self.release))
        self.download = self.enterContext(patch.object(startup, "download_update", side_effect=self._download))
        self.launch = self.enterContext(patch.object(startup, "launch_install"))
        self.progress = _Progress()

    def _download(self, *_args):
        self.file.write_bytes(b"new version")
        return self.file

    def run_update(self, arguments=()):
        return startup.update_at_startup(self.progress, list(arguments))

    def test_new_version_is_installed_without_a_question_and_keeps_the_library(self):
        arguments = ["--library", str(self.root / "home.json")]
        self.assertTrue(self.run_update(arguments))
        self.check.assert_called_once_with(VERSION)
        self.launch.assert_called_once_with(self.release, self.file, Path(sys.executable), arguments)
        self.assertTrue(self.file.exists())
        self.assertIn("9.0.0", self.progress.stages[-1])

    def test_current_offline_and_slow_checks_open_the_app(self):
        self.check.return_value = None
        self.assertFalse(self.run_update())
        self.check.side_effect = UpdateError("Offline")
        self.assertFalse(self.run_update())
        finish = Event()
        self.addCleanup(finish.set)
        self.check.side_effect = lambda _version: finish.wait(10) and self.release
        started = monotonic()
        with patch.object(startup, "CHECK_SECONDS", 0.05):
            self.assertFalse(self.run_update())
        self.assertLess(monotonic() - started, 5)
        self.download.assert_not_called()

    def test_rolled_back_version_is_not_installed_again_but_a_newer_one_is(self):
        self.assertTrue(self.run_update())
        # The helper restored the old program, so the same release is still newer.
        self.assertFalse(self.run_update())
        self.download.assert_called_once()
        self.check.return_value = Release("9.0.1", 10, "a" * 64, "b" * 40, "mock")
        self.assertTrue(self.run_update())

    def test_failed_downloads_retry_on_later_launches_then_stop(self):
        self.download.side_effect = UpdateError("Incomplete")
        for _ in range(5):
            self.assertFalse(self.run_update())
        self.assertEqual(self.download.call_count, 3)
        self.launch.assert_not_called()

    def test_failed_handoff_removes_the_download_and_opens_the_app(self):
        self.launch.side_effect = UpdateError("Blocked")
        self.assertFalse(self.run_update())
        self.assertFalse(self.file.exists())

    def test_unwritable_attempt_record_prevents_an_unbounded_loop(self):
        with patch.object(startup, "write_json_atomically", side_effect=OSError("denied")):
            self.assertFalse(self.run_update())
        self.download.assert_not_called()

    def test_launch_only_updates_packaged_apps_and_preserves_the_location(self):
        library, workspace = Path("home.json"), Path("work.json")
        update = Mock(return_value=True)
        with patch.object(startup, "update_at_startup", update), patch.dict(os.environ):
            os.environ.pop("FLOWPILOT_DESKTOP_WORKSPACE", None)
            os.environ.pop("FLOWPILOT_DESKTOP_IMPORT_FROM", None)
            options = program._launch_options
            self.assertFalse(program._updated(options([]), self.progress))
            update.assert_not_called()
            with patch.object(sys, "frozen", True, create=True):
                for argv, expected in (([], []), (["--library", str(library)], ["--library", str(library)]),
                                       (["--workspace", str(workspace)], ["--workspace", str(workspace)])):
                    self.assertTrue(program._updated(options(argv), self.progress))
                    update.assert_called_with(self.progress, expected)
                update.reset_mock()
                # A one-time import would be lost by the restart.
                self.assertFalse(program._updated(
                    options(["--workspace", "new.json", "--import-from", "old.json"]), self.progress))
                update.assert_not_called()
