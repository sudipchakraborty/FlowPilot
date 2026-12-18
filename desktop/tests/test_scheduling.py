"""Regression tests for desktop scheduling fields and dependency integrity."""

import json
import os
import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from flowpilot_desktop.core import JsonWorkspaceRepository, WorkspaceError, apply_action, validate_snapshot
from flowpilot_desktop.editor import ItemDialog
from tests.test_core import seed_data


class ScheduleDataTest(unittest.TestCase):
    def test_schedule_is_saved_and_can_be_cleared_after_reopening(self):
        with tempfile.TemporaryDirectory(prefix="flowpilot-scheduling-") as folder:
            source = Path(folder) / "seed.json"
            destination = Path(folder) / "workspace.json"
            source.write_text(json.dumps(seed_data()), encoding="utf-8")
            repository = JsonWorkspaceRepository(destination, source)
            original = repository.read()
            estimate = {"optimistic": 2, "mostLikely": 4, "pessimistic": 12}
            scheduled = repository.transact(original["revision"], lambda state: apply_action(state, {
                "type": "createItem",
                "item": {
                    "title": "Deliver", "kind": "task", "parentId": "second",
                    "predecessorIds": ["epic", "peer"], "pertEstimate": estimate,
                },
            }))
            reopened = JsonWorkspaceRepository(destination, source)
            item = reopened.read()["items"][-1]
            self.assertEqual(item["predecessorIds"], ["epic", "peer"])
            self.assertEqual(item["pertEstimate"], estimate)
            cleared = reopened.transact(scheduled["revision"], lambda state: apply_action(state, {
                "type": "updateItem", "id": item["id"], "patch": {"predecessorIds": [], "pertEstimate": None},
            }))
            self.assertEqual(cleared["items"][-1]["predecessorIds"], [])
            self.assertIsNone(cleared["items"][-1].get("pertEstimate"))

    def test_invalid_predecessors_are_rejected_on_import_and_update(self):
        valid = seed_data()
        valid["items"][2]["predecessorIds"] = ["nested"]
        valid["items"][4]["predecessorIds"] = ["epic"]
        validate_snapshot(valid)
        for value in (["peer"], ["missing"], ["first", "first"], ["nested"], "first", [None]):
            with self.subTest(predecessors=value):
                with self.assertRaisesRegex(WorkspaceError, "[Pp]redecessor|[Dd]ependenc"):
                    apply_action(valid, {
                        "type": "updateItem", "id": "nested", "patch": {"predecessorIds": value},
                    })
                incoming = seed_data()
                incoming["items"][2]["predecessorIds"] = ["nested"]
                incoming["items"][4]["predecessorIds"] = ["epic"]
                incoming["items"][3]["predecessorIds"] = value
                with self.assertRaisesRegex(WorkspaceError, "[Pp]redecessor|[Dd]ependenc"):
                    validate_snapshot(incoming)

    def test_rejects_partial_or_invalid_estimates(self):
        snapshot = seed_data()
        for estimate in (
            {"optimistic": 1, "mostLikely": 2},
            {"optimistic": 3, "mostLikely": 1, "pessimistic": 4},
            {"optimistic": False, "mostLikely": 1, "pessimistic": 4},
            {"optimistic": -1, "mostLikely": 1, "pessimistic": 4},
        ):
            with self.subTest(estimate=estimate), self.assertRaisesRegex(WorkspaceError, "[Ee]stimate"):
                apply_action(snapshot, {"type": "updateItem", "id": "peer", "patch": {"pertEstimate": estimate}})

    def test_move_preserves_links_and_deleting_a_subtree_removes_incoming_references(self):
        snapshot = seed_data()
        snapshot["items"][-1]["predecessorIds"] = ["epic", "first", "nested"]
        moved = apply_action(snapshot, {"type": "moveItem", "id": "epic", "parentId": "second"})
        peer = next(item for item in moved["items"] if item["id"] == "peer")
        self.assertEqual(peer["predecessorIds"], ["epic", "first", "nested"])
        remaining = apply_action(moved, {"type": "deleteItem", "id": "epic"})
        self.assertEqual(remaining["items"][-1]["predecessorIds"], ["first"])
        validate_snapshot(remaining)
        self.assertEqual(snapshot["items"][-1]["predecessorIds"], ["epic", "first", "nested"])


class ScheduleEditorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def test_scheduling_tab_saves_predecessors_and_estimates_from_the_item_dialog(self):
        snapshot = seed_data()

        def dispatch(action):
            nonlocal snapshot
            snapshot = apply_action(snapshot, action)
            return snapshot

        dialog = ItemDialog(snapshot, dispatch, item_id="peer")
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.assertEqual(dialog.tabs.tabText(1), "Scheduling")
        dialog.tabs.setCurrentIndex(1)
        controls = dialog.scheduling
        predecessor = next(
            controls.predecessors.item(i) for i in range(controls.predecessors.count())
            if controls.predecessors.item(i).data(Qt.ItemDataRole.UserRole) == "nested"
        )
        predecessor.setCheckState(Qt.CheckState.Checked)
        controls.estimate_enabled.setChecked(True)
        for name, days in (("optimistic", "1"), ("mostLikely", "5"), ("pessimistic", "9")):
            controls.estimates[name].setText(days)
        dialog.save_button.click()
        saved = next(item for item in snapshot["items"] if item["id"] == "peer")
        self.assertEqual(saved["predecessorIds"], ["nested"])
        self.assertEqual(saved["pertEstimate"], {"optimistic": 1, "mostLikely": 5, "pessimistic": 9})
