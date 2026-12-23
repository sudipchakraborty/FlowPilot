"""! Edit and move saved comment rows under the workspace's revision and permission checks."""

import json
import tempfile
import unittest
from pathlib import Path

from flowpilot_desktop.collaboration import AccountStore, LocalWorkspace
from flowpilot_desktop.core import JsonWorkspaceRepository, RevisionConflict, WorkspaceError, apply_action, validate_snapshot
from flowpilot_desktop.core.comment_text import MAX_COMMENT_UNITS, editable_line_text, reorder_line
from flowpilot_desktop.core.line_selection import selected_text
from flowpilot_desktop.core.note_entries import note_entries
from flowpilot_desktop.selectors import scoped_records
from tests.test_core import TIMESTAMP, seed_data


def snapshot_with_comment(body):
    snapshot = seed_data()
    items = {item["id"]: item for item in snapshot["items"]}
    items["nested"]["comments"].append({
        "id": "note", "body": body, "createdAt": TIMESTAMP, "author": "Original author",
    })
    return snapshot


def move(**overrides):
    return {"type": "moveCommentLine", "id": "nested", "commentId": "note",
            "line": 0, "projectId": "second", **overrides}


def reorder(**overrides):
    return {"type": "reorderCommentLine", "id": "nested", "commentId": "note",
            "line": 0, "toLine": 2, **overrides}


def edit(**overrides):
    return {"type": "editCommentLine", "id": "nested", "commentId": "note",
            "line": 0, "text": "Revised", **overrides}


def workspace_sessions(root, body):
    """! Open a disposable workspace under each role for permission and revision tests."""
    seed = root / "seed.json"
    seed.write_text(json.dumps(snapshot_with_comment(body)), encoding="utf-8")
    repo = JsonWorkspaceRepository(root / "workspace.json", seed)
    accounts = AccountStore(root / "accounts.json")
    password = "example password"
    owner = accounts.bootstrap("owner", password)
    for role in ("editor", "viewer"):
        accounts.save_account(owner, role, role, password)
    editor = accounts.authenticate("editor", password)
    viewer = accounts.authenticate("viewer", password)
    return (LocalWorkspace(repo, accounts, owner), LocalWorkspace(repo, accounts, editor),
            LocalWorkspace(repo, accounts, viewer))


