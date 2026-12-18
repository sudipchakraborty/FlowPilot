import json
import unittest
from datetime import date
from unittest.mock import Mock, patch

from flowpilot_desktop.core import apply_action
from flowpilot_desktop.offline.assistant import answer_question, ask_local_model
from flowpilot_desktop.offline.commands import parse_command
from tests.test_core import seed_data


class OfflineToolsTest(unittest.TestCase):
    def setUp(self):
        self.snapshot = seed_data()
        self.item = self.snapshot["items"][0]
        self.key = self.item["key"]

    def test_console_reuses_workspace_actions(self):
        create = parse_command('create project "Control cabinet"', self.snapshot)
        snapshot = apply_action(self.snapshot, create.action)
        self.assertEqual(snapshot["items"][-1]["title"], "Control cabinet")
        rename = parse_command(f'rename {self.key} "Updated title"', snapshot)
        self.assertEqual(apply_action(snapshot, rename.action)["items"][0]["title"], "Updated title")
        child = parse_command(f'create task "Check supply" under {self.key}', snapshot)
        self.assertEqual(child.action["item"]["parentId"], self.item["id"])

    def test_delete_resolves_item_without_creating_an_executable_action(self):
        delete = parse_command(f"delete {self.key.lower()}", self.snapshot)
        self.assertEqual(delete.delete_id, self.item["id"])
        self.assertIsNone(delete.action)

    def test_console_treats_shell_syntax_as_data(self):
        command = parse_command('create project "Cabinet; shutdown.exe"', self.snapshot)
        self.assertEqual(command.action["item"]["title"], "Cabinet; shutdown.exe")
        with self.assertRaisesRegex(ValueError, "Unknown command"):
            parse_command("shutdown.exe /s", self.snapshot)

    def test_prabha_uses_saved_dates_and_explicit_issues(self):
        self.item["dueDate"] = "2025-11-30"
        self.item["isIssue"] = True
        today = date(2025, 12, 4)
        self.assertIn(self.key, answer_question("What is overdue?", self.snapshot, today=today))
        self.assertIn(self.key, answer_question("Show open issues", self.snapshot, today=today))
        self.assertIn(self.item["title"], answer_question(f"Summarize {self.key}", self.snapshot, today=today))
        self.assertIn("open", answer_question("Show project progress", self.snapshot, today=today))

    def test_issue_flag_round_trips_through_normal_item_action(self):
        updated = apply_action(self.snapshot, {
            "type": "updateItem", "id": self.item["id"], "patch": {"isIssue": True},
        })
        self.assertIs(updated["items"][0]["isIssue"], True)
        with self.assertRaisesRegex(Exception, "issue flag"):
            apply_action(updated, {
                "type": "updateItem", "id": self.item["id"], "patch": {"isIssue": "yes"},
            })

    @patch("flowpilot_desktop.offline.assistant.HTTPConnection")
    def test_prabha_calls_only_the_local_chat_endpoint_with_workspace_context(self, connect):
        connection = connect.return_value
        tags = Mock(status=200)
        tags.read.return_value = b'{"models":[{"name":"local-model:1","size":10000}]}'
        message = Mock(status=200)
        message.read.return_value = b'{"message":{"content":"Start by looking at FP-1."}}'
        connection.getresponse.side_effect = (tags, message)

        self.assertEqual(ask_local_model("local-model:1", "What should I check?", self.snapshot),
                         "Start by looking at FP-1.")
        connect.assert_called_once_with("127.0.0.1", 11434, timeout=60)
        first, second = connection.request.call_args_list
        self.assertEqual(first.args, ("GET", "/api/tags"))
        self.assertEqual(second.args[:2], ("POST", "/api/chat"))
        payload = json.loads(second.args[2])
        self.assertFalse(payload["stream"])
        self.assertIn(self.key, payload["messages"][1]["content"])
        self.assertNotIn("tools", payload)
