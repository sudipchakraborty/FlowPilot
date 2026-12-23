"""! Exercise the shared format controls and independent project histories in real Qt views."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QSettings, QTimer, Qt
from PySide6.QtGui import QColor, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QColorDialog

from flowpilot_desktop.app import WorkspaceWindow
from flowpilot_desktop.core import JsonWorkspaceRepository
from flowpilot_desktop.editor.note_delegate import STYLE_ROLE
from tests.test_core import perform, seed_data


class ProjectNoteFormattingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = JsonWorkspaceRepository(self.folder / "notes.json", None)
        seed = perform(seed_data(), "addComment", id="first", noteDate="2026-12-01",
                       body="1. Review the plans\n2. Check drawings")
        self.repo.data_path.write_text(json.dumps(seed), encoding="utf-8")

    def window(self):
        settings = QSettings(str(self.folder / "test.ini"), QSettings.Format.IniFormat)
        window = WorkspaceWindow(self.repo, settings=settings)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        window.show()
        self.app.processEvents()
        return window

    def project(self):
        return self.repo.read()["items"][0]

    def open_progress(self):
        window = self.window()
        window.open_project("first")
        window.views.setCurrentWidget(window.views.progress_view)
        self.app.processEvents()
        return window.views.progress_view

    def colour(self, view, label):
        """! Open the actual palette while a saved or draft text selection owns focus."""
        button = view.formatting.colour
        menu = button.menu()
        action = next(a for a in menu.actions() if a.text() == label)

        def click():
            QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())

        QTimer.singleShot(0, menu, click)
        QTimer.singleShot(1500, menu, menu.close)
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def test_draft_word_combines_styles_after_emoji_and_survives_reload(self):
        view = self.open_progress()
        editor = view.composer.editor
        editor.setFocus()
        editor.setPlainText("📄 Review the plans")
        editor.format_lines("Numbered")
        cursor = editor.textCursor()
        cursor.setPosition(3)
        cursor.setPosition(9, QTextCursor.MoveMode.KeepAnchor)
        editor.setTextCursor(cursor)
        QTest.keyClick(editor, Qt.Key.Key_B, Qt.KeyboardModifier.ControlModifier)
        QTest.mouseClick(view.formatting.italic, Qt.MouseButton.LeftButton)
        with patch.object(QColorDialog, "getColor", return_value=QColor("#d24578")):
            self.colour(view, "More colours…")
        self.assertEqual(editor.textCursor().selectedText(), "Review")
        view.composer.post.click()
        saved = self.project()["comments"][-1]
        self.assertEqual(saved["body"], "1. 📄 Review the plans")
        self.assertEqual(saved["styles"], [
            dict(line=0, start=2, end=8, bold=True, italic=True, color="#d24578")
        ])
        reopened = self.open_progress()
        self.assertEqual(reopened.history.item(0).data(STYLE_ROLE), saved["styles"])
        reopened.history.selectAll()
        self.assertIn(saved["body"], reopened.history.selected_plain_text())

    def test_saved_rows_apply_styles_in_one_undoable_action_and_restore_default_colour(self):
        view = self.open_progress()
        history = view.history
        history.setFocus()
        history.selectAll()
        QTest.mouseClick(view.formatting.bold, Qt.MouseButton.LeftButton)
        QTest.keyClick(history, Qt.Key.Key_I, Qt.KeyboardModifier.ControlModifier)
        self.colour(view, "Red")
        self.assertEqual(len(history.selectedItems()), 2)
        styles = self.project()["comments"][0]["styles"]
        for line, text in enumerate(("Review the plans", "Check drawings")):
            self.assertEqual(styles[line], dict(line=line, start=0, end=len(text),
                                                bold=True, italic=True, color="#e45252"))
        self.colour(view, "Default colour")
        self.assertTrue(all("color" not in run for run in self.project()["comments"][0]["styles"]))
        QTest.keyClick(history, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.project()["comments"][0]["styles"], styles)

    def test_insertion_style_stays_with_draft_and_resets_after_posting(self):
        window = self.window()
        view = window.views.progress_view
        editor = view.composer.editor
        for project in ("first", "second", "first"):
            window.open_project(project)
            window.views.setCurrentWidget(view)
            editor.setFocus()
            if project == "second":
                editor.insertPlainText("Other")
                self.assertEqual(editor.note_fields(), {"body": "Other"})
            elif not editor.body():
                view.formatting.bold.click()
                self.colour(view, "Blue")
                editor.insertPlainText("Review")
            else:
                self.assertEqual(editor.note_fields()["styles"],
                                 [dict(line=0, start=0, end=6, bold=True, color="#478fe7")])
                view.composer.post.click()
                editor.insertPlainText("Next update")
                self.assertEqual(editor.note_fields(), {"body": "Next update"})

    def test_inline_new_bullet_excludes_the_marker_when_storing_style_offsets(self):
        view = self.open_progress()
        view.composer.editor.setPlainText("Plain line")
        view.composer.post.click()
        history = view.history
        history.setCurrentRow(0)
        history.editItem(history.currentItem())
        edit = history.indexWidget(history.currentIndex())
        edit.setText("- Review this")
        edit.selectAll()
        QTest.keyClick(edit, Qt.Key.Key_I, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClick(edit, Qt.Key.Key_Return)
        self.app.processEvents()
        updated = self.project()["comments"][-1]
        self.assertEqual(updated["body"], "- Review this")
        self.assertEqual(updated["styles"], [dict(line=0, start=0, end=11, italic=True)])

    def test_inline_word_preview_commits_only_on_enter_and_preserves_its_marker(self):
        view = self.open_progress()
        history = view.history
        initial = self.project()["comments"]
        for key in (Qt.Key.Key_Escape, Qt.Key.Key_Return):
            history.setCurrentRow(0)
            history.editItem(history.currentItem())
            edit = history.indexWidget(history.currentIndex())
            edit.setSelection(7, 3)
            QTest.mouseClick(view.formatting.bold, Qt.MouseButton.LeftButton)
            self.colour(view, "Blue")
            self.assertTrue(edit.isVisible())
            self.assertEqual(edit.selectedText(), "the")
            self.assertEqual(self.project()["comments"], initial)
            QTest.keyClick(edit, key)
            self.app.processEvents()
            if key == Qt.Key.Key_Escape:
                self.assertEqual(self.project()["comments"], initial)
        updated = self.project()["comments"][0]
        self.assertEqual(updated["body"], initial[0]["body"])
        self.assertEqual(updated["styles"], [dict(line=0, start=7, end=10, bold=True, color="#478fe7")])

    def test_pending_tab_is_project_only_with_its_own_draft_checklist_and_report(self):
        window = self.window()
        views = window.views
        pending = views.pending_view
        action = window.workspace_menu._views["pending"]
        index = views.indexOf(pending)
        self.assertEqual(views.tabText(index), "Pending Teask")
        self.assertEqual(index, views.indexOf(views.progress_view) + 1)
        self.assertEqual(index + 1, views.indexOf(views.documents_view))
        self.assertFalse(action.isVisible())
        window.open_project("first")
        original = self.project()["comments"]
        views.setCurrentWidget(views.progress_view)
        views.progress_view.composer.editor.setPlainText("Draft update")
        action.trigger()
        self.app.processEvents()
        self.assertIs(views.currentWidget(), pending)
        self.assertFalse(pending.export_button.isEnabled())
        self.assertFalse(window.filters.isVisible())
        pending.composer.formats["Checklist"].click()
        editor = pending.composer.editor
        editor.insertPlainText("Get approval")
        editor.selectAll()
        QTest.keyClick(editor, Qt.Key.Key_B, Qt.KeyboardModifier.ControlModifier)
        pending.composer.post.click()
        self.assertEqual(self.project()["pendingTasks"][0]["body"], "- [ ] Get approval")
        self.assertEqual(self.project()["pendingTasks"][0]["styles"], [dict(line=0, start=0, end=12, bold=True)])
        pending.history.setCurrentRow(0)
        QTest.keyClick(pending.history, Qt.Key.Key_Space)
        self.app.processEvents()
        self.assertEqual(self.project()["pendingTasks"][0]["body"], "- [x] Get approval")
        self.assertEqual(self.project()["comments"], original)
        with patch("flowpilot_desktop.progress_report.export_progress", return_value=None) as export:
            next(a for a in pending.export_button.menu().actions() if a.text() == "All").trigger()
        self.assertEqual(export.call_args.args[1]["comments"], self.project()["pendingTasks"])
        editor.setPlainText("Next task")
        views.setCurrentWidget(views.progress_view)
        self.assertEqual(views.progress_view.composer.editor.body(), "Draft update")
        views.setCurrentWidget(pending)
        window.open_project("second")
        views.setCurrentWidget(pending)
        self.assertFalse(pending.export_button.isEnabled())
        self.assertEqual(editor.body(), "")
        window.open_project("first")
        views.setCurrentWidget(pending)
        self.assertEqual(editor.body(), "Next task")
        window.close()
        reopened = self.window()
        self.assertIs(reopened.views.currentWidget(), reopened.views.pending_view)
        self.assertEqual(reopened.views.pending_view.history.item(0).checkState(), Qt.CheckState.Checked)

    def test_viewer_has_no_format_controls_or_pending_mutations(self):
        self.repo.account = SimpleNamespace(role="viewer", username="guest")
        window = self.window()
        window.open_project("first")
        initial = self.project()
        for panel in window.views.note_views:
            window.views.setCurrentWidget(panel)
            self.assertFalse(panel.composer.isVisible())
            self.assertFalse(hasattr(panel, "formatting"))
            panel.history.selectAll()
            QTest.keyClick(panel.history, Qt.Key.Key_B, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.project(), initial)
