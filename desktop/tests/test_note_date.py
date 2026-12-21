"""! Optional calendar dates on saved notes and their portable history."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from flowpilot_desktop.core import JsonWorkspaceRepository, WorkspaceError, validate_snapshot
from flowpilot_desktop.core.transfer import export_workspace, read_workspace_export
from tests.test_core import perform, seed_data


class NoteDateTests(unittest.TestCase):
    def test_backdated_note_keeps_its_posting_time_and_ordinary_comments_keep_their_shape(self):
        state = perform(seed_data(), "addComment", id="first", body="Initial note")
        state = perform(state, "addComment", id="first", noteDate="2024-02-29",
                        body="  1. Started\n2. Reviewed  ", createdAt="2024-02-29T00:00:00Z")
        item = state["items"][0]
        ordinary, dated = item["comments"]
        self.assertNotIn("noteDate", ordinary)
        self.assertEqual(dated["noteDate"], "2024-02-29")
        self.assertEqual(dated["body"], "1. Started\n2. Reviewed")
        self.assertEqual(dated["createdAt"], item["updatedAt"])
        self.assertEqual(dated["createdAt"], state["activity"][0]["createdAt"])
        self.assertNotEqual(dated["createdAt"], "2024-02-29T00:00:00Z")
        validate_snapshot(state)

    def test_malformed_note_dates_are_rejected_on_write_and_import(self):
        original = seed_data()
        snapshot = perform(original, "addComment", id="first", body="Note")
        for value in (None, True, 20261217, [], "", "2026-02-29", "0000-01-01", "2026-13-01",
                      "17.12.2026", "2026-2-03", "20261217", "2026-12-17T02:00:00Z", "2026-12-17 "):
            with self.subTest(value=value):
                with self.assertRaises(WorkspaceError):
                    perform(original, "addComment", id="first", body="Note", noteDate=value)
                snapshot["items"][0]["comments"][0]["noteDate"] = value
                with self.assertRaises(WorkspaceError) as failure:
                    validate_snapshot(snapshot)
                self.assertEqual(failure.exception.code, "invalid_snapshot")
        self.assertEqual(original, seed_data())

    def test_check_reorder_and_split_between_projects_preserve_date_and_timestamp(self):
        state = perform(seed_data(), "addComment", id="first", body="- [ ] Start\nReview", noteDate="2026-12-17")
        note = state["items"][0]["comments"][0]
        target = {"id": "first", "commentId": note["id"]}
        state = perform(state, "setCommentCheck", **target, line=0, checked=True)
        state = perform(state, "reorderCommentLine", **target, line=0, toLine=1)
        state = perform(state, "moveCommentLine", **target, line=1, projectId="second")
        for item, body in zip(state["items"][:2], ("Review", "- [x] Start")):
            saved, = item["comments"]
            self.assertEqual(saved["body"], body)
            self.assertEqual(saved["noteDate"], "2026-12-17")
            self.assertEqual(saved["createdAt"], note["createdAt"])

    def test_reopen_and_portable_export_preserve_dates(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        path = folder / "workspace.json"
        path.write_text(json.dumps(seed_data()), encoding="utf-8")
        repository = JsonWorkspaceRepository(path, None)
        saved = repository.transact(
            0, lambda state: perform(state, "addComment", id="first", body="Meeting", noteDate="2026-12-09"),
        )
        reopened = JsonWorkspaceRepository(path, None).read()
        self.assertEqual(reopened["items"][0]["comments"][0]["noteDate"], "2026-12-09")
        portable = folder / "export.json"
        export_workspace(portable, reopened, {})
        restored, _ = read_workspace_export(portable)
        self.assertEqual(restored, saved)
