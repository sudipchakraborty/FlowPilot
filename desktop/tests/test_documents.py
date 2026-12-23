"""! Exercise project shortcuts and older stored documents in an isolated workspace."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from threading import Event
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QMimeData, QPoint, QSettings, QTimer, Qt, QUrl
from PySide6.QtGui import QContextMenuEvent, QDesktopServices, QDragEnterEvent, QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMenu, QMessageBox

from flowpilot_desktop.app import WorkspaceWindow
from flowpilot_desktop.attachments.store import AttachmentStore, attachment_root
from flowpilot_desktop.core import JsonWorkspaceRepository
from flowpilot_desktop.editor import ItemDialog
from tests.test_core import seed_data


class DocumentsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = JsonWorkspaceRepository(self.folder / "fixture.json", None)
        self.repo.data_path.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.store = AttachmentStore(attachment_root(self.repo.data_path), self.repo.read)
        self.launch = self.enterContext(patch.object(QDesktopServices, "openUrl", return_value=True))

    def window(self):
        settings = QSettings(str(self.folder / "view.ini"), QSettings.Format.IniFormat)
        window = WorkspaceWindow(self.repo, settings=settings)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        window.show()
        self.app.processEvents()
        return window

    def wait_ready(self, panel):
        """! Wait through both the asynchronous file operation and any subsequent list refresh."""
        self.app.processEvents()
        deadline = monotonic() + 5
        while not panel.refresh_button.isEnabled() and monotonic() < deadline:
            QTest.qWait(10)
        self.assertTrue(panel.refresh_button.isEnabled(), panel.status.text())

    def open_view(self, window, project="first"):
        window.open_project(project)
        view = window.views.documents_view
        window.views.setCurrentWidget(view)
        self.wait_ready(view)
        return view

    @staticmethod
    def names(panel):
        return [panel.table.item(row, 0).text() for row in range(panel.table.rowCount())
                if not panel.table.isRowHidden(row)]

    def links(self, item="first"):
        """! Read persisted shortcuts independently of the displayed rows."""
        saved = next(record for record in self.repo.read()["items"] if record["id"] == item)
        return saved.get("documentLinks", [])

    def choose(self, panel, *files):
        """! Supply the list returned by Select All in the native multi-file picker."""
        with patch.object(QFileDialog, "getOpenFileNames", return_value=(list(map(str, files)), "")) as picker:
            panel.add_button.click()
            self.wait_ready(panel)
            picker.assert_called_once()

    def rename(self, view, name):
        def respond():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, QInputDialog):
                initial_names.append(dialog.textValue())
                dialog.setTextValue(name)
                dialog.accept()
            elif dialog:
                dialog.reject()

        initial_names = []
        QTimer.singleShot(0, view, respond)
        view.rename_button.click()
        self.wait_ready(view)
        self.assertEqual(len(initial_names), 1)
        return initial_names[0]

    def remove(self, view, allow, menu=None):
        def respond():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, QMessageBox):
                prompts.append((dialog.text(), dialog.standardButton(dialog.defaultButton())))
                if allow:
                    for button in dialog.buttons():
                        if dialog.buttonRole(button) == QMessageBox.ButtonRole.DestructiveRole:
                            button.click()
                            return
                dialog.defaultButton().click()
            elif dialog:
                dialog.reject()

        prompts = []
        QTimer.singleShot(0, view, respond)
        if menu is None:
            view.remove_button.click()
        else:
            action = next(a for a in menu.actions() if a.text() == "Remove")
            self.assertTrue(action.isEnabled())
            QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
        self.wait_ready(view)
        self.assertEqual(len(prompts), 1)
        question, default = prompts[0]
        self.assertEqual(default, QMessageBox.StandardButton.Cancel)
        return question

    def document_menu(self, view, row):
        """! Simulate right-click and the context event normally supplied by Windows."""
        viewport = view.table.viewport()
        point = view.table.visualItemRect(view.table.item(row, 0)).center()
        QTest.mouseClick(viewport, Qt.MouseButton.RightButton, pos=point)
        if self.app.activePopupWidget() is None:
            event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, viewport.mapToGlobal(point))
            self.app.sendEvent(viewport, event)
        return self.app.activePopupWidget()

    @staticmethod
    def selected_names(view):
        return sorted(index.data() for index in view.table.selectionModel().selectedRows())

    def test_drag_and_ctrl_click_filenames_select_rows_without_launching_a_shortcut(self):
        files = [self.folder / f"Plan-{i}.pdf" for i in range(4)]
        for path in files:
            path.touch()
        view = self.open_view(self.window())
        self.choose(view, *files)
        table = view.table
        points = [table.visualItemRect(table.item(i, 0)).center() for i in range(4)]
        QTest.mousePress(table.viewport(), Qt.MouseButton.LeftButton, pos=points[0])
        QTest.mouseMove(table.viewport(), points[2])
        QTest.mouseRelease(table.viewport(), Qt.MouseButton.LeftButton, pos=points[2])
        self.wait_ready(view)
        self.assertEqual(self.selected_names(view), [path.name for path in files[:3]])
        for control in (view.open_button, view.rename_button, view.save_button, view.relink_button):
            self.assertFalse(control.isEnabled())
        self.assertTrue(view.remove_button.isEnabled())
        menu = self.document_menu(view, 1)
        self.assertIsInstance(menu, QMenu)
        self.assertEqual(self.selected_names(view), [path.name for path in files[:3]])
        self.assertTrue({"Remove", "Sync with folder"} <= {a.text() for a in menu.actions() if a.isEnabled()})
        menu.close()
        for i in (1, 2, 3):
            QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, points[i])
            self.wait_ready(view)
        self.assertEqual(self.selected_names(view), [files[0].name, files[3].name])
        self.launch.assert_not_called()

    def test_drag_across_the_empty_space_below_documents_selects_through_the_last_file(self):
        view = self.open_view(self.window())
        files = [self.folder / name for name in ("A.pdf", "B.pdf", "C.pdf")]
        self.choose(view, *files)
        table = view.table
        first = table.visualItemRect(table.item(0, 0)).center()
        blank = QPoint(first.x(), table.viewport().height() - 10)
        self.assertEqual(table.rowAt(blank.y()), -1)
        for start, end in ((first, blank), (blank, first)):
            table.clearSelection()
            QTest.mousePress(table.viewport(), Qt.MouseButton.LeftButton, pos=start)
            QTest.mouseMove(table.viewport(), end)
            QTest.mouseRelease(table.viewport(), Qt.MouseButton.LeftButton, pos=end)
            self.assertEqual(self.selected_names(view), ["A.pdf", "B.pdf", "C.pdf"])
        self.launch.assert_not_called()

    def test_ctrl_a_and_menu_remove_only_visible_shortcuts_and_stored_copies_after_confirmation(self):
        self.store.add("first", "Review-copy.pdf", b"remove")
        keep = self.store.add("first", "Other-copy.pdf", b"stay")
        files = [self.folder / name for name in ("Review-A.pdf", "Other.pdf", "Review-B.pdf")]
        for path in files:
            path.write_bytes(b"original")
        view = self.open_view(self.window())
        self.choose(view, *files)
        view.table.setFocus()
        QTest.keyClick(view.table, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(len(self.selected_names(view)), 5)
        view.search.setText("Review-")
        QTest.keyClick(view.table, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        expected = ["Review-A.pdf", "Review-B.pdf", "Review-copy.pdf"]
        self.assertEqual(self.selected_names(view), expected)
        for allow in (False, True):
            menu = self.document_menu(view, 2)
            self.assertIsInstance(menu, QMenu)
            self.assertEqual(self.selected_names(view), expected)
            question = self.remove(view, allow, menu)
            self.assertIn("shortcut", question.lower())
            self.assertIn("stored", question.lower())
            if not allow:
                self.assertEqual(len(self.links()), 3)
                self.assertEqual(len(self.store.list("first")), 2)
        view.search.clear()
        self.assertEqual(self.links(), [{"name": files[1].name, "path": str(files[1])}])
        self.assertEqual(self.store.list("first"), [keep])
        self.assertCountEqual(self.names(view), ["Other.pdf", "Other-copy.pdf"])
        self.assertEqual([path.read_bytes() for path in files], [b"original"] * 3)
        self.launch.assert_not_called()

    def test_refresh_keeps_selected_ids_and_change_during_confirmation_cancels_removal(self):
        self.store.add("first", "Stored.txt", b"stay")
        view = self.open_view(self.window())
        self.choose(view, self.folder / "Linked.txt")
        view.table.selectAll()
        self.store.add("first", "Incoming.txt", b"new")
        view.refresh()
        self.wait_ready(view)
        self.assertEqual(self.selected_names(view), ["Linked.txt", "Stored.txt"])

        def change_selection(*_):
            view.table.selectAll()
            return True

        with patch.object(view, "_ask_remove", side_effect=change_selection):
            view.remove_button.click()
        self.wait_ready(view)
        self.assertIn("selection changed", view.status.text())
        self.assertEqual(len(self.links()), 1)
        self.assertEqual(len(self.store.list("first")), 2)

    def test_failed_batch_stops_at_first_error_and_refreshes_remaining_copies(self):
        for name in ("A.txt", "B.txt", "C.txt"):
            self.store.add("first", name, b"stored")
        view = self.open_view(self.window())
        view.table.selectAll()
        original_remove = view._service.remove
        calls = []

        def fail_second(item_id, record_id):
            calls.append(record_id)
            if len(calls) == 2:
                raise OSError("Drive unavailable")
            original_remove(item_id, record_id)

        with patch.object(view._service, "remove", side_effect=fail_second):
            self.remove(view, True)
        self.assertIn("Removed 1 of 3 documents. Drive unavailable", view.status.text())
        self.assertEqual(len(calls), 2)
        remaining = self.store.list("first")
        self.assertEqual(len(remaining), 2)
        self.assertCountEqual(self.names(view), [record["name"] for record in remaining])

    def test_viewer_cannot_remove_or_sync_a_document_selection(self):
        self.repo.account = SimpleNamespace(role="viewer", username="guest")
        self.store.add("first", "A.txt", b"first")
        self.store.add("first", "B.txt", b"second")
        view = self.open_view(self.window())
        view.table.setFocus()
        QTest.keyClick(view.table, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.selected_names(view), ["A.txt", "B.txt"])
        menu = self.document_menu(view, 0)
        if menu is not None:
            self.assertFalse({"Remove", "Sync with folder"} & {a.text() for a in menu.actions() if a.isEnabled()})
            menu.close()
        self.assertFalse(view.remove_button.isEnabled())
        QTest.keyClick(view.table, Qt.Key.Key_Delete)
        self.wait_ready(view)
        self.assertEqual(len(self.store.list("first")), 2)

    def test_project_only_tab_follows_pending_and_view_menu_selection_restores(self):
        window = self.window()
        views = window.views
        index = views.indexOf(views.pending_view) + 1
        self.assertEqual(views.tabText(index), "Documents")
        self.assertIs(views.widget(index), views.documents_view)
        action = window.workspace_menu._views["documents"]
        self.assertEqual(action.text(), "Documents")
        for navigate in (window.open_home, window.open_projects):
            navigate()
            self.assertFalse(views.isTabVisible(index))
            self.assertFalse(action.isVisible())
        tree = window.projects_view.project_list
        tree.setCurrentItem(tree.topLevelItem(0))
        QTest.keyClick(tree, Qt.Key.Key_Return)
        self.assertEqual(window.project_id, "first")
        self.assertTrue(views.isTabVisible(index))
        self.assertTrue(action.isVisible())
        action.trigger()
        self.wait_ready(views.documents_view)
        self.assertIs(views.currentWidget(), views.documents_view)
        self.assertTrue(action.isChecked())
        self.assertFalse(window.filters.isVisible() or window.summary.isVisible())
        window.close()

        restored = self.window()
        self.assertEqual(restored.project_id, "first")
        self.assertIs(restored.views.currentWidget(), restored.views.documents_view)
        self.wait_ready(restored.views.documents_view)
        self.assertTrue(restored.workspace_menu._views["documents"].isChecked())
        restored.dispatch({"type": "deleteItem", "id": "first"})
        self.assertIs(restored.views.currentWidget(), restored.views.list_view)
        self.assertFalse(restored.views.isTabVisible(index))
        self.assertFalse(restored.workspace_menu._views["documents"].isVisible())

    def test_project_files_share_item_attachments_and_exclude_other_projects_and_children(self):
        self.store.add("first", "plan.pdf", b"draft")
        self.store.add("epic", "child.txt", b"child")
        self.store.add("second", "other.pdf", b"other")
        window = self.window()
        view = self.open_view(window)
        self.assertEqual(self.names(view), ["plan.pdf"])
        view.search.setText("plan")
        view.table.selectRow(0)
        self.open_view(window, "second")
        self.assertFalse(view.search.text())
        self.assertEqual(self.names(view), ["other.pdf"])
        self.assertFalse(view.remove_button.isEnabled())
        self.open_view(window)
        dialog = ItemDialog(window.snapshot, window._dialog_dispatch(), item_id="first",
                            attachment_service=window.attachments)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        dialog.tabs.setCurrentWidget(dialog.attachments)
        dialog.show()
        self.wait_ready(dialog.attachments)
        self.assertEqual(self.names(dialog.attachments), ["plan.pdf"])
        extra = self.folder / "from details.txt"
        extra.write_bytes(b"details")
        self.choose(dialog.attachments, extra)
        self.assertEqual(self.links(), [{"name": extra.name, "path": str(extra)}])
        self.assertEqual([row["name"] for row in self.store.list("first")], ["plan.pdf"])
        dialog._navigate("epic")
        dialog.tabs.setCurrentWidget(dialog.attachments)
        self.wait_ready(dialog.attachments)
        self.assertEqual(self.names(dialog.attachments), ["child.txt"])
        self.choose(dialog.attachments, extra)
        self.assertCountEqual(self.names(dialog.attachments), ["child.txt", extra.name])
        child = next(row for row in self.store.list("epic") if row["name"] == extra.name)
        self.assertEqual(self.store.download("epic", child["id"])[1], b"details")
        self.assertEqual(self.links("epic"), [])
        dialog._navigate("first")
        dialog.tabs.setCurrentWidget(dialog.attachments)
        self.wait_ready(dialog.attachments)
        self.assertCountEqual(self.names(dialog.attachments), ["plan.pdf", extra.name])
        dialog.close()
        view.refresh_button.click()
        self.wait_ready(view)
        self.assertCountEqual(self.names(view), ["plan.pdf", extra.name])

    def test_select_all_links_oversize_video_without_reading_and_deduplicates_by_path_after_reopen(self):
        window = self.window()
        view = self.open_view(window)
        self.assertTrue(view.empty.isVisible())
        self.assertTrue(view.acceptDrops())
        folder = self.folder / "Project 文件"
        folder.mkdir()
        video = folder / "Review #1.mp4"
        with video.open("wb") as stream:
            stream.truncate(26 * 1024 * 1024)
        memo = folder / "Memo.txt"
        memo.write_bytes(b"Private memo contents")
        other = self.folder / video.name
        other.write_bytes(b"A different video")
        files = [video, memo, other]
        original_open = Path.open
        accesses = []

        def guard(path, *args, **kwargs):
            if path in files:
                accesses.append(path)
                raise PermissionError("File contents are unavailable.")
            return original_open(path, *args, **kwargs)

        view.search.setText("absent")
        with patch.object(Path, "open", guard):
            self.choose(view, *files, video)
            revision = self.repo.read()["revision"]
            self.choose(view, *files)
            self.assertEqual(self.repo.read()["revision"], revision)
        self.assertEqual(accesses, [])
        self.launch.assert_not_called()
        self.assertFalse(self.store.root.exists())
        self.assertCountEqual(self.links(), [{"name": path.name, "path": str(path)} for path in files])
        self.assertEqual(view.search.text(), "")
        self.assertCountEqual(self.names(view), [p.name for p in files])
        self.assertCountEqual([view.table.item(row, 1).text() for row in range(3)], [str(path) for path in files])
        view.search.setText(folder.name)
        self.assertCountEqual(self.names(view), [video.name, memo.name])
        view.search.setText("MEMO")
        self.assertEqual(self.names(view), ["Memo.txt"])
        view.table.selectRow(view.table.findItems("Memo.txt", Qt.MatchFlag.MatchExactly)[0].row())
        self.assertTrue(view.open_button.isEnabled())
        self.assertFalse(view.save_button.isVisible() and view.save_button.isEnabled())
        view.search.setText("missing")
        self.assertEqual(self.names(view), [])
        self.assertTrue(view.empty.isVisible())
        self.assertFalse(view.table.selectedItems())
        for command in (view.save_button, view.open_button, view.relink_button, view.rename_button, view.remove_button):
            self.assertFalse(command.isEnabled())
        window.close()
        reopened = self.window()
        view = reopened.views.documents_view
        self.wait_ready(view)
        self.assertCountEqual(self.names(view), [path.name for path in files])
        self.assertEqual(self.names(self.open_view(reopened, "second")), [])
        self.assertEqual(self.links("second"), [])

    def test_filename_click_enter_and_viewer_open_the_original_without_copying(self):
        source = self.folder / "Résumé #1.mp4"
        source.write_bytes(b"clip")
        window = self.window()
        view = self.open_view(window)
        self.choose(view, source)
        name = view.table.visualItemRect(view.table.item(0, 0)).center()
        QTest.mouseClick(view.table.viewport(), Qt.MouseButton.LeftButton, pos=name)
        self.wait_ready(view)
        url = QUrl.fromLocalFile(str(source))
        self.launch.assert_called_once_with(url)
        self.launch.reset_mock()
        QTest.qWait(QApplication.doubleClickInterval() + 20)
        QTest.keyClick(view.table, Qt.Key.Key_Return)
        self.wait_ready(view)
        self.launch.assert_called_once_with(url)
        window.close()

        self.repo.account = SimpleNamespace(role="viewer", username="guest")
        view = self.open_view(self.window())
        view.table.selectRow(0)
        self.assertFalse(view.acceptDrops())
        for command in (view.add_button, view.relink_button, view.rename_button, view.remove_button):
            self.assertFalse(command.isVisible() or command.isEnabled())
        self.launch.reset_mock()
        view.open_button.click()
        self.wait_ready(view)
        self.launch.assert_called_once_with(url)
        self.assertFalse(self.store.root.exists())

    def test_shortcut_rename_relink_and_removal_preserve_original_files(self):
        original = self.folder / "meeting.mp4"
        original.write_bytes(b"video")
        view = self.open_view(self.window())
        self.choose(view, original)
        view.table.selectRow(0)
        label = "Review.mp4"
        self.assertEqual(self.rename(view, label), original.name)
        self.assertEqual(self.links(), [{"name": label, "path": str(original)}])
        self.assertEqual(original.read_bytes(), b"video")
        self.assertFalse((self.folder / label).exists())
        replacement = self.folder / "Moved.mp4"
        original.rename(replacement)
        view.table.selectRow(0)
        view.open_button.click()
        self.wait_ready(view)
        self.launch.assert_not_called()
        self.assertIn("relink", view.status.text().casefold())
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(replacement), "")):
            view.relink_button.click()
            self.wait_ready(view)
        self.assertEqual(self.links(), [{"name": label, "path": str(replacement)}])
        view.table.selectRow(0)
        view.open_button.click()
        self.wait_ready(view)
        self.launch.assert_called_once_with(QUrl.fromLocalFile(str(replacement)))
        self.assertIn(label, self.remove(view, False))
        self.assertEqual(self.names(view), [label])
        self.assertIn(label, self.remove(view, True))
        self.assertEqual(self.links(), [])
        self.assertEqual(self.names(view), [])
        self.assertEqual(replacement.read_bytes(), b"video")
        self.assertFalse(self.store.root.exists())

    def test_display_label_cannot_make_an_executable_target_open_as_a_document(self):
        source = self.folder / "tool.exe"
        source.write_bytes(b"inert test data")
        window = self.window()
        window.dispatch({"type": "addDocumentLinks", "id": "first",
                         "links": [{"name": "Report.pdf", "path": str(source)}]})
        view = self.open_view(window)
        self.assertEqual(self.names(view), ["Report.pdf"])
        name = view.table.visualItemRect(view.table.item(0, 0)).center()
        QTest.mouseClick(view.table.viewport(), Qt.MouseButton.LeftButton, pos=name)
        self.wait_ready(view)
        view.open_button.click()
        self.wait_ready(view)
        self.launch.assert_not_called()

    def test_rename_rejects_unsafe_name_then_preserves_identity_and_delete_requires_confirmation(self):
        original = self.store.add("first", "draft.txt", b"plan")
        view = self.open_view(self.window())
        view.table.selectRow(0)
        self.assertEqual(self.rename(view, "../bad.txt"), "draft.txt")
        self.assertIn("valid filename", view.status.text())
        self.assertEqual(self.store.list("first"), [original])
        self.assertEqual(self.rename(view, "Approved.txt"), "draft.txt")
        self.assertEqual(self.names(view), ["Approved.txt"])
        updated = {**original, "name": "Approved.txt"}
        self.assertEqual(self.store.download("first", original["id"]), (updated, b"plan"))
        self.assertTrue(view.remove_button.isEnabled())
        self.assertIn("Approved.txt", self.remove(view, False))
        self.assertEqual(self.store.list("first"), [updated])
        self.assertIn("Approved.txt", self.remove(view, True))
        self.assertFalse(self.store.list("first"))
        self.assertEqual(self.names(view), [])

    def test_viewer_previews_by_button_and_double_click_and_cannot_overwrite_workspace(self):
        self.repo.account = SimpleNamespace(role="viewer", username="guest")
        self.store.add("first", "Readme.txt", b"info")
        view = self.open_view(self.window())
        view.table.selectRow(0)
        for command in (view.add_button, view.rename_button, view.remove_button):
            self.assertFalse(command.isVisible() or command.isEnabled())
        self.assertFalse(view.acceptDrops())
        self.assertTrue(view.open_button.isEnabled() and view.save_button.isEnabled())
        with patch("flowpilot_desktop.attachments.preview.show_preview") as preview:
            view.open_button.click()
            self.wait_ready(view)
            preview.assert_called_once_with(view, "Readme.txt", b"info")
            preview.reset_mock()
            cell = view.table.visualItemRect(view.table.item(0, 0)).center()
            QTest.mouseClick(view.table.viewport(), Qt.MouseButton.LeftButton, pos=cell)
            QTest.mouseDClick(view.table.viewport(), Qt.MouseButton.LeftButton, pos=cell)
            self.wait_ready(view)
            preview.assert_called_once_with(view, "Readme.txt", b"info")
        for target in (self.repo.data_path, self.repo.data_path.with_suffix(".json.lock"),
                       next(self.store.root.rglob("metadata.json"))):
            previous = target.read_bytes()
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
                view.save_button.click()
                self.wait_ready(view)
            self.assertIn("outside", view.status.text())
            self.assertEqual(target.read_bytes(), previous)
        destination = self.folder / "saved.txt"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(destination), "")):
            view.save_button.click()
            self.wait_ready(view)
        self.assertEqual(destination.read_bytes(), b"info")

    def test_drop_links_local_files_and_rejects_remote_urls(self):
        view = self.open_view(self.window())
        local = self.folder / "clip.mp4"
        local.write_bytes(b"clip")
        mime = QMimeData()
        args = (QPoint(10, 10), Qt.DropAction.CopyAction | Qt.DropAction.MoveAction,
                mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        mime.setUrls([QUrl("https://example.test/clip.mp4")])
        event = QDragEnterEvent(*args)
        self.app.sendEvent(view, event)
        self.assertFalse(event.isAccepted())
        mime.setUrls([QUrl.fromLocalFile(str(local))])
        for event_type in (QDragEnterEvent, QDropEvent):
            event = event_type(*args)
            self.app.sendEvent(view, event)
            self.assertTrue(event.isAccepted())
            self.assertEqual(event.dropAction(), Qt.DropAction.CopyAction)
        self.wait_ready(view)
        self.assertEqual(self.names(view), ["clip.mp4"])
        self.assertEqual(local.read_bytes(), b"clip")
        self.assertEqual(self.links(), [{"name": local.name, "path": str(local)}])
        self.assertFalse(self.store.root.exists())

    def test_slow_preview_never_opens_in_another_project(self):
        self.store.add("first", "original.pdf", b"original")
        self.store.add("second", "unknown.bin", b"binary")
        window = self.window()
        view = self.open_view(window)
        view.table.selectRow(0)
        started, release = Event(), Event()

        def delayed_download(item_id, file_id):
            started.set()
            release.wait(5)
            return self.store.download(item_id, file_id)

        with patch.object(window.attachments, "download", side_effect=delayed_download), \
                patch("flowpilot_desktop.attachments.preview.show_preview") as preview:
            view.open_button.click()
            try:
                self.assertTrue(started.wait(3))
                window.open_project("second")
                window.views.setCurrentWidget(view)
            finally:
                release.set()
            self.wait_ready(view)
            preview.assert_not_called()
        self.assertEqual(self.names(view), ["unknown.bin"])
        view.table.selectRow(0)
        self.assertFalse(view.open_button.isEnabled())
        self.assertTrue(view.save_button.isEnabled())