class CommentEditTests(unittest.TestCase):
    def test_edits_preserve_list_markers_other_lines_and_original_note_metadata(self):
        for marker in ("", "- ", "- [ ] ", "- [x] ", "- [X] ", "12. "):
            with self.subTest(marker=marker):
                body = f"  First  \n\n{marker}Original\r\nLast  "
                self.assertEqual(editable_line_text(f"{marker}Original\r"), "Original")
                original = snapshot_with_comment(body)
                comments = next(item for item in original["items"] if item["id"] == "nested")["comments"]
                comments[0].update(noteDate="2026-12-17", sourceId="source:1")
                comments.append({"id": "other", "body": "Other note", "createdAt": TIMESTAMP})
                result = apply_action(original, edit(line=2, text="  Revised ✓"))
                validate_snapshot(result)
                item = next(item for item in result["items"] if item["id"] == "nested")
                updated = {**comments[0], "body": f"  First  \n\n{marker}  Revised ✓\r\nLast  "}
                self.assertEqual(item["comments"], [updated, comments[1]])
                self.assertEqual(comments[0]["body"], body)
                event, = result["activity"]
                self.assertEqual(event["projectIds"], ["first"])
                self.assertEqual(event["createdAt"], item["updatedAt"])
                self.assertNotIn("Revised", event["detail"])

    def test_rejects_invalid_targets_and_empty_or_multiline_content(self):
        original = snapshot_with_comment("One\n \t\nTwo")
        for index in (-1, 1, 3, True, False, "0", None, 0.0):
            with self.subTest(index=index), self.assertRaises(WorkspaceError):
                apply_action(original, edit(line=index))
        for text in (None, 12, [], "", "  \t", "one\ntwo", "one\r\ntwo", "one\r", "one\n", "one\u2028two"):
            with self.subTest(text=text), self.assertRaises(WorkspaceError):
                apply_action(original, edit(text=text))
        for overrides in ({"id": "missing"}, {"commentId": "missing"}):
            with self.subTest(overrides=overrides), self.assertRaises(WorkspaceError):
                apply_action(original, edit(**overrides))
        self.assertEqual(original, snapshot_with_comment("One\n \t\nTwo"))

    def test_length_limit_includes_all_lines_markers_and_utf16_surrogate_pairs(self):
        prefix = "Keep\r\n- [ ] "
        original = snapshot_with_comment(prefix + "Todo")
        text = "A" * (MAX_COMMENT_UNITS - len(prefix) - 2) + "📋"
        result = apply_action(original, edit(line=1, text=text))
        item = next(item for item in result["items"] if item["id"] == "nested")
        self.assertEqual(item["comments"][0]["body"], prefix + text)
        with self.assertRaises(WorkspaceError):
            apply_action(original, edit(line=1, text=text + "B"))

    def test_reopen_saved_edit_and_enforce_permissions_and_revision(self):
        with tempfile.TemporaryDirectory() as folder:
            admin, editor, viewer = workspace_sessions(Path(folder), "One\n- Two")
            with self.assertRaisesRegex(WorkspaceError, "permission"):
                viewer.apply_action(edit(), 0)
            saved = editor.apply_action(edit(line=1), 0)
            self.assertEqual(saved["revision"], 1)
            self.assertEqual(saved["activity"][0]["actor"], "editor")
            with self.assertRaises(RevisionConflict):
                admin.apply_action(edit(), 0)
            reopened = JsonWorkspaceRepository(editor.data_path, None).read()
            item = next(item for item in reopened["items"] if item["id"] == "nested")
            self.assertEqual(item["comments"][0]["body"], "One\n- Revised")
            self.assertEqual(admin.apply_action(edit(), 1)["revision"], 2)


