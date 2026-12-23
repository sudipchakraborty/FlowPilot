"""! Atomic saved-note changes through the workspace action and session APIs."""

import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from flowpilot_desktop.core import JsonWorkspaceRepository, RevisionConflict, WorkspaceError, apply_action, validate_snapshot
from tests.test_comment_move import workspace_sessions
from tests.test_core import TIMESTAMP, seed_data


def change(index, before, after):
    return {"index": index, "before": before, "after": after}


def command(*changes):
    return {"type": "changeComments", "id": "nested", "changes": list(changes)}


def notes(snapshot):
    return next(item for item in snapshot["items"] if item["id"] == "nested")["comments"]


class CommentChangeTests(unittest.TestCase):
    def setUp(self):
        self.first = {"id": "one", "body": "One", "createdAt": TIMESTAMP}
        self.second = {"id": "two", "body": "A\r\n- [x] B", "createdAt": TIMESTAMP,
                       "author": "Original author", "sourceId": "import:2", "noteDate": "2026-12-17"}
        self.third = {"id": "three", "body": "Three", "createdAt": TIMESTAMP}
        self.fourth = {"id": "four", "body": "Four", "createdAt": TIMESTAMP}
        self.seed = seed_data()
        notes(self.seed).extend([self.first, self.second, self.third, self.fourth])

    def test_edit_delete_and_undo_recover_exact_contents_order_and_metadata(self):
        original = deepcopy(self.seed)
        revised = {**self.second, "body": "  Draft text  \r\n- [x] B"}
        result = apply_action(self.seed, command(
            change(2, self.third, None), change(1, self.second, revised), change(0, self.first, None)))
        self.assertEqual(original, self.seed)
        self.assertEqual(notes(result), [revised, self.fourth])
        event, = result["activity"]
        self.assertEqual(event["projectIds"], ["first"])
        self.assertEqual(event["itemId"], "nested")
        self.assertNotIn("Draft text", str(event))
        self.assertNotIn("Original author", str(event))
        self.assertEqual(event["createdAt"], result["items"][3]["updatedAt"])

        restored = apply_action(result, command(
            change(2, None, self.third), change(0, None, self.first), change(0, revised, self.second)))
        validate_snapshot(restored)
        self.assertEqual(notes(restored), notes(original))
        self.assertEqual(len(restored["activity"]), 2)

    def test_delete_all_and_restore_undated_and_imported_notes(self):
        current = notes(self.seed)
        removed = apply_action(self.seed, command(*(change(i, note, None) for i, note in enumerate(current))))
        self.assertEqual(notes(removed), [])
        restored = apply_action(removed, command(*(change(i, None, current[i]) for i in (3, 1, 0, 2))))
        validate_snapshot(restored)
        self.assertEqual(notes(restored), current)
        self.second["body"] = "Caller mutation"
        self.assertEqual(notes(restored)[1]["body"], "A\r\n- [x] B")

    def test_one_invalid_change_rejects_everything(self):
        original = deepcopy(self.seed)
        valid = change(0, self.first, None)
        new = {**self.first, "id": "new"}
        for bad in (
            None, [], {}, {"index": 1, "before": self.second}, change(-1, self.fourth, None),
            change(True, self.second, None), change(1.0, self.second, None), change(99, self.second, None),
            change(1, None, None), change(1, self.first, None), change(1, {**self.second, "body": "stale"}, None),
            change(1, self.second, "text"), change(1, self.second, {**self.second, "author": "Other"}),
            change(1, self.second, {**self.second, "noteDate": "2026-01-01"}),
            change(1, self.second, {**self.second, "body": "  \n "}), change(99, None, new),
            change(1, None, self.first), change(1, None, self.third), change(1, None, {**new, "sourceId": "import:2"}),
            valid,
        ):
            with self.subTest(bad=bad), self.assertRaises(WorkspaceError):
                apply_action(self.seed, command(valid, bad))
        for action in (command(), {**command(valid), "changes": "bad"}, {**command(valid), "id": "missing"},
                       command(change(1, None, new), change(1, None, {**new, "id": "other"})),
                       command(change(1, None, new), change(2, None, new))):
            with self.subTest(action=action), self.assertRaises(WorkspaceError):
                apply_action(self.seed, action)
        self.assertEqual(self.seed, original)

    def test_invalid_restore_cannot_inject_fields_or_exceed_utf16_limits(self):
        new = {**self.first, "id": "new", "body": "😀" * 2000}
        self.assertEqual(notes(apply_action(self.seed, command(change(4, None, new))))[-1], new)
        for fields in ({"id": []}, {"id": ""}, {"createdAt": "yesterday"}, {"body": new["body"] + "!"},
                       {"body": None}, {"noteDate": "2026-02-29"}, {"author": {}}, {"sourceId": " "},
                       {"sourceId": "X" * 301}, {"comments": []}):
            with self.subTest(keys=list(fields)), self.assertRaises(WorkspaceError):
                apply_action(self.seed, command(change(4, None, {**new, **fields})))

    def test_session_enforces_edit_access_and_revision_and_persists_undo(self):
        with tempfile.TemporaryDirectory() as folder:
            admin, editor, viewer = workspace_sessions(Path(folder), "Keep\nDelete")
            stored, = notes(editor.read())
            remove = command(change(0, stored, None))
            undo = command(change(0, None, stored))
            with self.assertRaisesRegex(WorkspaceError, "permission"):
                viewer.apply_action(remove, 0)
            saved = editor.apply_action(remove, 0)
            self.assertEqual(saved["revision"], 1)
            self.assertEqual(saved["activity"][0]["actor"], "editor")
            with self.assertRaises(RevisionConflict):
                admin.apply_action(undo, 0)
            self.assertEqual(notes(JsonWorkspaceRepository(editor.data_path, None).read()), [])
            admin.apply_action(undo, 1)
            self.assertEqual(notes(JsonWorkspaceRepository(editor.data_path, None).read()), [stored])
