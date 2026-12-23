"""! Inclusive date selection and validation for saved updates."""

import os
import unittest

from PySide6.QtCore import QDate, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

from flowpilot_desktop.date_range import DateRangeDialog


class DateRangeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def dialog(self, days=("2027-01-01", "2026-12-23", "2027-01-01")):
        dialog = DateRangeDialog(iter(days))
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        return dialog

    def test_full_range_and_single_day_count_all_matching_updates(self):
        dialog = self.dialog()
        self.assertEqual(dialog.start.value(), "23.12.2026")
        self.assertEqual(dialog.end.value(), "01.01.2027")
        self.assertIn("3 saved updates", dialog.count.text())
        self.assertTrue(dialog.submit.isEnabled())
        dialog.start.calendar.clicked.emit(QDate(2027, 1, 1))
        self.assertEqual(dialog.date_range(), ("2027-01-01", "2027-01-01"))
        self.assertIn("2 saved updates", dialog.count.text())
        dialog.submit.click()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_invalid_reversed_or_unmatched_dates_prevent_export_until_corrected(self):
        dialog = self.dialog()
        for start, end, reason in [
            ("", "01.01.2027", "DD.MM.YYYY"),
            ("23.12.2026", "29.02.2027", "DD.MM.YYYY"),
            ("01.01.2027", "23.12.2026", "before"),
            ("24.12.2026", "31.12.2026", "No saved updates"),
        ]:
            with self.subTest(start=start, end=end):
                dialog.start.set_value(start)
                dialog.end.set_value(end)
                self.assertFalse(dialog.submit.isEnabled())
                self.assertTrue(dialog.feedback.isVisible())
                self.assertIn(reason, dialog.feedback.text())
                QTest.keyClick(dialog.end.editor, Qt.Key.Key_Return)
                self.assertTrue(dialog.isVisible())
        dialog.start.editor.selectAll()
        QTest.keyClicks(dialog.start.editor, "23.12.2026")
        self.assertFalse(dialog.feedback.isVisible())
        self.assertIn("1 saved update", dialog.count.text())
        self.assertTrue(dialog.submit.isEnabled())
        QTest.keyClick(dialog.start.editor, Qt.Key.Key_Return)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.date_range(), ("2026-12-23", "2026-12-31"))

    def test_cancel_and_empty_history_do_not_accept(self):
        dialog = self.dialog(["2024-02-29"])
        self.assertTrue(dialog.submit.isEnabled())
        next(b for b in dialog.findChildren(QPushButton) if b.text() == "Cancel").click()
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        empty = self.dialog([])
        self.assertFalse(empty.submit.isEnabled())
        self.assertIn("No saved updates", empty.feedback.text())