class CommentReorderTests(unittest.TestCase):
    def test_numbers_follow_positions_in_both_directions_without_reformatting_the_text(self):
        body = "Intro\n1. First  \r\n2.   Second\n3. Third\r\n- [X] Done\n\n7. Other\n9. References"
        moved = reorder_line(body, 1, 3)
        self.assertEqual(moved, "Intro\n1.   Second\r\n2. Third\n3. First  \r\n- [X] Done\n\n7. Other\n9. References")
        self.assertEqual(reorder_line(moved, 3, 1), body)
        self.assertEqual(reorder_line("9. Nine\n10. Ten\n11. Eleven", 2, 0),
                         "9. Eleven\n10. Nine\n11. Ten")

    def test_reorder_repairs_the_whole_shuffled_list_and_leaves_other_lists_alone(self):
        body = "1. Demo\n3. Pages\n2. Links\n4. Review\n- Check\n1. Open\n3. Sign\n2. Close"
        self.assertEqual(reorder_line(body, 3, 2),
                         "1. Demo\n2. Pages\n3. Review\n4. Links\n- Check\n1. Open\n3. Sign\n2. Close")

    def test_dragging_between_numbered_lists_closes_the_gap_and_inserts_a_new_number(self):
        body = "1. First\n2. Second\n3. Third\nNext steps\n1. Start\n2. End"
        self.assertEqual(reorder_line(body, 0, 4),
                         "1. Second\n2. Third\nNext steps\n1. Start\n2. First\n3. End")

    def test_legacy_shuffled_list_displays_in_order_before_filtering_without_writing(self):
        body = "1. Demo\r\n3. Pages\n2. Links\n4. Review\n\n8. Label\n5. Other"
        note = {"id": "note", "noteDate": "2026-12-23", "body": body}
        item = {"comments": [note]}
        self.assertEqual(next(note_entries(item))[2],
                         "1. Demo\r\n2. Pages\n3. Links\n4. Review\n\n8. Label\n5. Other")
        self.assertEqual(next(note_entries(item, selected={("note", 1)}))[2], "2. Pages")
        self.assertEqual(selected_text([note], [("note", 1)], markers=True), "2. Pages")
        self.assertEqual(note["body"], body)

    def test_cross_list_move_cannot_overflow_a_marker_or_the_note_length_limit(self):
        prefix = "1. Moved\nSeparator\n9. "
        body = prefix + "a" * (MAX_COMMENT_UNITS - len(prefix))
        with self.assertRaisesRegex(WorkspaceError, "4000"):
            reorder_line(body, 0, 2)
        with self.assertRaisesRegex(WorkspaceError, "four digits"):
            reorder_line("1. Moved\nSeparator\n9999. Last", 0, 2)

    def test_moves_down_and_up_preserve_markers_line_endings_and_other_comments(self):
        body = "- [X] Test latch  \r\n- Part\n4. Last"
        original = snapshot_with_comment(body)
        comments = next(item for item in original["items"] if item["id"] == "nested")["comments"]
        comments.append({"id": "other", "body": "Separate note", "createdAt": TIMESTAMP})
        result = apply_action(original, reorder())
        validate_snapshot(result)
        item = next(item for item in result["items"] if item["id"] == "nested")
        self.assertEqual(comments[0]["body"], body)
        reordered = {**comments[0], "body": "- Part\r\n4. Last\n- [X] Test latch  "}
        self.assertEqual(item["comments"], [reordered, comments[1]])
        event, = result["activity"]
        self.assertEqual(event["itemId"], "nested")
        self.assertEqual(event["projectIds"], ["first"])
        self.assertEqual(item["updatedAt"], event["createdAt"])
        restored = apply_action(result, reorder(line=2, toLine=0))
        self.assertEqual(next(i for i in restored["items"] if i["id"] == "nested")["comments"], comments)

    def test_rejects_invalid_blank_or_same_rows_without_modifying_the_input(self):
        original = snapshot_with_comment("First\n \t\nLast")
        for field in ("line", "toLine"):
            for value in (-1, 1, 3, False, True, "0", None, 0.0):
                with self.subTest(field=field, value=value), self.assertRaises(WorkspaceError):
                    apply_action(original, reorder(**{field: value}))
        for overrides in ({"line": 2}, {"id": "missing"}, {"commentId": "missing"}):
            with self.subTest(overrides=overrides), self.assertRaises(WorkspaceError):
                apply_action(original, reorder(**overrides))
        self.assertEqual(original, snapshot_with_comment("First\n \t\nLast"))

    def test_saved_order_survives_reopening_and_requires_edit_access_and_current_revision(self):
        with tempfile.TemporaryDirectory() as folder:
            admin, editor, viewer = workspace_sessions(Path(folder), "A\nB\nC")
            with self.assertRaisesRegex(WorkspaceError, "permission"):
                viewer.apply_action(reorder(), 0)
            saved = editor.apply_action(reorder(), 0)
            self.assertEqual(saved["revision"], 1)
            self.assertEqual(saved["activity"][0]["actor"], "editor")
            with self.assertRaises(RevisionConflict):
                editor.apply_action(reorder(), 0)
            reopened = JsonWorkspaceRepository(editor.data_path, None)
            item = next(i for i in reopened.read()["items"] if i["id"] == "nested")
            self.assertEqual(item["comments"][0]["body"], "B\nC\nA")
            restored = admin.apply_action(reorder(line=2, toLine=0), 1)
            item = next(i for i in restored["items"] if i["id"] == "nested")
            self.assertEqual(item["comments"][0]["body"], "A\nB\nC")


