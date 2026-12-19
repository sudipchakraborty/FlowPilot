"""Move one saved comment row under the workspace's revision and permission checks."""

import json
import tempfile
import unittest
from pathlib import Path

from flowpilot_desktop.collaboration import AccountStore, LocalWorkspace
from flowpilot_desktop.core import JsonWorkspaceRepository, RevisionConflict, WorkspaceError, apply_action, validate_snapshot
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


class CommentReorderTests(unittest.TestCase):
    def test_moves_down_and_up_preserve_markers_line_endings_and_other_comments(self):
        body = "- [X] Test latch  \r\n- Part\n4. Last"
        original = snapshot_with_comment(body)
        comments = next(item for item in original["items"] if item["id"] == "nested")["comments"]
        comments.append({"id": "other", "body": "Separate note", "createdAt": TIMESTAMP})
        result = apply_action(original, reorder())
        validate_snapshot(result)
        item = next(item for item in result["items"] if item["id"] == "nested")
        self.assertEqual(comments[0]["body"], body)
        self.assertEqual(item["comments"], [{**comments[0], "body": "- Part\r\n4. Last\n- [X] Test latch  "},
                                            comments[1]])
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
            root = Path(folder)
            path = root / "workspace.json"
            path.write_text(json.dumps(snapshot_with_comment("A\nB\nC")), encoding="utf-8")
            repo = JsonWorkspaceRepository(path, None)
            accounts = AccountStore(root / "accounts.json")
            password = "example password"
            owner = accounts.bootstrap("owner", password)
            for role in ("editor", "viewer"):
                accounts.save_account(owner, role, role, password)
            viewer = LocalWorkspace(repo, accounts, accounts.authenticate("viewer", password))
            editor = LocalWorkspace(repo, accounts, accounts.authenticate("editor", password))
            with self.assertRaisesRegex(WorkspaceError, "permission"):
                viewer.apply_action(reorder(), 0)
            saved = editor.apply_action(reorder(), 0)
            self.assertEqual(saved["revision"], 1)
            self.assertEqual(saved["activity"][0]["actor"], "editor")
            with self.assertRaises(RevisionConflict):
                editor.apply_action(reorder(), 0)
            reopened = JsonWorkspaceRepository(path, None)
            item = next(i for i in reopened.read()["items"] if i["id"] == "nested")
            self.assertEqual(item["comments"][0]["body"], "B\nC\nA")
            restored = LocalWorkspace(reopened, accounts, owner).apply_action(reorder(line=2, toLine=0), 1)
            self.assertEqual(next(i for i in restored["items"] if i["id"] == "nested")["comments"][0]["body"], "A\nB\nC")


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
            root = Path(folder)
            seed = root / "seed.json"
            seed.write_text(json.dumps(snapshot_with_comment("- [ ] Review")), encoding="utf-8")
            repo = JsonWorkspaceRepository(root / "workspace.json", seed)
            accounts = AccountStore(root / "accounts.json")
            password = "example password"
            owner = accounts.bootstrap("owner", password)
            for role in ("editor", "viewer"):
                accounts.save_account(owner, role, role, password)
            viewer = LocalWorkspace(repo, accounts, accounts.authenticate("viewer", password))
            editor = LocalWorkspace(repo, accounts, accounts.authenticate("editor", password))
            with self.assertRaisesRegex(WorkspaceError, "permission"):
                viewer.apply_action(move(), 0)
            saved = editor.apply_action(move(), 0)
            self.assertEqual(saved["revision"], 1)
            self.assertEqual(saved["activity"][0]["actor"], "editor")
            with self.assertRaises(RevisionConflict):
                editor.apply_action(move(), 0)
            self.assertEqual(viewer.read(), saved)
            moved_back = LocalWorkspace(repo, accounts, owner).apply_action(move(id="second", projectId="first"), 1)
            self.assertEqual(moved_back["items"][0]["comments"][0]["body"], "- [ ] Review")
