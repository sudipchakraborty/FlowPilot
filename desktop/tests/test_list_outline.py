"""! Portable saved-note hierarchy, preserving list kinds and text across edits."""

import unittest

from flowpilot_desktop.core import WorkspaceError
from flowpilot_desktop.core.comment_text import edit_line, reorder_line, set_checkbox
from flowpilot_desktop.core.line_selection import level_change, revise_lines, selected_text
from flowpilot_desktop.core.list_outline import change_level
from flowpilot_desktop.core.note_entries import note_entries


class OutlineTests(unittest.TestCase):
    def test_two_levels_and_sibling_counters_round_trip_without_changing_other_groups(self):
        original = "1. Start\r\n2. Work\n3. Check\r\n4. Finish\n\n7. Ref\n9. Other"
        children = change_level(original, [1, 2])
        self.assertEqual(children, "1. Start\r\n\t1.1. Work\n\t1.2. Check\r\n2. Finish\n\n7. Ref\n9. Other")
        grandchild = change_level(children, [2])
        self.assertEqual(grandchild, children.replace("\t1.2.", "\t\t1.1.1."))
        self.assertEqual(change_level(grandchild, [2], outdent=True), children)
        self.assertEqual(change_level(children, [1, 2], outdent=True), original)
        self.assertEqual(change_level("9. A\n10. B\n11. C", [1]), "9. A\n\t9.1. B\n10. C")

    def test_disjoint_children_nest_under_their_own_parents(self):
        original = "1. Parent\n2. Child\n3. Next\n4. Another"
        nested = change_level(original, [3, 1])
        self.assertEqual(nested, "1. Parent\n\t1.1. Child\n2. Next\n\t2.1. Another")
        self.assertEqual(change_level(nested, [1, 3], outdent=True), original)
        self.assertEqual(change_level(nested, [2, 3]),
                         "1. Parent\n\t1.1. Child\n\t1.2. Next\n\t\t1.2.1. Another")

    def test_mixed_lines_keep_markers_when_nested_edited_and_copied(self):
        original = "Header\n- Bullet\n- [X] Finished\nPlain\nEnd"
        nested = change_level(original, [1, 2, 3])
        self.assertEqual(nested, "Header\n\t- Bullet\n\t- [X] Finished\n\tPlain\nEnd")
        self.assertEqual(set_checkbox(nested, 2, False), nested.replace("[X]", "[ ]"))
        self.assertEqual(edit_line(nested, 1, "Changed"), nested.replace("Bullet", "Changed"))
        self.assertEqual(edit_line(nested, 3, "Changed"), nested.replace("Plain", "Changed"))
        notes = [{"id": "n", "body": nested, "noteDate": "2026-12-23"}]
        self.assertEqual(selected_text(notes, [("n", 1), ("n", 2)], markers=True), "\t- Bullet\n\t- [X] Finished")
        self.assertEqual(change_level(nested, [1, 2, 3], outdent=True), original)

    def test_invalid_selection_does_not_attach_across_blanks_or_another_update(self):
        body = "1. Parent\n\t1.1. Child\n2. Next\n\n1. New"
        for rows in ([], [0], [1], [3], [4], [2, 4], [-1], [5]):
            with self.subTest(rows=rows):
                self.assertIsNone(change_level(body, rows))
        self.assertIsNone(change_level(body, [2], outdent=True))
        notes = [{"id": "a", "body": body}, {"id": "b", "body": body}]
        self.assertFalse(level_change(notes, [("a", 2), ("b", 2)]))

    def test_dragging_a_parent_keeps_descendants_and_renumbers_both_levels(self):
        body = "1. A\n\t1.1. B\n\t1.2. C\n2. D\n\t2.1. E\n3. F"
        moved = reorder_line(body, 0, 3)
        self.assertEqual(moved, "1. D\n\t1.1. E\n2. A\n\t2.1. B\n\t2.2. C\n3. F")
        self.assertEqual(reorder_line(moved, 2, 0), body)
        self.assertEqual(reorder_line(body, 2, 1), "1. A\n\t1.1. C\n\t1.2. B\n2. D\n\t2.1. E\n3. F")
        with self.assertRaises(WorkspaceError):
            reorder_line(body, 0, 1)

    def test_selected_report_and_replacement_keep_the_full_subnumber(self):
        notes = [{"id": "n", "body": "1. A\n\t1.1. B\n\t1.2. C\n2. End", "noteDate": "2026-12-23"}]
        replaced = revise_lines(notes, [("n", 2)], "Check")
        self.assertEqual(next(note_entries({"comments": replaced}, selected={("n", 2)}))[2], "\t1.2. Check")
        removed = revise_lines(replaced, [("n", 1)])
        self.assertEqual(removed[0]["body"], "1. A\n\t1.1. Check\n2. End")

    def test_removing_a_parent_promotes_all_surviving_children_together(self):
        body = "1. A\n\t1.1. B\n\t1.2. C\n\t\t1.2.1. Detail\n2. D"
        remaining = revise_lines([{"id": "n", "body": body}], [("n", 0)])
        self.assertEqual(remaining[0]["body"], "1. B\n2. C\n\t2.1. Detail\n3. D")
        body = "1. Intro\n2. Demo\n\t2.1. B\n\t2.2. C\n3. Final"
        self.assertEqual(reorder_line(body, 0, 2), "1. Demo\n\t1.1. B\n\t1.2. Intro\n\t1.3. C\n2. Final")
