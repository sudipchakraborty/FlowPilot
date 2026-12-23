"""! Manual folder reconciliation against real files and the native background scanner."""

import os
import tempfile
import unittest
from pathlib import Path
from threading import Event
from time import monotonic
from unittest.mock import patch

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from flowpilot_desktop.attachments.folder_tracker import FolderTracker
from flowpilot_desktop.attachments.folders import FolderSettings, discover_files


class ManualFolderSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.links = []
        self.project = {"id": "one", "documentLinks": self.links}
        self.allowed = True
        self.messages = []
        self.tracker = FolderTracker(FolderSettings(None, "editor"), self.append, lambda: self.allowed,
                                     (self.folder / "private.json",), interval_ms=60000)
        self.addCleanup(self.tracker.deleteLater)
        self.addCleanup(self.tracker.set_active, False)
        self.tracker.status_changed.connect(lambda _, message: self.messages.append(message))
        self.tracker.set_active(True)
        self.tracker.load(self.project)

    def append(self, batch):
        self.links.extend(batch)
        self.tracker.load(self.project)

    def wait(self):
        deadline = monotonic() + 5
        while self.tracker.busy and monotonic() < deadline:
            QTest.qWait(10)
        self.assertFalse(self.tracker.busy)

    def track(self):
        self.tracker.choose(str(self.folder), self.links)
        self.wait()

    def test_manual_sync_restores_missing_shortcuts_without_changing_automatic_exclusions(self):
        self.assertFalse(self.tracker.sync_now(self.links))
        for name in ("original.pdf", "private.json", "~$draft.docx", "filtered.tmp", "pending.txt"):
            (self.folder / name).touch()
        nested = self.folder / "nested"
        nested.mkdir()
        (nested / "child.txt").touch()
        retained = {"name": "Renamed", "path": str(self.folder / "original.pdf")}
        offline = {"name": "Offline", "path": str(self.folder / "offline.csv")}
        self.links.extend([retained, offline])
        self.track()
        pending = self.links.pop()
        self.assertEqual(pending["name"], "pending.txt")
        self.tracker.load(self.project)
        self.tracker.refresh()
        self.wait()
        self.assertEqual(self.links, [retained, offline])
        self.assertTrue(self.tracker.sync_now(self.links))
        self.assertIn("Syncing", self.messages[-1])
        self.wait()
        self.assertEqual(self.links, [retained, offline, pending])
        self.assertIn("1 shortcut", self.messages[-1])
        self.tracker.sync_now(self.links)
        self.wait()
        self.assertIn("up to date", self.messages[-1])
        self.assertEqual(self.links, [retained, offline, pending])
        self.links.remove(pending)
        self.tracker.load(self.project)
        self.tracker.refresh()
        self.wait()
        self.assertEqual(self.links, [retained, offline])
        self.assertTrue((self.folder / pending["name"]).exists())

    def test_request_during_automatic_scan_preserves_changes_made_after_click(self):
        (self.folder / "old.txt").touch()
        (self.folder / "removed.txt").touch()
        self.track()
        old = self.links.pop(0)
        self.tracker.load(self.project)
        started, released = Event(), Event()

        def slow(*args):
            started.set()
            released.wait(4)
            return discover_files(*args)

        with patch("flowpilot_desktop.attachments.folder_tracker.discover_files", side_effect=slow):
            self.tracker.refresh()
            try:
                self.assertTrue(started.wait(3))
                self.assertTrue(self.tracker.sync_now(self.links))
                self.links.clear()
                self.tracker.load(self.project)
            finally:
                released.set()
            self.wait()
        self.assertEqual(self.links, [old])

    def test_edit_during_manual_scan_and_project_switch_never_restore_stale_paths(self):
        self.track()
        entry = self.folder / "new.csv"
        entry.touch()
        started, released = Event(), Event()

        def slow(*args):
            result = discover_files(*args)
            started.set()
            released.wait(4)
            return result

        with patch("flowpilot_desktop.attachments.folder_tracker.discover_files", side_effect=slow):
            for event in ("remove", "revoke", "navigate"):
                started.clear()
                released.clear()
                try:
                    self.assertTrue(self.tracker.sync_now(self.links))
                    self.assertTrue(started.wait(3))
                    if event == "remove":
                        self.append([{"name": entry.name, "path": str(entry)}])
                        self.links.clear()
                        self.tracker.load(self.project)
                    elif event == "revoke":
                        self.allowed = False
                    else:
                        self.tracker.load({"id": "two"})
                finally:
                    released.set()
                self.wait()
                self.assertFalse(self.links)
                self.allowed = True

    def test_failed_manual_sync_does_not_restore_removed_links_on_later_poll(self):
        entry = self.folder / "withdrawn.txt"
        entry.touch()
        self.track()
        self.links.clear()
        self.tracker.load(self.project)
        with patch("flowpilot_desktop.attachments.folder_tracker.discover_files", side_effect=OSError()):
            self.tracker.sync_now(self.links)
            self.wait()
        self.assertIn("unavailable", self.messages[-1])
        self.tracker.refresh()
        self.wait()
        self.assertFalse(self.links)

    def test_inactive_or_unauthorized_project_cannot_start_a_sync(self):
        self.track()
        with patch("flowpilot_desktop.attachments.folder_tracker.discover_files") as scan:
            self.allowed = False
            self.assertFalse(self.tracker.sync_now(self.links))
            self.tracker.set_active(False)
            self.allowed = True
            self.assertFalse(self.tracker.sync_now(self.links))
            scan.assert_not_called()
