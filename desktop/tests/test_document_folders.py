"""! Exercise real directory discovery and Qt project navigation using disposable files."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from threading import Event
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from flowpilot_desktop.app import WorkspaceWindow
from flowpilot_desktop.attachments.folders import FolderSettings, discover_files
from flowpilot_desktop.core import JsonWorkspaceRepository, WorkspaceError
from tests.test_core import seed_data


class DocumentFolderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = JsonWorkspaceRepository(self.base / "project.json", None)
        self.repo.data_path.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.folder = self.base / "Documents and plans"
        self.folder.mkdir()

    def window(self, username="alice", role="editor", *, identity=None, workspace="A"):
        self.repo.account = SimpleNamespace(username=username, role=role)
        settings = QSettings(str(self.base / "preferences.ini"), QSettings.Format.IniFormat)
        settings.beginGroup("workspaces/" + workspace)
        window = WorkspaceWindow(self.repo, settings=settings, document_account=identity)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        window.show()
        self.app.processEvents()
        return window

    def wait(self, ready):
        deadline = monotonic() + 6
        while not ready() and monotonic() < deadline:
            QTest.qWait(15)
        self.assertTrue(ready())

    def links(self, project="first"):
        item = next(item for item in self.repo.read()["items"] if item["id"] == project)
        return item.get("documentLinks", [])

    def documents(self, window, project="first"):
        window.open_project(project)
        view = window.views.documents_view
        window.views.setCurrentWidget(view)
        self.wait(view.refresh_button.isEnabled)
        return view

    def choose(self, view, folder):
        with patch.object(QFileDialog, "getExistingDirectory", return_value=str(folder)) as picker:
            view.folder_button.click()
            picker.assert_called_once()

    def sync_from_menu(self, view):
        viewport = view.table.viewport()
        point = QPoint(20, 15)
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, viewport.mapToGlobal(point))
        self.app.sendEvent(viewport, event)
        menu = self.app.activePopupWidget()
        self.assertIsNotNone(menu)
        action = next(a for a in menu.actions() if a.text() == "Sync with folder")
        self.assertTrue(action.isEnabled())
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
        self.wait(lambda: not view._tracker.busy)

    def test_context_sync_chooses_folder_then_restores_removed_links_only_on_request(self):
        window = self.window()
        view = self.documents(window)
        original = self.folder / "A.pdf"
        original.write_bytes(b"untouched")
        with patch.object(QFileDialog, "getExistingDirectory", return_value=""):
            self.sync_from_menu(view)
        self.assertEqual(self.links(), [])
        with patch.object(QFileDialog, "getExistingDirectory", return_value=str(self.folder)) as picker:
            self.sync_from_menu(view)
            picker.assert_called_once()
        self.assertEqual(self.links(), [{"name": "A.pdf", "path": str(original)}])
        window.dispatch({"type": "removeDocumentLink", "id": "first", "path": str(original)})
        view._tracker.refresh()
        self.wait(lambda: not view._tracker.busy)
        self.assertEqual(self.links(), [])
        with patch.object(QFileDialog, "getExistingDirectory") as picker:
            self.sync_from_menu(view)
            self.assertEqual(len(self.links()), 1)
            self.assertIn("Added 1", view.folder_caption.text())
            self.sync_from_menu(view)
            picker.assert_not_called()
        self.assertIn("up to date", view.folder_caption.text())
        self.assertEqual(len(self.links()), 1)
        self.assertEqual(original.read_bytes(), b"untouched")

    def test_initial_scan_then_polling_on_other_tab_and_catchup_on_reopen(self):
        window = self.window()
        original = self.folder / "Plan #1.pdf"
        original.write_bytes(b"fixture")
        window.dispatch({"type": "addDocumentLinks", "id": "first",
                         "links": [{"name": "My label", "path": str(original)}]})
        first = self.folder / "Résumé.txt"
        first.touch()
        view = self.documents(window)
        self.assertTrue(view.folder_button.isVisible())
        self.assertEqual(len(self.links()), 1)
        self.choose(view, self.folder)
        self.wait(lambda: view.table.rowCount() == 2)
        self.assertEqual(self.links(), [{"name": "My label", "path": str(original)},
                                        {"name": first.name, "path": str(first)}])
        revision = window.snapshot["revision"]
        window.views.setCurrentWidget(window.views.board_view)
        self.assertFalse(view.isVisible())
        (self.folder / "Follow-up.png").touch()
        self.wait(lambda: len(self.links()) == 3)
        self.assertEqual(window.snapshot["revision"], revision + 1)
        self.assertIs(window.views.currentWidget(), window.views.board_view)
        window.dispatch({"type": "removeDocumentLink", "id": "first", "path": str(first)})
        window.close()
        (self.folder / "Later.csv").touch()
        reopened = self.window()
        self.assertIs(reopened.views.currentWidget(), reopened.views.board_view)
        self.wait(lambda: len(self.links()) == 3)
        self.assertEqual([r["name"] for r in self.links()], ["My label", "Follow-up.png", "Later.csv"])
        self.assertTrue(first.exists())
        self.assertEqual(original.read_bytes(), b"fixture")
        self.assertNotIn("documentFolders", json.dumps(reopened._preferences()))

    def test_switch_folder_stop_and_missing_drive_recovery(self):
        window = self.window()
        view = self.documents(window)
        (self.folder / "report.pdf").touch()
        self.choose(view, self.folder)
        self.wait(lambda: len(self.links()) == 1)
        alternate = self.base / "Alternate"
        alternate.mkdir()
        self.choose(view, alternate)
        self.wait(lambda: not view._tracker.busy)
        (self.folder / "old.txt").touch()
        alternate.rmdir()
        view._tracker.refresh()
        self.wait(lambda: "unavailable" in view.folder_caption.text())
        alternate.mkdir()
        (alternate / "returned.txt").touch()
        view._tracker.refresh()
        self.wait(lambda: len(self.links()) == 2)
        self.assertEqual([r["name"] for r in self.links()], ["report.pdf", "returned.txt"])
        self.assertTrue(view.stop_button.isVisible())
        view.stop_button.click()
        self.assertEqual(view.folder_button.text(), "Track folder")
        self.assertFalse(view._tracker._timer.isActive())
        (alternate / "after-stop.txt").touch()
        window.close()
        reopened = self.window()
        self.assertEqual(reopened.views.documents_view._tracker.folder, "")
        self.assertEqual(len(self.links()), 2)

    def test_workspace_user_project_and_viewer_isolation(self):
        owner = self.window(identity="first-account")
        self.choose(self.documents(owner), self.folder)
        owner.close()
        (self.folder / "new.txt").touch()
        with patch("flowpilot_desktop.attachments.folder_tracker.discover_files") as scan:
            for options in ({"username": "bob"}, {"identity": "new-alice"},
                            {"identity": "first-account", "workspace": "B"},
                            {"identity": "first-account", "role": "viewer"}):
                other = self.window(**options)
                panel = self.documents(other)
                if options.get("role") == "viewer":
                    for control in (panel.folder_button, panel.stop_button):
                        self.assertFalse(control.isVisible() or control.isEnabled())
                    self.assertIsNone(panel._tracker)
                else:
                    self.assertEqual(panel._tracker.folder, "")
                other.close()
            scan.assert_not_called()
        restored = self.window(identity="first-account")
        self.wait(lambda: len(self.links()) == 1)
        panel = self.documents(restored, "second")
        self.assertEqual(panel._tracker.folder, "")
        self.assertFalse(panel.stop_button.isVisible())
        self.assertEqual(self.links("second"), [])

    def test_slow_scan_cannot_publish_after_project_change_or_revocation(self):
        window = self.window()
        view = self.documents(window)
        (self.folder / "slow.pdf").touch()
        started, released = Event(), Event()

        def slow(*args):
            started.set()
            released.wait(5)
            return discover_files(*args)

        with patch("flowpilot_desktop.attachments.folder_tracker.discover_files", side_effect=slow):
            self.choose(view, self.folder)
            try:
                self.wait(started.is_set)
                window.open_project("second")
            finally:
                released.set()
            self.wait(lambda: not view._tracker.busy)
            self.assertEqual(self.links(), [])
            self.assertEqual(self.links("second"), [])
            started.clear()
            released.clear()
            window.open_project("first")
            try:
                self.wait(started.is_set)
                window._session_invalid = True
            finally:
                released.set()
            self.wait(lambda: not view._tracker.busy)
            self.assertEqual(self.links(), [])

    def test_failed_dispatch_retries_and_relink_does_not_resurrect_original(self):
        window = self.window()
        view = self.documents(window)
        original = self.folder / "before.txt"
        original.touch()
        with patch.object(view, "_dispatch", side_effect=WorkspaceError("Cannot save now")):
            self.choose(view, self.folder)
            self.wait(lambda: "Cannot save now" in view.folder_caption.text())
            self.assertEqual(self.links(), [])
        view._tracker.refresh()
        self.wait(lambda: len(self.links()) == 1)
        moved = self.base / "new.txt"
        moved.touch()
        window.dispatch({"type": "relinkDocument", "id": "first", "path": str(original), "newPath": str(moved)})
        view._tracker.refresh()
        self.wait(lambda: not view._tracker.busy)
        self.assertEqual(self.links(), [{"name": original.name, "path": str(moved)}])

    def test_picker_cancel_stop_and_stale_results_leave_only_authorized_links(self):
        window = self.window()
        view = self.documents(window)
        (self.folder / "pending.pdf").touch()
        started, released = Event(), Event()

        def delayed(*args):
            records = discover_files(*args)
            started.set()
            released.wait(5)
            return records

        with patch("flowpilot_desktop.attachments.folder_tracker.discover_files", side_effect=delayed):
            self.choose(view, self.folder)
            try:
                self.wait(started.is_set)
                self.choose(view, "")
                self.assertEqual(view._tracker.folder, str(self.folder))
                view.stop_button.click()
            finally:
                released.set()
            self.wait(lambda: not view._tracker.busy)
        self.assertEqual(self.links(), [])
        self.assertEqual(view._tracker.folder, "")

    def test_only_direct_visible_regular_files_and_no_document_reads(self):
        nested = self.folder / "not included"
        nested.mkdir()
        (nested / "nested.pdf").touch()
        for name in ("~$opened.docx", "download.crdownload", ".hidden", "skip.tmp", "Thumbs.db"):
            (self.folder / name).touch()
        protected = self.folder / "private.json"
        protected.touch()
        included = self.folder / "included.pdf"
        included.touch()
        with patch.object(Path, "open", side_effect=AssertionError("Read file contents")):
            self.assertEqual(discover_files(str(self.folder), set(), (protected,)),
                             ([{"name": included.name, "path": str(included)}], 0))
            with self.assertRaises(WorkspaceError):
                discover_files(str(self.folder), set(), (self.base,))
        choices = FolderSettings(None, "alice")
        choices.write(("project", "creation"), str(self.folder), {"included.pdf"})
        self.assertEqual(choices.read(("project", "creation")), (str(self.folder), {"included.pdf"}))
        self.assertEqual(choices.read(("project", "replacement")), ("", set()))
        choices.write(("project", "creation"), "relative", set())
        self.assertEqual(choices.read(("project", "creation")), ("", set()))

    def test_controls_fit_the_minimum_window(self):
        window = self.window()
        window.resize(820, 560)
        view = self.documents(window)
        folder = self.folder / ("Long folder title " * 5).strip()
        folder.mkdir()
        self.choose(view, folder)
        self.wait(lambda: not view._tracker.busy)
        self.app.processEvents()
        self.assertEqual(window.width(), 820)
        self.assertGreater(view.table.height(), 50)
        for control in (view.folder_button, view.stop_button, view.refresh_button, view.search, view.folder_caption):
            self.assertTrue(control.isVisible() and view.rect().contains(control.geometry()), control.objectName())
        self.assertIn(str(folder), view.folder_caption.toolTip())
