"""Regression checks for hierarchy and date presentation."""

import unittest
from datetime import date

if __package__:
    from .view_model import arranged_rows, drop_destination, project_rows, scheduled_rows, sibling_moves, tree_drop
else:
    from view_model import arranged_rows, drop_destination, project_rows, scheduled_rows, sibling_moves, tree_drop


class ViewModelTest(unittest.TestCase):
    def setUp(self):
        self.project = {"id": "project", "parentId": None}
        self.epic = {"id": "epic", "parentId": "project"}
        self.task = {"id": "task", "parentId": "epic"}
        self.other = {"id": "other", "parentId": None}
        self.by_id = {item["id"]: item for item in (self.project, self.epic, self.task, self.other)}

    def test_rows_attach_to_closest_visible_ancestor_in_source_order(self):
        displayed = [self.task, self.other, self.project]
        rows = arranged_rows(displayed, self.by_id)
        self.assertEqual([(item["id"], parent) for item, parent in rows], [
            ("other", None), ("project", None), ("task", "project"),
        ])

    def test_drop_before_uses_the_actual_parent_even_when_it_is_filtered_out(self):
        self.assertEqual(drop_destination("other", "task", "before", self.by_id), ("epic", "task"))

    def test_project_rows_show_nested_work_and_promote_projects_under_unlisted_work(self):
        nested = {"id": "nested", "parentId": "task"}
        detached = {"id": "detached", "parentId": "other"}
        by_id = {**self.by_id, "nested": nested, "detached": detached}
        rows = project_rows([self.project, nested, detached], by_id)
        self.assertEqual([(item["id"], parent) for item, parent in rows], [
            ("project", None), ("epic", "project"), ("task", "epic"),
            ("nested", "task"), ("detached", None),
        ])

    def test_drop_inside_prevents_cycles_and_root_drop_promotes(self):
        self.assertIsNone(drop_destination("project", "task", "inside", self.by_id))
        self.assertIsNone(drop_destination("epic", "task", "before", self.by_id))
        self.assertEqual(drop_destination("task", None, "root", self.by_id), (None, None))
        self.assertEqual(drop_destination("task", "other", "inside", self.by_id), ("other", None))

    def test_row_drop_reorders_siblings_at_the_target_position(self):
        by_id = {
            **self.by_id,
            "hidden-root": {"id": "hidden-root", "parentId": None},
            "second-epic": {"id": "second-epic", "parentId": "project"},
        }

        self.assertEqual(tree_drop("project", "other", by_id), ((None, "hidden-root"), "after"))
        self.assertEqual(tree_drop("other", "project", by_id), ((None, "project"), "before"))
        self.assertEqual(tree_drop("epic", "second-epic", by_id), (("project", None), "after"))

    def test_tree_drop_can_explicitly_nest_or_insert_before(self):
        self.assertEqual(tree_drop("project", "other", self.by_id, insert_before=True), ((None, "other"), "before"))
        self.assertEqual(
            tree_drop("project", "other", self.by_id, force_nest=True, insert_before=True),
            (("other", None), "inside"),
        )
        self.assertEqual(tree_drop("other", "task", self.by_id), (("task", None), "inside"))
        self.assertEqual(tree_drop("other", "task", self.by_id, insert_before=True), (("epic", "task"), "before"))

    def test_tree_drop_rejects_missing_target_self_and_descendant(self):
        self.assertEqual(tree_drop("project", "missing", self.by_id), (None, None))
        self.assertEqual(tree_drop("project", "project", self.by_id), (None, None))
        self.assertEqual(tree_drop("project", "task", self.by_id), (None, None))
        self.assertEqual(tree_drop("project", "task", self.by_id, insert_before=True), (None, None))

    def test_sibling_moves_use_the_same_parent_even_when_other_rows_are_interleaved(self):
        by_id = {
            **self.by_id,
            "second-epic": {"id": "second-epic", "parentId": "project"},
            "last-project": {"id": "last-project", "parentId": None},
            "third-epic": {"id": "third-epic", "parentId": "project"},
        }

        self.assertEqual(sibling_moves("project", by_id), (None, (None, "last-project")))
        self.assertEqual(sibling_moves("other", by_id), ((None, "project"), (None, None)))
        self.assertEqual(sibling_moves("last-project", by_id), ((None, "other"), None))
        self.assertEqual(sibling_moves("epic", by_id), (None, ("project", "third-epic")))
        self.assertEqual(sibling_moves("second-epic", by_id),
                         (("project", "epic"), ("project", None)))
        self.assertEqual(sibling_moves("third-epic", by_id), (("project", "second-epic"), None))
        self.assertEqual(sibling_moves("task", by_id), (None, None))
        self.assertEqual(sibling_moves("missing", by_id), (None, None))

    def test_sibling_moves_skip_hidden_rows_but_keep_the_saved_insertion_boundary(self):
        by_id = {
            **self.by_id,
            "third-project": {"id": "third-project", "parentId": None},
            "hidden-tail": {"id": "hidden-tail", "parentId": None},
        }
        visible = {"project", "epic", "third-project"}

        self.assertEqual(sibling_moves("project", by_id, visible_ids=visible),
                         (None, (None, "hidden-tail")))
        self.assertEqual(sibling_moves("third-project", by_id, visible_ids=visible),
                         ((None, "project"), None))
        self.assertEqual(sibling_moves("epic", by_id, visible_ids=visible), (None, None))

    def test_date_only_timeline_keeps_one_ended_and_unscheduled_items(self):
        due = {"id": "due", "dueDate": "2026-12-03"}
        start = {"id": "start", "startDate": "2026-12-02"}
        undated = {"id": "undated", "dueDate": "not-a-date"}
        scheduled, unscheduled = scheduled_rows([due, start, undated])
        self.assertEqual(scheduled, [
            (start, date(2026, 12, 2), date(2026, 12, 2)),
            (due, date(2026, 12, 3), date(2026, 12, 3)),
        ])
        self.assertEqual(unscheduled, [undated])