class CommentMoveTests(unittest.TestCase):
    def test_moves_only_the_checked_row_and_records_both_project_scopes(self):
        body = "Keep this\r\n- [X] Test latch  \r\n- [ ] Next\n4. Last"
        original = snapshot_with_comment(body)
        source = next(item for item in original["items"] if item["id"] == "nested")
        comment = source["comments"][0]
        result = apply_action(original, move(line=1))
        validate_snapshot(result)
        items = {item["id"]: item for item in result["items"]}
        self.assertEqual(comment["body"], body)
        self.assertEqual(items["nested"]["comments"], [{**comment, "body": "Keep this\r\n- [ ] Next\n4. Last"}])
        transferred, = items["second"]["comments"]
        self.assertNotEqual(transferred["id"], "note")
        self.assertEqual(transferred, {**comment, "id": transferred["id"], "body": "- [X] Test latch  "})
        event, = result["activity"]
        for item_id in ("nested", "second"):
            self.assertEqual(items[item_id]["updatedAt"], event["createdAt"])
        for project in ("first", "second"):
            self.assertEqual(scoped_records(result, project)[1], [event])

    def test_first_and_last_rows_keep_literal_text_and_no_dangling_carriage_return(self):
        for index, expected, remaining in ((0, "- Part", "2. Action"), (1, "2. Action", "- Part")):
            with self.subTest(index=index):
                result = apply_action(snapshot_with_comment("- Part\r\n2. Action"), move(line=index))
                bodies = {item["id"]: [comment["body"] for comment in item["comments"]] for item in result["items"]}
                self.assertEqual(bodies["nested"], [remaining])
                self.assertEqual(bodies["second"], [expected])

    def test_last_nonblank_line_removes_empty_comment_and_keeps_destination_history(self):
        original = snapshot_with_comment(" \r\nPlain text\r\n")
        target = next(item for item in original["items"] if item["id"] == "second")
        previous = {"id": "note", "body": "Earlier", "createdAt": TIMESTAMP}
        target["comments"].append(previous)  # IDs need only be unique within each item.
        result = apply_action(original, move(line=1))
        validate_snapshot(result)
        items = {item["id"]: item for item in result["items"]}
        self.assertFalse(items["nested"]["comments"])
        first, last = items["second"]["comments"]
        self.assertEqual(first, previous)
        self.assertEqual(last["body"], "Plain text")
        self.assertNotEqual(last["id"], previous["id"])

    def test_rejects_blank_missing_or_invalid_targets_without_changing_the_source(self):
        original = snapshot_with_comment("One\n \t\nTwo")
        for overrides in ({"line": 1}, {"line": -1}, {"line": 3}, {"line": None}, {"line": False},
                          {"line": "0"}, {"projectId": "epic"}, {"projectId": "missing"},
                          {"commentId": "missing"}, {"id": "missing"}):
            with self.subTest(overrides=overrides), self.assertRaises(WorkspaceError):
                apply_action(original, move(**overrides))
        self.assertEqual(original, snapshot_with_comment("One\n \t\nTwo"))
        own_project = apply_action(seed_data(), {"type": "addComment", "id": "first", "body": "Note"})
        comment_id = own_project["items"][0]["comments"][0]["id"]
        with self.assertRaises(WorkspaceError):
            apply_action(own_project, move(id="first", commentId=comment_id, projectId="first"))

    def test_editors_and_admins_move_in_one_revision_and_viewers_cannot(self):
        with tempfile.TemporaryDirectory() as folder:
            admin, editor, viewer = workspace_sessions(Path(folder), "- [ ] Review")
            with self.assertRaisesRegex(WorkspaceError, "permission"):
                viewer.apply_action(move(), 0)
            saved = editor.apply_action(move(), 0)
            self.assertEqual(saved["revision"], 1)
            self.assertEqual(saved["activity"][0]["actor"], "editor")
            with self.assertRaises(RevisionConflict):
                editor.apply_action(move(), 0)
            self.assertEqual(viewer.read(), saved)
            moved_back = admin.apply_action(move(id="second", projectId="first"), 1)
            self.assertEqual(moved_back["items"][0]["comments"][0]["body"], "- [ ] Review")
