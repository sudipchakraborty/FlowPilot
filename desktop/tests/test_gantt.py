"""Regression tests for the desktop Gantt calendar and navigation."""

import os
import unittest
from datetime import date

from PySide6.QtWidgets import QApplication

from flowpilot_desktop.views.gantt_model import CalendarWindow
from flowpilot_desktop.views.timeline_view import TimelineView


class GanttCalendarTest(unittest.TestCase):
    def test_partial_bars_are_clipped_and_one_day_is_inclusive(self):
        origin = date(2026, 12, 3).toordinal()
        calendar = CalendarWindow(origin, 10)
        self.assertEqual(calendar.bar_span(origin - 3, origin), (0.0, 0.1))
        self.assertEqual(calendar.bar_span(origin + 9, origin + 15), (0.9, 1.0))
        self.assertIsNone(calendar.bar_span(origin + 10, origin + 15))

    def test_month_ticks_follow_real_month_boundaries(self):
        origin = date(2026, 1, 20).toordinal()
        calendar = CalendarWindow(origin, 145)
        ticks = calendar.ticks(4)
        self.assertEqual(ticks, (
            (origin, "Jan 2026"),
            (date(2026, 3, 1).toordinal(), "Mar 2026"),
            (date(2026, 5, 1).toordinal(), "May 2026"),
        ))


class GanttViewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def test_zoom_pans_the_date_range_and_leaves_unscheduled_items_available(self):
        items = [
            {"id": "start", "title": "Design", "key": "FP-1", "kind": "task", "parentId": None,
             "startDate": "2026-12-03", "dueDate": "2026-12-03", "statusId": "open"},
            {"id": "end", "title": "Release", "key": "FP-2", "kind": "task", "parentId": None,
             "startDate": "2027-03-03", "dueDate": "2027-03-08", "statusId": "open"},
            {"id": "later", "title": "Follow up", "key": "FP-3", "kind": "task", "parentId": None,
             "startDate": None, "dueDate": None, "statusId": "open"},
        ]
        view = TimelineView()
        self.addCleanup(view.close)
        view.refresh(items, {item["id"]: item for item in items}, {"open": {"color": "#873CBE"}})
        self.assertIn("03 Dec 2026", view.date_range.text())
        self.assertIn("08 Mar 2027", view.date_range.text())
        self.assertFalse(view.date_scroll.isVisibleTo(view))

        view.scale.setCurrentIndex(view.scale.findData(14))
        self.assertTrue(view.date_scroll.isVisibleTo(view))
        view.date_scroll.setValue(view.date_scroll.maximum())
        self.assertIn("23 Feb 2027", view.date_range.text())
        self.assertIn("08 Mar 2027", view.date_range.text())
        group = view.tree.topLevelItem(2)
        self.assertEqual(group.text(0), "Unscheduled (1)")
        self.assertEqual(group.child(0).text(0), "Follow up")
