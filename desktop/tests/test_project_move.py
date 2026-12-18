"""Cross-workspace moves on disposable JSON stores and actual attachment files."""

import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flowpilot_desktop.administration.project_move import move_project
from flowpilot_desktop.attachments.store import AttachmentStore, attachment_root
from flowpilot_desktop.core import JsonWorkspaceRepository, RevisionConflict, WorkspaceError
from flowpilot_desktop.core.json_file import _replace_file, write_json_atomically
from tests.test_core import perform, seed_data, work_item


class ProjectMoveTest(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.source = Path(root.name).resolve() / "source.json"
        self.target = Path(root.name).resolve() / "target.json"
        self.original = perform(seed_data(), "addComment", id="nested", body="- [x] Reviewed")
        self.original["revision"] = 3
        self.original["items"][3].update(
            predecessorIds=["epic"], pertEstimate={"optimistic": 1, "mostLikely": 2, "pessimistic": 3},
        )
        self.destination = seed_data()
        self.destination.update(items=[], revision=7)
        self.save()
        self.left = JsonWorkspaceRepository(self.source, None)
        self.right = JsonWorkspaceRepository(self.target, None)
        self.files = AttachmentStore(attachment_root(self.source), self.left.read)
        self.received = AttachmentStore(attachment_root(self.target), self.right.read)

    def save(self):
        write_json_atomically(self.source, self.original)
        write_json_atomically(self.target, self.destination)

    def move(self, **kwargs):
        return move_project(self.source, self.target, "first", source_revision=3, destination_revision=7, **kwargs)

    def unchanged(self):
        self.assertEqual(self.left.read(), self.original)
        self.assertEqual(self.right.read(), self.destination)

    def test_moves_hierarchy_schedule_comments_and_files_and_leaves_source_history(self):
        self.original["items"][0]["parentId"] = "second"
        self.original["items"].append(work_item("deep", "FP-14", "project", "nested"))
        self.save()
        note = self.files.add("nested", "review.txt", b"Done")
        self.assertEqual(self.move(), 4)
        left, right = self.left.read(), self.right.read()
        self.assertEqual((left["revision"], right["revision"]), (4, 8))
        self.assertEqual([item["id"] for item in left["items"]], ["second", "peer"])
        self.assertEqual(left["activity"][1:], self.original["activity"])
        self.assertEqual(left["activity"][0]["action"], "moved")
        self.assertEqual(right["activity"][0]["projectIds"], ["first"])
        self.assertEqual(left["nextItemNumber"], 15)
        self.assertEqual(right["nextItemNumber"], 15)
        self.assertIsNone(right["items"][0]["parentId"])
        self.assertEqual(right["items"][1:], [self.original["items"][i] for i in (2, 3, 5)])
        self.assertEqual(self.received.download("nested", note["id"]), (note, b"Done"))
        with self.assertRaises(WorkspaceError):
            self.files.list("nested")

    def test_all_collisions_remap_without_overwriting_destination_data(self):
        self.destination["items"] = seed_data()["items"]
        self.destination["statuses"][0]["name"] = "Waiting"
        self.destination["members"][0]["email"] = "other@example.test"
        self.original["members"][0]["email"] = "assigned@example.test"
        self.original["members"].append(dict(self.original["members"][0], id="unused"))
        self.save()
        existing = self.received.add("nested", "old.txt", b"Old")
        copied = self.files.add("nested", "new.txt", b"New")
        self.assertEqual(self.move(), 3)
        right = self.right.read()
        self.assertEqual(right["items"][:5], self.destination["items"])
        root, epic, child = right["items"][5:]
        self.assertEqual([item["key"] for item in (root, epic, child)], ["FP-6", "FP-7", "FP-8"])
        self.assertEqual(epic["parentId"], root["id"])
        self.assertEqual(child["parentId"], epic["id"])
        self.assertEqual(child["predecessorIds"], [epic["id"]])
        self.assertEqual(child["comments"], self.original["items"][3]["comments"])
        self.assertEqual(len(right["members"]), 2)
        self.assertEqual(right["members"][1]["email"], "assigned@example.test")
        self.assertEqual(child["assigneeId"], right["members"][1]["id"])
        self.assertEqual(right["statuses"][1]["name"], "To do")
        self.assertEqual(child["statusId"], right["statuses"][1]["id"])
        self.assertEqual(self.received.list("nested"), [existing])
        self.assertEqual(self.received.download(child["id"], copied["id"]), (copied, b"New"))

    def test_reuses_status_by_name_and_never_revives_retired_files(self):
        self.destination["items"] = [seed_data()["items"][0]]
        self.save()
        self.received.add("first", "private.txt", b"Retired")
        self.destination["items"] = []
        self.destination["statuses"][0].update(id="other", name="TO DO")
        self.save()
        self.move()
        right = self.right.read()
        self.assertEqual(right["statuses"], self.destination["statuses"])
        self.assertEqual(right["members"], self.destination["members"])
        self.assertEqual(right["items"][0]["statusId"], "other")
        self.assertNotEqual(right["items"][0]["id"], "first")
        self.assertEqual(self.received.list(right["items"][0]["id"]), [])

    def test_repeated_transfer_reuses_same_assignee_after_initial_id_collision(self):
        self.destination["members"][0]["email"] = "other@example.test"
        self.original["members"][0]["email"] = "assigned@example.test"
        self.save()
        self.move()
        move_project(self.source, self.target, "second", source_revision=4, destination_revision=8)
        right = self.right.read()
        self.assertEqual(len(right["members"]), 2)
        expected = right["members"][1]["id"]
        self.assertEqual({item["assigneeId"] for item in right["items"]}, {expected})

    def test_block_dependencies_across_the_boundary_in_both_directions(self):
        for index, predecessor in ((1, "nested"), (0, "second")):
            with self.subTest(index=index):
                self.original["items"][index]["predecessorIds"] = [predecessor]
                self.save()
                with self.assertRaisesRegex(WorkspaceError, "dependency"):
                    self.move()
                self.unchanged()
                del self.original["items"][index]["predecessorIds"]

    def test_rejects_non_project_same_workspace_and_stale_revisions(self):
        for target, project in ((self.source, "first"), (self.target, "epic"), (self.target, "missing")):
            with self.subTest(project=project), self.assertRaises(WorkspaceError):
                move_project(self.source, target, project, source_revision=3, destination_revision=7)
        for revisions in ((1, 7), (3, 5)):
            with self.subTest(revisions=revisions), self.assertRaises(RevisionConflict):
                move_project(self.source, self.target, "first",
                             source_revision=revisions[0], destination_revision=revisions[1])
        self.unchanged()

    def test_authentication_guard_surrounds_commits(self):
        @contextmanager
        def blocked():
            raise WorkspaceError("Access revoked")
            yield

        with self.assertRaisesRegex(WorkspaceError, "Access revoked"):
            self.move(authorize=blocked)
        self.unchanged()

        @contextmanager
        def allowed():
            self.assertEqual(self.left._load()["revision"], 3)
            yield
            self.assertEqual(self.left._load()["revision"], 4)
            self.assertEqual(self.right._load()["revision"], 8)

        self.move(authorize=allowed)

    def test_incomplete_attachment_fails_before_workspace_publication(self):
        note = self.files.add("first", "first.txt", b"Good")
        broken = self.files.add("nested", "second.txt", b"Broken")
        self.files._record_directory("nested", broken["id"]).joinpath("content").write_bytes(b"")
        with self.assertRaises(WorkspaceError):
            self.move()
        self.unchanged()
        self.assertEqual(self.files.download("first", note["id"]), (note, b"Good"))
        self.assertFalse(list(self.received.root.rglob("metadata.json")))

    def test_failed_source_or_destination_write_preserves_original_json_and_files(self):
        before = self.target.read_bytes()
        note = self.files.add("nested", "note.txt", b"Original")
        for blocked in (self.source, self.target):
            def replace(path, destination):
                if destination == blocked:
                    raise OSError("Simulated full disk")
                return _replace_file(path, destination)

            with self.subTest(blocked=blocked):
                with patch("flowpilot_desktop.core.json_file._replace_file", side_effect=replace):
                    with self.assertRaises(WorkspaceError):
                        self.move()
                self.unchanged()
                self.assertEqual(self.target.read_bytes(), before)
                self.assertEqual(self.files.download("nested", note["id"]), (note, b"Original"))
                self.assertFalse(list(self.received.root.rglob("metadata.json")))

    def test_failed_rollback_is_reported_and_leaves_both_copies_complete(self):
        note = self.files.add("nested", "note.txt", b"Original")

        def replace(path, destination):
            if destination == self.source:
                raise OSError("Simulated failed source write")
            return _replace_file(path, destination)

        with patch("flowpilot_desktop.core.json_file._replace_file", side_effect=replace), \
                patch("flowpilot_desktop.administration.project_move._replace_file", side_effect=OSError()):
            with self.assertRaises(WorkspaceError) as raised:
                self.move()
        self.assertEqual(raised.exception.code, "move_rollback_failed")
        self.assertEqual(self.left.read(), self.original)
        for store in (self.received, self.files):
            self.assertEqual(store.download("nested", note["id"]), (note, b"Original"))
