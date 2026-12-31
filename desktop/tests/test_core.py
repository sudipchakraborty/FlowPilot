import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import patch

from flowpilot_desktop.core import (
    JsonWorkspaceRepository,
    RevisionConflict,
    WorkspaceError,
    apply_action,
    validate_snapshot,
)
from flowpilot_desktop.core.transfer import export_workspace, read_workspace_export


TIMESTAMP = "2026-12-02T01:00:00.000Z"


def work_item(item_id, key, kind, parent_id=None):
    return {
        "id": item_id, "key": key, "title": item_id.title(), "kind": kind,
        "parentId": parent_id, "description": "Details", "statusId": "todo",
        "priority": "medium", "assigneeId": "owner", "startDate": "2026-12-02",
        "dueDate": "2026-12-03", "comments": [], "createdAt": TIMESTAMP,
        "updatedAt": TIMESTAMP,
    }


def seed_data():
    return {
        "version": 1,
        "revision": 0,
        "workspace": {"name": "Example"},
        "statuses": [{"id": "todo", "name": "To do", "color": "#333333"}],
        "members": [{"id": "owner", "name": "Avery Park", "color": "#456789", "initials": "AP"}],
        "items": [
            work_item("first", "FP-1", "project"),
            work_item("second", "FP-2", "project"),
            work_item("epic", "FP-3", "epic", "first"),
            work_item("nested", "FP-4", "subtask", "epic"),
            work_item("peer", "FP-5", "task", "second"),
        ],
        "activity": [],
        "preservedField": {"customSetting": True},
    }


def perform(snapshot, action_type, **fields):
    return apply_action(snapshot, {"type": action_type, **fields})


