import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic
from unittest.mock import patch

from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from flowpilot_desktop.attachments.store import AttachmentStore, attachment_root
from flowpilot_desktop.attachments.widget import AttachmentPanel
from flowpilot_desktop.core.errors import WorkspaceError


class AttachmentStoreTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = attachment_root(Path(folder.name) / "team.json")
        self.snapshot = {"items": [{"id": "project"}, {"id": "../item", "parentId": "project"}]}
        self.store = AttachmentStore(self.root, lambda: self.snapshot, max_bytes=8)

    def test_same_filename_has_independent_records_and_survives_item_move(self):
        first = self.store.add("../item", "élévation.pdf", b"first")
        second = self.store.add("../item", "élévation.pdf", b"second")
        self.snapshot["items"][1].update(parentId=None, title="Moved and renamed")

        reopened = AttachmentStore(self.root, lambda: self.snapshot)
        self.assertEqual({item["id"] for item in reopened.list("../item")}, {first["id"], second["id"]})
        self.assertEqual(reopened.download("../item", first["id"]), (first, b"first"))
        self.assertEqual(reopened.download("../item", second["id"]), (second, b"second"))
        self.assertEqual(first["size"], 5)
        self.assertTrue(first["createdAt"].endswith("+00:00"))
        self.assertEqual(reopened.list("project"), [])
        self.assertEqual(self.root.name, "team.json.attachments")

    def test_only_live_items_can_access_attachment_records(self):
        attached = self.store.add("project", "drawing.dxf", b"draft")
        with self.assertRaises(WorkspaceError) as wrong_item:
            self.store.download("../item", attached["id"])
        self.assertEqual(wrong_item.exception.status, 404)

        self.snapshot["items"] = []
        for method, arguments in (
            (self.store.list, ("project",)),
            (self.store.add, ("project", "ghost.pdf", b"x")),
            (self.store.download, ("project", attached["id"])),
            (self.store.rename, ("project", attached["id"], "moved.dxf")),
            (self.store.remove, ("project", attached["id"])),
        ):
            with self.subTest(method=method.__name__), self.assertRaises(WorkspaceError) as deleted:
                method(*arguments)
            self.assertEqual(deleted.exception.status, 404)

        self.snapshot["items"] = [{"id": "project"}]
        self.assertEqual(self.store.download("project", attached["id"])[1], b"draft")
        self.store.remove("project", attached["id"])
        self.assertEqual(self.store.list("project"), [])
        with self.assertRaises(WorkspaceError):
            self.store.download("project", attached["id"])

    def test_rename_changes_only_the_selected_display_name_and_survives_reopen(self):
        original = self.store.add("project", "draft.pdf", b"plan")
        other = self.store.add("project", "draft.pdf", b"other")
        new_name = "Élévation 房.pdf"
        renamed = self.store.rename("project", original["id"], new_name)
        self.assertEqual(renamed, {**original, "name": new_name})
        reopened = AttachmentStore(self.root, lambda: self.snapshot)
        self.assertEqual(reopened.download("project", original["id"]), (renamed, b"plan"))
        self.assertEqual(reopened.download("project", other["id"]), (other, b"other"))

    def test_rename_validates_name_item_and_handle_and_leaves_previous_record_on_failure(self):
        original = self.store.add("project", "draft.pdf", b"plan")
        file_id = original["id"]
        for name in (None, "", "../name", "CON.pdf", "D:plan.pdf", "x" * 256):
            with self.subTest(name=name), self.assertRaises(WorkspaceError):
                self.store.rename("project", file_id, name)
        with self.assertRaises(WorkspaceError):
            self.store.rename("project", "../item", "test.pdf")
        with self.assertRaises(WorkspaceError) as wrong_item:
            self.store.rename("../item", file_id, "test.pdf")
        self.assertEqual(wrong_item.exception.status, 404)
        with patch("flowpilot_desktop.attachments.store.write_json_atomically", side_effect=OSError("disk full")):
            with self.assertRaises(WorkspaceError) as failed:
                self.store.rename("project", file_id, "test.pdf")
        self.assertEqual(failed.exception.code, "attachment_storage_error")
        self.assertEqual(self.store.download("project", file_id), (original, b"plan"))

    def test_rejects_unsafe_names_oversize_files_and_forged_attachment_ids(self):
        for name in ("../drawing.pdf", "draft\\diagram.pdf", "c:server.txt", "NUL.txt", "drawing.pdf.", "a\x00.pdf"):
            with self.subTest(name=name), self.assertRaises(WorkspaceError):
                self.store.add("project", name, b"x")
        with self.assertRaises(WorkspaceError) as oversize:
            self.store.add("project", "diagram.pdf", b"123456789")
        self.assertEqual(oversize.exception.status, 413)
        self.assertEqual(self.store.list("project"), [])
        with self.assertRaises(WorkspaceError):
            self.store.download("project", "../secret.txt")

    def test_failed_upload_cannot_publish_partial_content(self):
        with patch("flowpilot_desktop.attachments.store.write_json_atomically", side_effect=OSError("disk full")):
            with self.assertRaises(WorkspaceError) as failed:
                self.store.add("project", "drawing.dxf", b"x")
        self.assertEqual(failed.exception.code, "attachment_storage_error")
        self.assertEqual(self.store.list("project"), [])
        self.assertEqual([path for path in self.root.rglob("*") if path.is_file()], [])

    def test_parallel_additions_do_not_overwrite_each_other(self):
        with ThreadPoolExecutor(max_workers=4) as executor:
            records = list(executor.map(lambda index: self.store.add("project", "same.xlsx", bytes([index])), range(12)))
        reopened = AttachmentStore(self.root, lambda: self.snapshot)
        self.assertEqual(len(reopened.list("project")), 12)
        for index, record in enumerate(records):
            self.assertEqual(reopened.download("project", record["id"])[1], bytes([index]))


class AttachmentPanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def test_viewer_can_see_and_save_attachments_when_navigating_items(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            store = AttachmentStore(root / "attachments", lambda: {"items": [{"id": "first"}, {"id": "second"}]})
            store.add("first", "drawing.dxf", b"sample drawing")
            panel = AttachmentPanel(store, can_edit=False)
            self.addCleanup(panel.deleteLater)
            panel.set_item("first")
            panel.show()
            self._wait_until(lambda: panel.table.rowCount() == 1)
            panel.table.selectRow(0)
            self.assertEqual(panel.table.item(0, 0).text(), "drawing.dxf")
            self.assertFalse(panel.add_button.isEnabled())
            self.assertFalse(panel.remove_button.isEnabled())
            self.assertTrue(panel.save_button.isEnabled())

            destination = root / "copy.dxf"
            with patch("flowpilot_desktop.attachments.widget.QFileDialog.getSaveFileName", return_value=(str(destination), "")):
                panel.save_button.click()
                self._wait_until(destination.exists)
            self.assertEqual(destination.read_bytes(), b"sample drawing")

            panel.set_item("second")
            self._wait_until(lambda: panel.status.text() == "No attachments.")
            self.assertEqual(panel.table.rowCount(), 0)
            self.assertFalse(panel.save_button.isEnabled())
            panel.close()

    def test_editor_uploads_files_and_removes_a_selected_attachment(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            store = AttachmentStore(root / "attachments", lambda: {"items": [{"id": "item"}]}, max_bytes=16)
            panel = AttachmentPanel(store, protected_paths=(root / "workspace.json",))
            self.addCleanup(panel.deleteLater)
            self.addCleanup(panel.close)
            item_changes = []
            panel.changed.connect(item_changes.append)
            panel.set_item("item")
            panel.show()
            self._wait_until(panel.add_button.isEnabled)
            accepted, oversize = root / "plan.pdf", root / "heavy.xlsx"
            accepted.write_bytes(b"plan")
            oversize.write_bytes(b"0" * 17)

            def choose_files(*_):
                panel._auto_refresh()
                return [str(accepted), str(oversize)], ""

            with patch("flowpilot_desktop.attachments.widget.QFileDialog.getOpenFileNames", side_effect=choose_files):
                panel.add_button.click()
                self._wait_until(lambda: panel.table.rowCount() == 1)
            self.assertEqual(item_changes, ["item"])
            self.assertIn("heavy.xlsx", panel.status.text())
            panel.table.selectRow(0)

            workspace = root / "workspace.json"
            workspace.write_bytes(b"original")
            with patch("flowpilot_desktop.attachments.widget.QFileDialog.getSaveFileName", return_value=(str(workspace), "")):
                panel.save_button.click()
            self.assertEqual(workspace.read_bytes(), b"original")

            def confirm():
                dialog = self.app.activeModalWidget()
                panel._auto_refresh()
                next(button for button in dialog.buttons() if button.text() == "Remove attachment").click()

            QTimer.singleShot(0, confirm)
            panel.remove_button.click()
            self._wait_until(lambda: panel.table.rowCount() == 0)
            self.assertEqual(item_changes, ["item", "item"])
            self.assertEqual(store.list("item"), [])

    def _wait_until(self, probe):
        deadline = monotonic() + 3
        while not probe() and monotonic() < deadline:
            QTest.qWait(10)
        self.assertTrue(probe())
