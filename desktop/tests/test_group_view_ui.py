"""Exercise group View and Read privileges through the actual desktop controls."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QSettings, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from flowpilot_desktop.app import WorkspaceWindow
from flowpilot_desktop.collaboration.accounts import Account
from flowpilot_desktop.core import JsonWorkspaceRepository, WorkspaceError
from flowpilot_desktop.workspace_package import export_package
from tests.test_core import perform, seed_data


class GroupViewUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.repo = JsonWorkspaceRepository(self.root / "home.json", None)
        snapshot = perform(seed_data(), "addComment", id="first", body="Review milestone")
        snapshot["items"][0]["documentLinks"] = [{"name": "report.pdf", "path": str(self.root / "report.pdf")}]
        self.repo.data_path.write_text(json.dumps(snapshot), encoding="utf-8")
        self.settings = QSettings(str(self.root / "prefs.ini"), QSettings.Format.IniFormat)

    def window(self, role="view"):
        # A plain repository deliberately allows every write. The UI must enforce the
        # supplied role even if an embedding adapter does not enforce its own policy.
        self.repo.account = Account("member", role)
        host = SimpleNamespace(library=None, create_workspace=lambda: None, make_active=lambda p: None,
                               workspace_choices=lambda: (), activate_import=lambda *args: None,
                               _can_leave=lambda: True)
        window = WorkspaceWindow(self.repo, settings=self.settings, workspace_actions=host)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        window.show()
        self.app.processEvents()
        return window

    def test_view_cannot_restore_document_browser_or_open_files_from_item_details(self):
        self.settings.setValue("desktopPreferences", json.dumps({"projectId": "first", "view": "documents"}))
        window = self.window()
        self.assertEqual(window.project_id, "first")
        self.assertIs(window.views.currentWidget(), window.views.list_view)
        self.assertNotIn("documents", window.workspace_menu._views)
        self.assertIsNone(window.attachments)
        window._choose_view("documents")
        self.assertIs(window.views.currentWidget(), window.views.list_view)
        observed = []

        def inspect():
            dialog = self.app.activeModalWidget()
            history = dialog.notes.history
            observed.append((dialog.attachments, dialog.fields.isEnabled(), history.can_copy, history.count()))
            dialog.reject()

        QTimer.singleShot(0, inspect)
        window.open_item("first")
        self.assertEqual(len(observed), 1)
        self.assertEqual(observed[0][:3], (None, False, False))
        self.assertGreater(observed[0][3], 0)

    def test_account_badge_distinguishes_view_from_read_and_write(self):
        for role, caption in (("view", "View only"), ("viewer", "Viewer (Read)"),
                              ("editor", "Editor (Write)"), ("admin", "Admin")):
            with self.subTest(role=role):
                window = self.window(role)
                self.assertIn(caption, window.connection_badge.text())
                window.close()

    def test_view_can_browse_notes_but_cannot_export_or_copy_them_after_refresh(self):
        window = self.window()
        window.open_project("first")
        window._choose_view("progress")
        panel = window.views.progress_view
        window.reload()
        self.assertTrue(panel.history.isVisible())
        self.assertTrue(panel.history.findItems("Review milestone", Qt.MatchFlag.MatchExactly))
        self.assertFalse(panel.export_button.isEnabled())
        self.assertFalse(panel.send_button.isVisible())
        self.assertFalse(panel.composer.isVisible())
        panel.history.selectAll()
        with patch.object(QApplication, "clipboard") as clipboard:
            panel.history.copy_as_text()
            QTest.keyClick(panel.history, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
            clipboard.assert_not_called()
        self.assertFalse(panel.toolbar._copy.isEnabled())
        self.assertFalse(window.workspace_menu._export.isEnabled())

    def test_direct_commands_cannot_write_or_start_exports(self):
        window = self.window()
        window.open_project("first")
        self.assertIn("View only", window._run_command('rename FP-1 "Unexpected edit"'))
        with patch.object(QFileDialog, "getSaveFileName", return_value=("", "")) as picker:
            window.export_configuration()
            window._transfer.export_workspace()
            window._export_progress()
            picker.assert_not_called()
        with self.assertRaises(WorkspaceError) as denied:
            window.dispatch({"type": "addComment", "id": "first", "body": "Unexpected write"})
        self.assertEqual(denied.exception.status, 403)
        self.assertEqual(self.repo.read()["revision"], 0)

    def test_view_cannot_export_directly_even_without_any_attachments(self):
        self.repo.account = Account("member", "view")
        destination = self.root / "archive.flowpilot"
        with self.assertRaises(WorkspaceError) as denied:
            export_package(destination, self.repo, {})
        self.assertEqual(denied.exception.status, 403)
        self.assertFalse(destination.exists())

    def test_manual_reload_immediately_clears_a_revoked_session(self):
        window = self.window("viewer")
        window.notifications = Mock()
        window.open_project("first")
        window._choose_view("progress")
        with patch.object(self.repo, "read", side_effect=WorkspaceError("Grant changed", status=401)), \
                patch.object(QMessageBox, "warning"):
            window.reload()
        self.assertTrue(window.signed_out_page.isVisible())
        window.notifications.stop.assert_called_once_with()
        self.assertFalse(window.workspace_menu._export.isEnabled())
        self.assertFalse(window.views.progress_view.export_button.isEnabled())
        self.assertIn("Sign in again", window._run_command("help"))

    def test_group_alias_reassignment_cannot_expose_a_previous_members_recipients(self):
        def signed_in(username, key):
            self.repo.account = SimpleNamespace(username=username, role="editor", is_group_alias=True)
            window = WorkspaceWindow(self.repo, settings=self.settings, document_account=key)
            self.addCleanup(window.deleteLater)
            self.addCleanup(window.close)
            return window.mailing_list

        signed_in("sam", "one").add("project@example.org")
        self.assertEqual(signed_in("sam", "two").addresses(), [])
        self.assertEqual(signed_in("sam.2", "one").addresses(), ["project@example.org"])

    def test_revocation_while_choosing_a_pdf_destination_prevents_export(self):
        window = self.window("viewer")
        window.open_project("first")
        destination = self.root / "report.pdf"

        def choose(*_args):
            window._accept_sync(None, WorkspaceError("Grant changed", status=401))
            return str(destination), ""

        with patch.object(QFileDialog, "getSaveFileName", side_effect=choose), patch.object(QMessageBox, "warning"):
            window._export_progress()
        self.assertFalse(destination.exists())

    def test_read_retains_file_and_report_access_until_revoked(self):
        window = self.window("viewer")
        window.open_project("first")
        window._choose_view("documents")
        self.assertTrue(window.views.documents_view.isVisible())
        window._choose_view("progress")
        panel = window.views.progress_view
        self.assertTrue(panel.export_button.isEnabled())
        panel.history.selectAll()
        self.assertTrue(panel.toolbar._copy.isEnabled())
        self.assertTrue(window.workspace_menu._export.isEnabled())
        destination = self.root / "report.json"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(destination), "")):
            window._transfer.export_workspace()
        self.assertTrue(destination.exists())
        window._accept_sync(None, WorkspaceError("Sign in again", status=401))
        self.assertFalse(window.workspace_menu._export.isEnabled())
        self.assertFalse(panel.export_button.isEnabled())
        with patch.object(QFileDialog, "getSaveFileName", return_value=("", "")) as picker:
            window._transfer.export_workspace()
            window._export_progress()
            picker.assert_not_called()