class WorkspaceActionsTest(unittest.TestCase):
    def test_move_keeps_descendants_order_notes_and_project_history(self):
        original = seed_data()
        commented = perform(original, "addComment", id="nested", body="Keep this note")
        moved = perform(commented, "moveItem", id="epic", parentId="second", beforeId="peer")
        self.assertEqual([item["id"] for item in moved["items"] if item["parentId"] == "second"], ["epic", "peer"])
        self.assertEqual(next(item for item in moved["items"] if item["id"] == "nested"), commented["items"][3])
        self.assertEqual(moved["activity"][0]["projectIds"], ["first", "second"])
        self.assertEqual(moved["activity"][1]["projectIds"], ["first"])
        self.assertEqual(original["items"][3]["comments"], [])
        self.assertEqual(moved["preservedField"], original["preservedField"])

        promoted = perform(moved, "moveItem", id="nested", parentId=None, beforeId="first")
        self.assertEqual([item["id"] for item in promoted["items"] if item["parentId"] is None], ["nested", "first", "second"])
        self.assertEqual(promoted["items"][0]["key"], "FP-4")

    def test_rejects_cycles_invalid_siblings_and_malformed_values(self):
        snapshot = seed_data()
        for action in [
            {"type": "moveItem", "id": "first", "parentId": "nested"},
            {"type": "moveItem", "id": "epic", "parentId": "first", "beforeId": "peer"},
            {"type": "moveItem", "id": "epic"},
            {"type": "updateItem", "id": "epic", "patch": {"kind": []}},
            {"type": "updateItem", "id": "epic", "patch": {"dueDate": "2026-02-30"}},
            {"type": "updateItem", "id": "epic", "patch": {"parentId": None}},
        ]:
            with self.subTest(action=action), self.assertRaises(WorkspaceError):
                apply_action(snapshot, action)
        self.assertEqual(snapshot, seed_data())

    def test_cascade_deletion_retires_issue_key_and_records_original_project(self):
        snapshot = seed_data()
        snapshot["items"].append(work_item("last", "FP-6", "project", "nested"))
        snapshot = perform(snapshot, "deleteItem", id="epic")
        self.assertEqual([item["id"] for item in snapshot["items"]], ["first", "second", "peer"])
        self.assertEqual(snapshot["activity"][0]["projectIds"], ["first"])
        snapshot = perform(snapshot, "createItem", item={"title": "New project", "kind": "project", "parentId": "peer"})
        self.assertEqual(snapshot["items"][-1]["key"], "FP-7")
        self.assertEqual(snapshot["items"][-1]["parentId"], "peer")

    def test_updates_configuration_and_clears_optional_item_fields(self):
        snapshot = perform(seed_data(), "saveStatus", id="todo", name="Queued", color="#AABBCC")
        snapshot = perform(snapshot, "saveStatus", name="Doing", color="#010203")
        snapshot = perform(snapshot, "saveMember", id="owner", name="Maya Lee Chen", color="#334455")
        snapshot = perform(snapshot, "saveMember", name="Jordan", color="#123456")
        snapshot = perform(snapshot, "updateWorkspace", name="Desktop team")
        snapshot = perform(snapshot, "updateItem", id="epic", patch={"assigneeId": None, "dueDate": None, "startDate": None, "kind": "task"})
        self.assertEqual(snapshot["statuses"][0], {"id": "todo", "name": "Queued", "color": "#aabbcc"})
        self.assertEqual(snapshot["members"][0]["initials"], "MC")
        self.assertEqual(snapshot["members"][1]["initials"], "JO")
        self.assertEqual(snapshot["workspace"]["name"], "Desktop team")
        self.assertEqual(snapshot["items"][0]["assigneeId"], "owner")
        updated = snapshot["items"][2]
        self.assertEqual((updated["parentId"], updated["statusId"], updated["kind"]), ("first", "todo", "task"))
        for field in ("assigneeId", "startDate", "dueDate"):
            self.assertIsNone(updated[field])
        validate_snapshot(snapshot)

    def test_assignee_contact_details_are_optional_and_can_be_cleared(self):
        snapshot = perform(
            seed_data(), "saveMember", name="Avery Example", color="#123456",
            employeeCode=" 00014 ", mobile=" +91 (123) 456-7890 ", email=" user@example.com ",
        )
        member = snapshot["members"][-1]
        self.assertEqual(member["employeeCode"], "00014")
        self.assertEqual(member["mobile"], "+91 (123) 456-7890")
        self.assertEqual(member["email"], "user@example.com")
        revised = perform(snapshot, "saveMember", id=member["id"], name="Avery Updated", color="#123456", mobile=" ")
        self.assertEqual(revised["members"][-1], {**member, "name": "Avery Updated", "initials": "AU", "mobile": ""})
        self.assertNotIn("employeeCode", revised["members"][0])

    def test_member_details_reject_nontext_and_oversized_strings(self):
        for key, value in (("employeeCode", 214), ("mobile", None), ("email", "x" * 321)):
            with self.subTest(key=key):
                with self.assertRaises(WorkspaceError):
                    perform(seed_data(), "saveMember", id="owner", name="Avery Park", color="#456789", **{key: value})
                snapshot = seed_data()
                snapshot["members"][0][key] = value
                with self.assertRaises(WorkspaceError):
                    validate_snapshot(snapshot)


class JsonWorkspaceRepositoryTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="flowpilot-desktop-test-")
        self.addCleanup(directory.cleanup)
        self.seed = Path(directory.name) / "legacy.json"
        self.data = Path(directory.name) / "desktop" / "workspace.json"
        self.seed.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.repo = JsonWorkspaceRepository(self.data, self.seed)

    def test_initializes_once_from_seed_and_persists_revisions_without_mutating_seed(self):
        self.assertEqual(self.repo.read(), seed_data())
        changed = self.repo.transact(0, lambda current: perform(current, "updateWorkspace", name="Desktop"))
        self.assertEqual(changed["revision"], 1)
        original = json.loads(self.seed.read_text(encoding="utf-8"))
        self.assertEqual(original, seed_data())
        self.seed.write_text("{}", encoding="utf-8")
        self.assertEqual(JsonWorkspaceRepository(self.data, self.seed).read(), changed)
        with self.assertRaises(RevisionConflict) as stale:
            self.repo.transact(0, lambda _: self.fail("Stale transform ran"))
        self.assertEqual(stale.exception.code, "revision_conflict")
        self.assertEqual(stale.exception.current_revision, 1)

    def test_polling_skips_an_unchanged_file_and_sees_other_writers(self):
        self.repo.read()  # Creates the file from the seed.
        self.repo.read()
        with patch("flowpilot_desktop.core.repository._read_json", side_effect=AssertionError("decoded")):
            self.assertIsNone(self.repo.read_if_changed(0))
        other = JsonWorkspaceRepository(self.data, None)
        saved = other.transact(0, lambda current: perform(current, "updateWorkspace", name="Elsewhere"))
        self.assertEqual(self.repo.read_if_changed(0), saved)
        self.assertIsNone(self.repo.read_if_changed(1))
        self.assertEqual(self.repo.read_if_changed(0), saved)
        self.data.write_text("{damaged", encoding="utf-8")
        with self.assertRaises(WorkspaceError):
            self.repo.read_if_changed(1)
        self.data.unlink()
        with self.assertRaises(WorkspaceError):
            other.read_if_changed(1)

    def test_assignee_details_persist_in_saved_workspace_and_portable_export(self):
        self.repo.read()
        details = {"employeeCode": "0007", "mobile": "+44 1632 960000", "email": "assignee@example.com"}
        updated = self.repo.transact(
            0, lambda current: perform(current, "saveMember", id="owner", name="Avery Park", color="#456789", **details),
        )
        saved = JsonWorkspaceRepository(self.data, self.seed).read()
        self.assertEqual(saved, updated)
        self.assertEqual({key: saved["members"][0].get(key) for key in details}, details)
        portable = self.data.with_name("portable.json")
        export_workspace(portable, saved, {})
        restored, _ = read_workspace_export(portable)
        self.assertEqual(restored, saved)

    def test_rejects_damaged_persisted_records_without_overwriting(self):
        self.repo.read()
        invalid_values = ["{invalid json"]
        for field, value in (("dueDate", "not-a-date"), ("comments", [None]), ("parentId", "nested")):
            invalid = deepcopy(seed_data())
            invalid["items"][0][field] = value
            invalid_values.append(json.dumps(invalid))
        invalid = seed_data()
        invalid["activity"] = [None]
        invalid_values.append(json.dumps(invalid))

        for damaged in invalid_values:
            with self.subTest(damaged=damaged[:45]):
                self.data.write_text(damaged, encoding="utf-8")
                with self.assertRaises(WorkspaceError):
                    self.repo.read()
                self.assertEqual(self.data.read_text(encoding="utf-8"), damaged)

    def test_independent_processes_cannot_overwrite_the_same_revision(self):
        self.repo.read()
        script = """
import sys
import time
from flowpilot_desktop.core import JsonWorkspaceRepository, RevisionConflict

def transform(state):
    time.sleep(0.4)
    state['workspace']['name'] = sys.argv[3]
    return state

try:
    JsonWorkspaceRepository(sys.argv[1], sys.argv[2]).transact(0, transform)
except RevisionConflict:
    print('conflict')
else:
    print('saved')
"""
        children = [
            subprocess.Popen([sys.executable, "-c", script, str(self.data), str(self.seed), name],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            for name in ("First", "Second")
        ]
        try:
            results = []
            for child in children:
                output, errors = child.communicate(timeout=10)
                self.assertEqual(child.returncode, 0, errors)
                results.append(output.strip())
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                    child.communicate()
        self.assertCountEqual(results, ["saved", "conflict"])
        self.assertEqual(self.repo.read()["revision"], 1)

    @unittest.skipUnless(os.name == "nt", "Windows file share behavior")
    def test_store_retries_replacement_until_windows_reader_releases_file(self):
        self.repo.read()
        with ThreadPoolExecutor(max_workers=1) as executor:
            # A normal Windows Python file handle shares reads and writes without sharing deletion.
            with self.data.open("rb") as locked_workspace:
                commit = executor.submit(self.repo.transact, 0, lambda snapshot: perform(snapshot, "updateWorkspace", name="Unlocked"))
                deadline = monotonic() + 5
                temp_pattern = f".{self.data.name}.*.tmp"
                while not list(self.data.parent.glob(temp_pattern)) and not commit.done() and monotonic() < deadline:
                    sleep(0.01)
                with self.assertRaises(TimeoutError):
                    commit.result(timeout=0.25)
                self.assertEqual(json.load(locked_workspace)["revision"], 0)
            self.assertEqual(commit.result(timeout=5)["revision"], 1)
        self.assertEqual(self.repo.read()["workspace"]["name"], "Unlocked")


if __name__ == "__main__":
    unittest.main()
