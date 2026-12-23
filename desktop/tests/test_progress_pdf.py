"""Read and render generated project reports with Qt's PDF reader."""

import os
import re
import unittest

from PySide6.QtCore import QBuffer, QIODevice, QSize
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QApplication

from flowpilot_desktop.progress_pdf import render_progress_pdf


class ProgressPdfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def report(self, entries, title="Café & Station"):
        data = render_progress_pdf("FP-2", title, entries)
        self.assertTrue(data.startswith(b"%PDF-"))
        document = QPdfDocument()
        source = QBuffer(document)
        source.setData(data)
        self.assertTrue(source.open(QIODevice.OpenModeFlag.ReadOnly))
        document.load(source)
        self.assertEqual(document.status(), QPdfDocument.Status.Ready)
        return document

    def test_a4_report_preserves_entry_order_and_literal_text(self):
        entries = [
            ("21 Dec 2026, 18:15", "Approved <b>steel</b> & mesh\r\n- Install\n1. Verify\n2. Sign"),
            ("18 Dec 2026, 10:20", "- [x] Prepare\n- [ ] Review"),
        ]
        document = self.report(iter(entries))
        self.assertEqual(document.pageCount(), 1)
        self.assertEqual(document.pagePointSize(0).toSize(), QSize(595, 842))
        text = " ".join(document.getAllText(0).text().split())
        for token in ("Progress Info", "FP-2", "Café & Station", "Page 1"):
            self.assertIn(token, text)
        offsets = [text.index(t) for t in ("21 Dec 2026", "Approved <b>steel</b> & mesh", "Install",
                                            "1.", "Verify", "2.", "Sign", "18 Dec 2026", "Prepare", "Review")]
        self.assertEqual(offsets, sorted(offsets))

    def test_checked_and_open_boxes_render_differently(self):
        def render(flag):
            document = self.report([("21 Dec 2026", f"- [{flag}] Review")])
            self.assertIn("Review", document.getAllText(0).text())
            image = document.render(0, QSize(595, 842))
            self.assertFalse(image.isNull())
            return image

        self.assertNotEqual(render("x"), render(" "))

    def test_dated_entries_have_a_left_date_column_and_aligned_body_lines(self):
        document = self.report([
            ("18.12.2026:", "First line\nSecond line"),
            ("17.12.2026:", "1. Started\n2. Finished"),
            ("03 Dec 2026, 16:30", "Ordinary"),
        ])
        self.assertEqual(document.pageCount(), 1)
        text = document.getAllText(0).text()

        def bounds(word):
            return document.getSelectionAtIndex(0, text.index(word), len(word)).boundingRectangle()

        first = bounds("18.12.2026:")
        second = bounds("17.12.2026:")
        self.assertAlmostEqual(first.left(), second.left(), delta=1)
        self.assertLess(first.right(), bounds("First").left())
        self.assertAlmostEqual(first.center().y(), bounds("First").center().y(), delta=2)
        self.assertAlmostEqual(second.center().y(), bounds("Started").center().y(), delta=2)
        self.assertAlmostEqual(bounds("First").left(), bounds("Second").left(), delta=1)
        self.assertAlmostEqual(bounds("Started").left(), bounds("Finished").left(), delta=1)
        self.assertLess(bounds("Ordinary").left(), bounds("First").left())

    def test_long_dated_checklist_continues_in_its_column_on_later_pages(self):
        rows = [f"- [ ] Task-{i:03}" for i in range(75)]
        document = self.report([("17.12.2026:", "- [x] " + "Q" * 1250 + "\n" + "\n".join(rows))])
        self.assertGreaterEqual(document.pageCount(), 3)
        pages = ["".join(document.getAllText(i).text().split()) for i in range(document.pageCount())]
        for i, page in enumerate(pages):
            self.assertIn("17.12.2026:", page)
            if i:
                self.assertIn("(continued)", page)
        compact = "".join(pages)
        self.assertEqual(compact.count("Q"), 1250)
        self.assertEqual(re.findall(r"Task-\d{3}", compact), [row[6:] for row in rows])

    def test_nested_lists_indent_labels_text_and_checkboxes_beside_the_date(self):
        rows = ["8. Parent", "\t8.1. Child", "\t\t8.1.1. Detail", "\tPlain",
                "\t- Bullet", "\t- [x] Checked", "9. Sibling"]
        document = self.report([("23.12.2026:", "\n".join(rows))])
        text = document.getAllText(0).text()

        def bounds(word):
            return document.getSelectionAtIndex(0, text.index(word), len(word)).boundingRectangle()

        self.assertLess(bounds("23.12.2026:").right(), bounds("8.").left())
        self.assertAlmostEqual(bounds("8.").left(), bounds("9.").left(), delta=1)
        self.assertLess(bounds("8.").left(), bounds("8.1.").left())
        self.assertLess(bounds("8.1.").left(), bounds("8.1.1.").left())
        self.assertLess(bounds("8.1.1.").right(), bounds("Detail").left())
        self.assertAlmostEqual(bounds("8.1.").left(), bounds("Plain").left(), delta=1)
        self.assertAlmostEqual(bounds("Bullet").left(), bounds("Checked").left(), delta=1)
        self.assertGreater(bounds("Bullet").left(), bounds("Plain").left())
        self.assertNotIn("[x]", text)

    def test_nested_item_wraps_under_its_text_across_pages_and_handles_deep_pastes(self):
        rows = ["\t\t4.12.7. " + "W" * 2600, "\t" * 100 + "8." * 100 + " Final"]
        document = self.report([("23.12.2026:", "\n".join(rows))])
        pages = [document.getAllText(i).text() for i in range(document.pageCount())]
        self.assertGreater(len(pages), 1)
        compact = "".join("".join(pages).split())
        self.assertEqual(compact.count("4.12.7."), 1)
        self.assertEqual(compact.count("W"), 2600)
        # The extreme marker may itself span a page break and repeated headers.
        self.assertEqual(compact.count("8."), 100)
        self.assertIn("Final", compact)
        self.assertIn("(continued)", pages[1])
        first = document.getSelectionAtIndex(0, pages[0].index("W"), 1).boundingRectangle()
        continued = document.getSelectionAtIndex(1, pages[1].index("W"), 1).boundingRectangle()
        self.assertAlmostEqual(first.left(), continued.left(), delta=1)

    def test_page_breaks_preserve_long_words_and_all_lines(self):
        url = "https://example.test/" + "Q" * 3700 + "/end"
        rows = [f"Task-{i:03}" for i in range(115)]
        document = self.report([("Today", url), ("Earlier", "\n".join(rows))], title="W" * 160)
        self.assertGreaterEqual(document.pageCount(), 4)
        # PDF readers may infer extra spaces from the gaps between individual glyphs.
        pages = ["".join(document.getAllText(i).text().split()) for i in range(document.pageCount())]
        for number, page in enumerate(pages, 1):
            self.assertIn("FP-2", page)
            self.assertIn(f"Page{number}", page)
        compact = "".join(pages)
        self.assertIn("W" * 160, compact)
        self.assertEqual(compact.count("Q"), 3700)
        self.assertIn("/end", compact)
        self.assertEqual(re.findall(r"Task-\d{3}", compact), rows)
