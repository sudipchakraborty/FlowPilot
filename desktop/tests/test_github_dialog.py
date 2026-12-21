"""! Native GitHub selection, authentication choices and dated note integration."""

import json
import os
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from flowpilot_desktop.app import WorkspaceWindow
from flowpilot_desktop.core import JsonWorkspaceRepository, apply_action
from flowpilot_desktop.core.schema import is_bounded_text
from flowpilot_desktop.editor import ItemDialog
from flowpilot_desktop.editor.github_dialog import GitHubDialog
from flowpilot_desktop.editor.notes import note_entries
from flowpilot_desktop.github_comments import GitHubComment, GitHubError, GitHubPage
from flowpilot_desktop.github_import import fetch_page, import_action
from tests.test_core import seed_data


def entry(key, text="Ready for review"):
    return GitHubComment(
        f"github:team/project:conversation:{key}", "reviewer",
        f"https://github.com/team/project/issues/12#issuecomment-{key}", f"2026-12-17T0{key}:00:00Z", text,
    )


class GitHubImportTests(unittest.TestCase):
    def test_multilingual_long_note_is_split_in_reading_order_with_attribution(self):
        long = entry(1, "🌉" * 2200 + "\nEnd of note")
        action = import_action("first", [entry(2), long])
        self.assertEqual(len(action["comments"]), 3)
        saved = apply_action(seed_data(), action)["items"][0]
        first, second, third = list(note_entries(saved))
        self.assertIn(entry(2).text, first[2])
        self.assertIn("1/2", second[2])
        self.assertIn("2/2", third[2])
        self.assertEqual((second[2] + third[2]).count("🌉"), 2200)
        self.assertEqual("".join(body.split("\n", 1)[1].rsplit("\n", 1)[0] for body in (second[2], third[2])),
                         long.text)
        self.assertIn("End of note", third[2])
        for _, _, body in (second, third):
            self.assertTrue(is_bounded_text(body, 4000))
            self.assertIn(long.author, body)
            self.assertIn(long.url, body)
        with self.assertRaises(GitHubError):
            import_action("first", [entry(3, "🌉" * 20_000)])

    def test_sign_in_is_explicit_and_blank_credentials_do_not_silently_fall_back(self):
        with patch("flowpilot_desktop.github_import.fetch_comments") as fetch, \
                patch("flowpilot_desktop.git_sync.credentials.git_login", return_value="disposable") as login:
            fetch_page("team/project", "conversation", None, "public", "ignored", 1)
            login.assert_not_called()
            self.assertEqual(fetch.call_args.kwargs["token"], "")
            fetch_page("team/project", "review", 12, "git", "", 2)
            self.assertEqual(fetch.call_args.kwargs, dict(number=12, token="disposable", page=2))
            login.return_value = ""
            for mode in ("token", "git"):
                with self.assertRaises(GitHubError):
                    fetch_page("team/project", "commits", None, mode, "", 1)
            self.assertEqual(fetch.call_count, 2)


class GitHubDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def dialog(self, fetch, *, save=None, item=None):
        dialog = GitHubDialog(item or seed_data()["items"][0], save or Mock(), fetch=fetch)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        dialog.show()
        return dialog

    def wait(self, dialog):
        deadline = monotonic() + 6
        while not dialog.fetch_button.isEnabled() and monotonic() < deadline:
            QTest.qWait(10)
        self.assertTrue(dialog.fetch_button.isEnabled())

    def test_preview_and_paging_only_add_checked_rows_without_token_or_previous_import(self):
        known = entry(1)
        fresh = entry(2, "<b>Literal Markdown</b>\nSecond line")
        next_row = entry(3)
        item = apply_action(seed_data(), import_action("first", [known]))["items"][0]
        fetch = Mock(side_effect=[GitHubPage((known, fresh), True), GitHubPage((next_row,), False)])
        save = Mock(return_value=True)
        dialog = self.dialog(fetch, item=item, save=save)
        self.assertEqual(dialog.repository.text(), "team/project")
        self.assertFalse(dialog.add_button.isEnabled())
        dialog.number.setText("12")
        dialog.access.setCurrentIndex(dialog.access.findData("token"))
        dialog.token.setText("test-token")
        dialog.fetch_button.click()
        self.wait(dialog)
        fetch.assert_called_once_with("team/project", "conversation", "12", "token", "test-token", 1)
        self.assertEqual(dialog.table.item(0, 0).text(), "Added")
        dialog.table.setCurrentCell(1, 0)
        self.assertIn(fresh.text, dialog.detail.toPlainText())
        QTest.keyClick(dialog.table, Qt.Key.Key_Space)
        self.assertTrue(dialog.add_button.isEnabled())
        dialog.next.click()
        self.wait(dialog)
        self.assertFalse(dialog.next.isEnabled())
        dialog.select_page.click()
        save.assert_not_called()
        dialog.add_button.click()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        save.assert_called_once_with(import_action("first", [fresh, next_row]))
        self.assertNotIn("test-token", json.dumps(save.call_args.args))
        self.assertFalse(dialog.token.text())

    def test_query_changes_and_cancellation_clear_selections_and_error_is_safe(self):
        fetch = Mock(side_effect=[GitHubPage((entry(1),), False), RuntimeError("sensitive response")])
        save = Mock(return_value=False)
        dialog = self.dialog(fetch, save=save)
        dialog.repository.setText("team/project")
        dialog.number.setText("12")
        dialog.fetch_button.click()
        self.wait(dialog)
        dialog.select_page.click()
        dialog.add_button.click()
        self.assertTrue(dialog.isVisible())
        self.assertTrue(dialog.add_button.isEnabled())
        dialog.source.setCurrentIndex(dialog.source.findData("commits"))
        self.assertEqual(dialog.table.rowCount(), 0)
        self.assertFalse(dialog.add_button.isEnabled())
        dialog.fetch_button.click()
        self.wait(dialog)
        self.assertIsNone(fetch.call_args.args[2])
        self.assertNotIn("sensitive", dialog.status.text())
        self.assertFalse(dialog.add_button.isEnabled())
        dialog.reject()
        save.assert_called_once()

    def test_progress_info_and_item_comments_save_to_their_own_history_preserving_drafts(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        repo = JsonWorkspaceRepository(folder / "fixture.json", None)
        repo.data_path.write_text(json.dumps(seed_data()), encoding="utf-8")
        window = WorkspaceWindow(repo)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        window.open_project("first")
        progress = window.views.progress_view
        window.views.setCurrentWidget(progress)
        window.show()
        comment = entry(1)
        day = datetime.fromisoformat(comment.created_at).astimezone().date().isoformat()

        def review(dialog):
            return dialog._save(import_action(dialog._item_id, [comment]))

        with patch.object(GitHubDialog, "exec", review):
            progress.composer.editor.setPlainText("Local draft")
            progress.github_button.click()
            self.assertEqual(progress.composer.editor.toPlainText(), "Local draft")
            self.assertIn("GitHub", progress.history.item(0).text())
            self.assertTrue(progress.export_button.isEnabled())
            dialog = ItemDialog(window.snapshot, window._dialog_dispatch(), item_id="epic")
            self.addCleanup(dialog.deleteLater)
            dialog.notes.github_button.click()
            self.assertIn("GitHub", dialog.comments.item(0).text())
        snapshot = repo.read()
        for item in snapshot["items"]:
            if item["id"] in ("first", "epic"):
                saved, = item["comments"]
                self.assertEqual(saved["sourceId"], comment.id)
                self.assertEqual(saved["noteDate"], day)
            else:
                self.assertFalse(item["comments"])
        readonly = ItemDialog(snapshot, Mock(), item_id="first", can_edit=False)
        self.addCleanup(readonly.deleteLater)
        self.assertTrue(readonly.notes.github_button.isHidden())
        self.assertFalse(readonly.notes.github_button.isEnabled())
