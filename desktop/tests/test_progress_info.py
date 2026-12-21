"""! Native project navigation, shared notes, export and manual email integration."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QBuffer, QDate, QIODevice, QPoint, QSettings, QTimer, Qt
from PySide6.QtPdf import QPdfDocument
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QTableView, QToolButton

from flowpilot_desktop.app import WorkspaceWindow
from flowpilot_desktop.core import JsonWorkspaceRepository
from flowpilot_desktop.editor import ItemDialog
from flowpilot_desktop.editor.note_delegate import DATE_ROLE
from flowpilot_desktop.editor.notes import note_entries
from flowpilot_desktop.mailing_list import MailingListDialog
from flowpilot_desktop.notifications import NotificationService, NotificationSettingsPane, SmtpSettings
from flowpilot_desktop.progress_report import SendProgressDialog
from tests.test_core import perform, seed_data


class ProgressInfoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = JsonWorkspaceRepository(self.folder / "fixture.json", None)
        seed = perform(seed_data(), "addComment", id="first", body="- [ ] Inspect\n- [x] Cut")
        seed = perform(seed, "addComment", id="epic", body="ChildOnly")
        seed = perform(seed, "addComment", id="second", body="OtherOnly")
        self.repo.data_path.write_text(json.dumps(seed), encoding="utf-8")
        self.mail = NotificationService(self.repo.data_path, self.repo.read, vault=SimpleNamespace(available=False))
        self.relay = SmtpSettings(host="127.0.0.1", security="plain", sender="reports@example.test")
        self.transport = self.enterContext(patch("flowpilot_desktop.progress_mail.send_message"))

    def window(self):
        settings = QSettings(str(self.folder / "view.ini"), QSettings.Format.IniFormat)
        window = WorkspaceWindow(self.repo, settings=settings, notifications=self.mail)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        window.show()
        self.app.processEvents()
        return window

    def open_view(self, window, project="first"):
        window.open_project(project)
        window.views.setCurrentWidget(window.views.progress_view)
        self.app.processEvents()
        return window.views.progress_view

    def test_enter_and_double_click_expose_project_only_tab_and_restore_selection(self):
        window = self.window()
        views = window.views
        index = views.indexOf(views.pert_view) + 1
        self.assertEqual(views.tabText(index), "Progress Info")
        self.assertFalse(views.isTabVisible(index))
        for gesture in ("enter", "double"):
            window.open_projects()
            tree = window.projects_view.project_list
            self.app.processEvents()
            self.assertFalse(views.isTabVisible(index))
            row = tree.topLevelItem(0)
            tree.setCurrentItem(row)
            if gesture == "enter":
                QTest.keyClick(tree, Qt.Key.Key_Return)
            else:
                QTest.mouseDClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=tree.visualItemRect(row).center())
            self.assertEqual(window.project_id, "first")
            self.assertTrue(views.isTabVisible(index))
            bar = views.tabBar()
            QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(index).center())
            self.assertIs(views.currentWidget(), views.progress_view)
            self.assertFalse(window.filters.isVisible())
        window.close()
        reopened = self.window()
        self.assertEqual(reopened.project_id, "first")
        self.assertIs(reopened.views.currentWidget(), reopened.views.progress_view)
        reopened.dispatch({"type": "deleteItem", "id": "first"})
        self.assertFalse(reopened.views.isTabVisible(index))
        self.assertIs(reopened.views.currentWidget(), reopened.views.list_view)

    def test_mixed_notes_share_existing_history_with_item_dialog_in_both_directions(self):
        window = self.window()
        view = self.open_view(window)
        editor = view.composer.editor
        editor.insertPlainText("Complete\n")
        for kind, text in (("Checklist", "Check"), ("Bullets", "Discuss"), ("Numbered", "Print"), ("Text", "End")):
            view.composer.formats[kind].click()
            editor.insertPlainText(text)
            QTest.keyClick(editor, Qt.Key.Key_Return)
        QTest.keyClick(editor, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        expected = "Complete\n- [ ] Check\n- Discuss\n1. Print\nEnd"
        self.assertEqual(self.repo.read()["items"][0]["comments"][-1]["body"], expected)
        self.assertFalse(editor.toPlainText())
        self.assertEqual(view.history.item(2).text(), "Check")
        view.history.setCurrentRow(2)
        QTest.keyClick(view.history, Qt.Key.Key_Space)
        self.app.processEvents()
        self.assertEqual(view.history.currentRow(), 2)
        self.assertEqual(view.history.item(2).checkState(), Qt.CheckState.Checked)
        dialog = ItemDialog(window.snapshot, window._dialog_dispatch(), item_id="first")
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.tabs.tabText(3), "Progress Info")
        self.assertEqual(dialog.comments.item(2).checkState(), Qt.CheckState.Checked)
        dialog.comment.setPlainText("From editor")
        dialog.post_button.click()
        self.assertEqual(view.history.item(1).text(), "From editor")
        dialog._navigate("epic")
        self.assertEqual(dialog.tabs.tabText(3), "Comments")
        self.assertEqual(dialog.comments.item(1).text(), "ChildOnly")

    def test_unsaved_formatted_drafts_stay_with_project_across_reload_and_conflict(self):
        window = self.window()
        view = self.open_view(window)
        editor = view.composer.editor
        view.composer.formats["Checklist"].click()
        editor.insertPlainText("For first")
        QTest.keyClick(editor, Qt.Key.Key_Space, Qt.KeyboardModifier.ControlModifier)
        window.open_projects()
        self.open_view(window, "second")
        self.assertEqual(editor.body(), "")
        editor.setPlainText("For second")
        window.reload()
        self.assertEqual(editor.body(), "For second")
        self.open_view(window)
        self.assertEqual(editor.body(), "- [x] For first")
        self.assertTrue(view.composer.post.isEnabled())
        self.repo.transact(window.snapshot["revision"], lambda s: perform(s, "addComment", id="first", body="Incoming"))
        view.history.setCurrentRow(1)
        QTest.keyClick(view.history, Qt.Key.Key_Space)
        self.app.processEvents()
        self.assertTrue(view.feedback.isVisible())
        self.assertEqual(view.history.item(1).text(), "Incoming")
        self.assertEqual(view.history.item(3).checkState(), Qt.CheckState.Unchecked)
        self.assertEqual(editor.body(), "- [x] For first")
        view.composer.post.click()
        self.assertEqual(self.repo.read()["items"][0]["comments"][-1]["body"], "- [x] For first")
        self.open_view(window, "second")
        self.assertEqual(editor.body(), "For second")

    def test_compact_progress_view_keeps_both_editing_and_history_visible(self):
        window = self.window()
        view = self.open_view(window)
        window.resize(820, 560)
        window.statusBar().showMessage("Workspace saved")
        view.composer.editor.setPlainText("Draft")
        self.app.processEvents()
        self.assertTrue(window.compact_heading.isVisible())
        self.assertFalse(window.summary.isVisible())
        self.assertTrue(view.draft_hint.isVisible())
        self.assertGreaterEqual(view.composer.editor.height(), view.fontMetrics().height() * 2)
        self.assertTrue(view.composer.rect().contains(view.composer.post.geometry()))
        self.assertTrue(view.history.isVisible())
        window.resize(1230, 820)
        self.app.processEvents()
        self.assertTrue(window.summary.isVisible())
        self.assertTrue(window.heading.isVisible())
        view.composer.post.click()
        self.assertFalse(view.draft_hint.isVisible())

    def test_dated_updates_sort_by_chosen_day_and_use_one_column_for_multiple_lines(self):
        window = self.window()
        view = self.open_view(window)
        composer = view.composer
        for day, kind, text in (("17.12.2020", "Numbered", "Started\nReviewed"),
                                ("09.12.2020", "Text", "Meeting\nWith team"),
                                ("17.12.2020", "Bullets", "Newer"),
                                ("03.01.2021", "Checklist", "Check")):
            QTest.mouseClick(composer.dated, Qt.MouseButton.LeftButton)
            self.assertEqual(composer.date_field.date(), QDate.currentDate())
            QTest.keyClicks(composer.date_field.editor, day)
            composer.formats[kind].click()
            self.assertTrue(composer.dated.isChecked())
            composer.editor.insertPlainText(text)
            QTest.keyClick(composer.editor, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
            self.assertFalse(composer.date_field.isVisible())
        window.reload()
        entries = list(note_entries(self.repo.read()["items"][0]))
        self.assertEqual([(stamp, body) for _, stamp, body in entries[1:]], [
            ("03.01.2021:", "- [ ] Check"), ("17.12.2020:", "- Newer"),
            ("17.12.2020:", "1. Started\n2. Reviewed"), ("09.12.2020:", "Meeting\nWith team"),
        ])
        history = view.history
        row, = history.findItems("1. Started", Qt.MatchFlag.MatchExactly)
        self.assertEqual(row.data(DATE_ROLE)[0], "17.12.2020:")
        following = history.item(history.row(row) + 1)
        self.assertEqual(following.text(), "2. Reviewed")
        self.assertEqual(tuple(following.data(DATE_ROLE)), ("", True))
        dialog = ItemDialog(window.snapshot, window._dialog_dispatch(), item_id="first")
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.comments.item(history.row(row)).data(DATE_ROLE)[0], "17.12.2020:")
        with patch("flowpilot_desktop.progress_report.QFileDialog.getSaveFileName",
                   return_value=(str(self.folder / "dated.pdf"), "")):
            view.export_button.click()
        pdf = QPdfDocument()
        self.assertEqual(pdf.load(str(self.folder / "dated.pdf")), QPdfDocument.Error.None_)
        text = "".join(pdf.getAllText(0).text().split())
        pdf.close()
        self.assertLess(text.index("03.01.2021:"), text.index("17.12.2020:"))
        self.assertLess(text.index("2.Reviewed"), text.index("09.12.2020:"))
        self.assertEqual(text.count("17.12.2020:"), 2)

    def test_dated_draft_and_invalid_input_survive_navigation_and_failed_save(self):
        window = self.window()
        view = self.open_view(window)
        composer = view.composer
        composer.dated.click()
        field = composer.date_field.editor
        QTest.keyClicks(field, "29.02.2025")
        composer.editor.insertPlainText("First meeting")
        self.assertFalse(composer.post.isEnabled())
        self.open_view(window, "second")
        self.assertFalse(composer.dated.isChecked())
        self.open_view(window)
        self.assertEqual(field.text(), "29.02.2025")
        self.assertFalse(composer.post.isEnabled())
        self.assertEqual(composer.editor.body(), "First meeting")
        field.setText("29.02.2024")
        self.assertTrue(composer.post.isEnabled())
        with patch.object(window, "dispatch", side_effect=ValueError("Busy")):
            composer.post.click()
        self.assertEqual(composer.note_date(), "2024-02-29")
        self.assertEqual(composer.editor.body(), "First meeting")
        composer.post.click()
        saved = self.repo.read()["items"][0]["comments"][-1]
        self.assertEqual(saved["noteDate"], "2024-02-29")
        self.assertEqual(saved["body"], "First meeting")
        self.assertFalse(composer.dated.isChecked())

    def test_calendar_pick_and_clicking_a_dated_checkbox_leave_date_intact(self):
        window = self.window()
        window.resize(820, 560)
        view = self.open_view(window)
        composer = view.composer
        composer.dated.click()
        field = composer.date_field
        field.editor.setText("17.12.2026")
        self.app.processEvents()
        picker = next(b for b in field.findChildren(QToolButton) if b.accessibleName() == "Choose note date")

        def pick_day():
            table = field.calendar.findChild(QTableView)
            try:
                for row in range(table.model().rowCount()):
                    for col in range(1, table.model().columnCount()):
                        index = table.model().index(row, col)
                        if str(index.data()) == "18":
                            QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton,
                                             pos=table.visualRect(index).center())
                            return
            finally:
                field.menu.close()

        QTimer.singleShot(30, field, pick_day)
        QTest.mouseClick(picker, Qt.MouseButton.LeftButton)
        self.assertEqual(field.editor.text(), "18.12.2026")
        composer.formats["Checklist"].click()
        composer.editor.insertPlainText("Confirm")
        composer.post.click()
        history = view.history
        self.app.processEvents()
        row, = history.findItems("Confirm", Qt.MatchFlag.MatchExactly)
        width, top, bottom = history.itemDelegate()._margins(row.data(DATE_ROLE))
        rect = history.visualItemRect(row).adjusted(width, top, 0, -bottom)
        QTest.mouseClick(history.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(rect.left() + 13, rect.center().y()))
        self.app.processEvents()
        note = self.repo.read()["items"][0]["comments"][-1]
        self.assertEqual(note["noteDate"], "2026-12-18")
        self.assertEqual(note["body"], "- [x] Confirm")

    def test_viewer_has_read_only_history_and_export_and_empty_history_disables_report(self):
        self.repo.account = SimpleNamespace(role="viewer", username="guest")
        window = self.window()
        view = self.open_view(window)
        self.assertFalse(view.composer.isVisible() or view.send_button.isVisible())
        self.assertFalse(view.history.item(1).flags() & Qt.ItemFlag.ItemIsUserCheckable)
        self.assertTrue(view.export_button.isEnabled())
        del self.repo.account
        window.close()
        editable = self.window()
        editable.dispatch({"type": "createItem", "item": {"kind": "project", "title": "New"}})
        view = self.open_view(editable, editable.snapshot["items"][-1]["id"])
        self.assertFalse(view.export_button.isEnabled() or view.send_button.isEnabled())
        view.composer.editor.insertPlainText("New note")
        view.composer.post.click()
        self.assertTrue(view.export_button.isEnabled() and view.send_button.isEnabled())

    def assert_report(self, data):
        document = QPdfDocument()
        source = QBuffer(document)
        source.setData(data)
        source.open(QIODevice.OpenModeFlag.ReadOnly)
        document.load(source)
        self.assertEqual(document.pageCount(), 1)
        text = "".join(document.getAllText(0).text().split())
        for label in ("FP-1", "First", "Inspect", "Cut"):
            self.assertIn(label, text)
        for label in ("ChildOnly", "OtherOnly", "DraftOnly"):
            self.assertNotIn(label, text)

    def test_export_pdf_omits_drafts_and_other_items_and_rejects_stale_project(self):
        window = self.window()
        view = self.open_view(window)
        view.composer.editor.setPlainText("DraftOnly")
        destination = self.folder / "Report"
        with patch("flowpilot_desktop.progress_report.QFileDialog.getSaveFileName",
                   return_value=(str(destination), "")):
            view.export_button.click()
        path = destination.with_suffix(".pdf")
        data = path.read_bytes()
        self.assert_report(data)
        self.assertEqual(view.composer.editor.body(), "DraftOnly")
        self.repo.transact(window.snapshot["revision"], lambda s: perform(s, "deleteItem", id="first"))
        with patch("flowpilot_desktop.progress_report.QFileDialog.getSaveFileName", return_value=(str(path), "")), \
                patch("flowpilot_desktop.progress_report.QMessageBox.warning") as warning:
            view.export_button.click()
        warning.assert_called_once()
        self.assertEqual(path.read_bytes(), data)
        self.transport.assert_not_called()

    def test_edit_mailing_list_and_send_to_only_the_explicitly_selected_recipient(self):
        self.mail.save_settings(self.relay)
        window = self.window()
        action = next(a for a in window.workspace_menu.edit_menu.actions() if a.text().startswith("Mailing List"))

        def add():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, MailingListDialog):
                for address in ("other@example.test", "manager@example.test"):
                    dialog.email.setText(address)
                    dialog.add_button.click()
            dialog.accept()

        QTimer.singleShot(0, add)
        action.trigger()
        self.assertEqual(window.mailing_list.addresses(), ["other@example.test", "manager@example.test"])
        self.assertNotIn("manager@example.test", json.dumps(window._preferences()))
        self.assertNotIn("manager@example.test", self.repo.data_path.read_text(encoding="utf-8"))
        view = self.open_view(window)
        view.composer.editor.setPlainText("DraftOnly")
        states = []

        def choose():
            dialog = self.app.activeModalWidget()
            if not isinstance(dialog, SendProgressDialog):
                dialog.reject()
                return
            QTimer.singleShot(5000, dialog, dialog.reject)
            states.append((dialog.recipient.currentIndex(), dialog.submit.isEnabled()))
            dialog.recipient.setCurrentIndex(1)
            dialog.submit.click()
            dialog.submit.click()
            dialog.reject()
            states.append((dialog.isVisible(), dialog.isEnabled()))

        QTimer.singleShot(0, choose)
        view.send_button.click()
        self.assertEqual(states, [(-1, False), (True, False)])
        self.transport.assert_called_once()
        message = self.transport.call_args.args[1]
        self.assertEqual(message["To"], "manager@example.test")
        attachment, = message.iter_attachments()
        self.assert_report(attachment.get_content())
        self.assertIn("manager@example.test", window.statusBar().currentMessage())
        self.assertEqual(view.composer.editor.body(), "DraftOnly")

    def test_sender_setup_and_failed_send_keep_recipient_for_manual_retry(self):
        window = self.window()
        window.mailing_list.add("manager@example.test")
        dialog = SendProgressDialog(window.snapshot["items"][0], window.mailing_list, self.mail, self.repo.read,
                                    setup=lambda: window.open_settings(email=True), parent=window)
        dialog.show()
        dialog.recipient.setCurrentIndex(0)
        self.assertFalse(dialog.submit.isEnabled())
        opened = []

        def configure():
            settings = self.app.activeModalWidget()
            opened.append(type(settings.tabs.currentWidget()))
            self.mail.save_settings(self.relay)
            settings.reject()

        QTimer.singleShot(0, configure)
        next(b for b in dialog.findChildren(QPushButton) if b.text().startswith("Email settings")).click()
        self.assertEqual(opened, [NotificationSettingsPane])
        self.assertTrue(dialog.submit.isEnabled())
        self.transport.side_effect = OSError("sensitive details")
        dialog.submit.click()
        self.wait_for_mail(dialog)
        self.assertTrue(dialog.feedback.isVisible())
        self.assertNotIn("sensitive", dialog.feedback.text())
        self.assertEqual(dialog.recipient.currentText(), "manager@example.test")
        self.transport.side_effect = None
        dialog.submit.click()
        self.wait_for_mail(dialog)
        self.assertEqual(self.transport.call_count, 2)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_removed_recipient_changed_sender_and_deleted_project_block_delivery(self):
        self.mail.save_settings(self.relay)
        window = self.window()
        address = window.mailing_list.add("manager@example.test")
        dialog = SendProgressDialog(window.snapshot["items"][0], window.mailing_list, self.mail, self.repo.read,
                                    parent=window)
        dialog.show()
        dialog.recipient.setCurrentIndex(0)
        window.mailing_list.remove(address)
        dialog.submit.click()
        self.assertFalse(dialog.submit.isEnabled())
        window.mailing_list.add(address)
        dialog._refresh_addresses()
        dialog.recipient.setCurrentIndex(0)
        self.mail.save_settings(SmtpSettings(host="127.0.0.1", sender="changed@example.test"))
        dialog.submit.click()
        self.wait_for_mail(dialog)
        self.assertIn("settings changed", dialog.feedback.text())
        self.mail.save_settings(self.relay)
        window.dispatch({"type": "deleteItem", "id": "first"})
        dialog.submit.click()
        self.wait_for_mail(dialog)
        self.assertIn("project changed", dialog.feedback.text())
        self.transport.assert_not_called()
        dialog.reject()

    def wait_for_mail(self, dialog):
        for _ in range(250):
            if not dialog.isVisible() or dialog.isEnabled():
                break
            QTest.qWait(20)
        self.assertTrue(not dialog.isVisible() or dialog.isEnabled())
