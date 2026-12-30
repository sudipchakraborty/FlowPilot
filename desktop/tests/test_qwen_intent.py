"""! Resolve untrusted local model output against a disposable FlowPilot workspace."""

import unittest
from datetime import date

from flowpilot_desktop.core import apply_action
from flowpilot_desktop.offline.intents import resolve_intent
from tests.test_core import seed_data


class QwenIntentTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = seed_data()

    def resolve(self, request, action, target="", value="", *, project_id=None):
        data = {"action": action, "target": target, "value": value}
        return resolve_intent(data, request, self.snapshot, project_id, today=date(2026, 12, 31))

    def test_creation_defaults_and_explicit_parents_use_workspace_ids(self):
        for kind, target, parent in (("project", "", None), ("task", "", "first"),
                                     ("task", "Second", "second"), ("epic", "FP-2", "second"),
                                     ("subtask", "FP-5", "peer")):
            with self.subTest(kind=kind, target=target):
                request = f"Please create a {kind} called Check wiring" + (f" under {target}" if target else "")
                command = self.resolve(request, f"create_{kind}", target, "Check wiring", project_id="first")
                saved = apply_action(self.snapshot, command.action)["items"][-1]
                self.assertEqual((saved["kind"], saved["title"], saved["parentId"]), (kind, "Check wiring", parent))
        self.assertEqual(self.snapshot, seed_data())

    def test_edits_and_relative_date_resolve_to_single_field_patches(self):
        for request, action, value, field, resolved in (
            ("Rename FP-5 to Inspect panel", "rename", "Inspect panel", "title", "Inspect panel"),
            ("Assign FP-5 to Avery Park", "assign", "Avery Park", "assigneeId", "owner"),
            ("Change FP-5 status to To do", "status", "To do", "statusId", "todo"),
            ("Set FP-5 to urgent priority", "priority", "urgent", "priority", "urgent"),
            ("Make FP-5 due tomorrow", "due", "tomorrow", "dueDate", "2027-01-01"),
            ("Make FP-5 due tomorrow", "due", "due tomorrow", "dueDate", "2027-01-01"),
            ("Set FP-5 due 2027-03-01", "due", "2027-01-15", "dueDate", "2027-03-01"),
        ):
            with self.subTest(action=action):
                command = self.resolve(request, action, "FP-5", value)
                self.assertEqual(command.action, {"type": "updateItem", "id": "peer", "patch": {field: resolved}})

    def test_move_to_project_and_workspace_root(self):
        for destination, parent in (("FP-1", "first"), ("root", None)):
            command = self.resolve(f"Move FP-5 to {destination}", "move", "FP-5", destination)
            moved = apply_action(self.snapshot, command.action)
            self.assertEqual(next(row["parentId"] for row in moved["items"] if row["id"] == "peer"), parent)

    def test_notes_reach_the_correct_history(self):
        for action, target, field in (("comment", "FP-5", "comments"), ("progress", "FP-1", "comments"),
                                      ("pending", "FP-1", "pendingTasks")):
            with self.subTest(action=action):
                cmd = self.resolve(f"Add {action} to {target}: Test supply", action, target, "Test supply")
                item = next(row for row in apply_action(self.snapshot, cmd.action)["items"] if row["key"] == target)
                self.assertEqual(item[field][-1]["body"], "Test supply")

    def test_queries_and_opening_are_read_only(self):
        for kind, key in (("items", "FP-3"), ("tasks", "FP-5"), ("projects", "FP-1")):
            command = self.resolve(f"List all {kind}", f"list_{kind}")
            self.assertIn(key, command.output)
            self.assertFalse(command.changes_workspace)
        scoped = self.resolve("Show items under FP-1", "list_items", "FP-1")
        self.assertIn("FP-4", scoped.output)
        self.assertNotIn("FP-5", scoped.output)
        self.assertTrue(self.resolve("Show help", "help").output)
        self.assertEqual(self.resolve("Open project FP-2", "open", "FP-2").project_id, "second")
        self.assertEqual(self.resolve("Open task FP-5", "open", "FP-5").open_id, "peer")

    def test_delete_only_identifies_a_target_for_existing_confirmation_dialogs(self):
        command = self.resolve("Delete project FP-1", "delete", "FP-1")
        self.assertEqual(command.delete_id, "first")
        self.assertIsNone(command.action)

    def test_explicit_progress_text_stays_a_note_when_the_model_labels_it_as_a_status(self):
        command = self.resolve("Add a progress update to FP-1: Drawings approved", "status", "FP-1", "Approved")
        self.assertEqual(command.action, {"type": "addComment", "id": "first", "body": "Drawings approved"})

    def test_omitted_parent_and_reversed_move_never_reach_a_preview(self):
        with self.assertRaises(ValueError):
            self.resolve("Create task Check under FP-2", "create_task", "", "Check", project_id="first")
        with self.assertRaises(ValueError):
            self.resolve("Move FP-5 under FP-1", "move", "FP-1", "FP-5")

    def test_only_exact_schema_and_workspace_verbs_are_accepted(self):
        intent = {"action": "delete", "target": "FP-1", "value": ""}
        for data in (None, [intent], {"action": "delete", "target": "FP-1"}, {**intent, "value": None},
                     {**intent, "confirmation": "FP-1"}, {**intent, "action": "deleteItem"},
                     {**intent, "action": "unknown"}, {**intent, "action": "shell"}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                resolve_intent(data, "Delete project FP-1", self.snapshot)

    def test_rejects_missing_ambiguous_or_invented_references_and_invalid_values(self):
        self.snapshot["items"][1]["title"] = "First"
        self.snapshot["members"].append({**self.snapshot["members"][0], "id": "other"})
        for args in (
            ("Open First", "open", "First"),
            ("Open FP-99", "open", "FP-99"),
            ("Delete FP-12", "delete", "FP-1"),
            ("Rename FP-1 to Site plan", "rename", "FP-2", "Site plan"),
            ("Create project Site plan", "create_project", "", "Invented title"),
            ("Comment on FP-1: Ready", "comment", "FP-1", "Invented note"),
            ("Move FP-5 under FP-1", "move", "FP-5", "FP-2"),
            ("Assign FP-5 to Unknown", "assign", "FP-5", "Unknown"),
            ("Assign FP-5 to Avery Park", "assign", "FP-5", "Avery Park"),
            ("Set FP-5 to extreme priority", "priority", "FP-5", "extreme"),
            ("Add pending task to FP-5: Check title", "pending", "FP-5", "Check title"),
            ("Set FP-5 due 2027-02-29", "due", "FP-5", "2027-02-29"),
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.resolve(*args)
