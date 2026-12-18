"""Regression checks for the project dependency network and PERT calculations."""

import unittest

from .pert_model import build_pert_plan


def _work(item_id, predecessors=(), **fields):
    return {"id": item_id, "title": item_id.capitalize(), "predecessorIds": list(predecessors), **fields}


class PertModelTest(unittest.TestCase):
    def test_pert_weights_and_dated_spans_determine_critical_path_in_a_branch(self):
        design = _work("design", pertEstimate={"optimistic": 1, "mostLikely": 3, "pessimistic": 7})
        build = _work("build", ["design"], startDate="2026-12-03", dueDate="2026-12-04")
        review = _work("review", ["design"], startDate="2026-12-03", dueDate="2026-12-03")
        release = _work("release", ["build", "review"],
                        pertEstimate={"optimistic": 0, "mostLikely": 0, "pessimistic": 0})
        items = [release, build, design, review]

        plan = build_pert_plan(items, {item["id"]: item for item in items})
        nodes = {node.item_id: node for node in plan.nodes}
        self.assertEqual(plan.duration_units, 32)
        self.assertEqual(nodes["design"].duration_units, 20)
        self.assertEqual(nodes["build"].duration_units, 12)
        self.assertEqual(nodes["review"].slack_units, 6)
        self.assertEqual(nodes["release"].start_units, 32)
        self.assertEqual({(edge.source_id, edge.target_id) for edge in plan.links if edge.critical}, {
            ("design", "build"), ("build", "release"),
        })

    def test_external_and_unestimated_work_stays_visible_without_guessing_a_critical_path(self):
        external = _work("external")
        task = _work("task", ["external"], dueDate="2026-12-04")

        plan = build_pert_plan([task], {item["id"]: item for item in (external, task)})
        nodes = {node.item_id: node for node in plan.nodes}
        self.assertTrue(nodes["external"].external)
        self.assertEqual(nodes["external"].title, "External")
        self.assertEqual(nodes["task"].level, 1)
        self.assertIsNone(nodes["task"].duration_units)
        self.assertIsNone(plan.duration_units)
        self.assertEqual([(edge.source_id, edge.target_id) for edge in plan.links], [("external", "task")])

    def test_cyclic_input_reports_the_cycle_even_outside_a_validated_repository(self):
        a = _work("a", ["b"])
        b = _work("b", ["a"])
        plan = build_pert_plan([a, b], {"a": a, "b": b})
        self.assertTrue(plan.cyclic)
        self.assertIsNone(plan.duration_units)
        self.assertEqual({node.item_id for node in plan.nodes}, {"a", "b"})
