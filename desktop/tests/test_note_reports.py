"""! Verify separate project histories and formatted PDF text through Qt's PDF reader."""

import os
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QBuffer, QIODevice, QSize
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QApplication

from flowpilot_desktop.core.note_entries import note_entries
from flowpilot_desktop.notifications import SmtpSettings
from flowpilot_desktop.progress_mail import ProgressMailError
from flowpilot_desktop.progress_report import SendProgressDialog, _deliver, _render, export_progress


class NoteReportsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.note = {
            "id": "n", "noteDate": "2026-12-23",
            "body": "1. Skip\r\n\t1.1. Review steel\r\n- Hidden\r\n- [ ] Confirm",
            "styles": [
                {"line": 0, "start": 0, "end": 4, "bold": True},
                {"line": 1, "start": 7, "end": 12, "color": "#ef1111", "bold": True, "italic": True},
                {"line": 2, "start": 0, "end": 6, "color": "#11ef11"},
                {"line": 3, "start": 0, "end": 7, "italic": True},
            ],
        }
        self.project = {"id": "p", "key": "FP-9", "kind": "project", "title": "Plans",
                        "comments": [{"id": "c", "noteDate": "2026-12-23", "body": "ProgressOnly"}],
                        "pendingTasks": [self.note, {"id": "m", "noteDate": "2026-12-20", "body": "OlderTask"}]}
        self.pending = deepcopy({**self.project, "comments": self.project["pendingTasks"], "noteField": "pendingTasks"})
        self.transport = self.enterContext(patch("flowpilot_desktop.progress_mail.send_message"))

    def read(self):
        return {"items": [self.project]}

    def document(self, data):
        document = QPdfDocument()
        source = QBuffer(document)
        source.setData(data)
        self.assertTrue(source.open(QIODevice.OpenModeFlag.ReadOnly))
        document.load(source)
        self.assertEqual(document.status(), QPdfDocument.Status.Ready)
        return document

    def test_style_lines_follow_noncontiguous_selection_without_mutating_original(self):
        before = deepcopy(self.note)
        selected = {("n", 1), ("n", 3)}
        saved, = note_entries(self.pending, selected=selected, include_styles=True)
        self.assertEqual(saved[:3], ("n", "23.12.2026:", "\t1.1. Review steel\n- [ ] Confirm"))
        self.assertEqual(saved[3], [{**before["styles"][1], "line": 0}, {**before["styles"][3], "line": 1}])
        self.assertEqual(list(note_entries(self.pending, selected=selected)), [saved[:3]])
        self.assertEqual(self.pending["comments"][0], before)

    def test_export_pending_task_shows_colour_only_on_the_selected_words(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        with patch("flowpilot_desktop.progress_report.QFileDialog.getSaveFileName",
                   return_value=(str(folder / "Pending"), "")) as picker:
            path = export_progress(None, self.pending, self.read, selected={("n", 1), ("n", 3)})
        self.assertEqual(picker.call_args.args[1:3], ("Export Pending Teask", "FP-9-Pending-Teask.pdf"))
        document = self.document(path.read_bytes())
        self.assertIn("Pending Teask", document.metaData(QPdfDocument.MetaDataField.Title))
        text = document.getAllText(0).text()
        for label in ("Pending Teask", "Review", "steel", "Confirm"):
            self.assertIn(label, text)
        for label in ("ProgressOnly", "Skip", "Hidden", "OlderTask", "Progress Info"):
            self.assertNotIn(label, text)
        image = document.render(0, QSize(1190, 1684))

        def red_pixels(word):
            bounds = document.getSelectionAtIndex(0, text.index(word), len(word)).boundingRectangle()
            pixels = (image.pixelColor(x, y) for x in range(int(bounds.left() * 2), int(bounds.right() * 2))
                      for y in range(int(bounds.top() * 2), int(bounds.bottom() * 2)))
            return sum(p.red() > 180 and p.green() < 100 and p.blue() < 100 for p in pixels)

        self.assertGreater(red_pixels("steel"), 10)
        self.assertEqual(red_pixels("Review"), 0)
        self.assertEqual(red_pixels("Confirm"), 0)
        self.transport.assert_not_called()

    def test_formatted_progress_renders_bold_and_italic_independently(self):
        def render(**style):
            note = self.project["comments"][0]
            note["styles"] = [{"line": 0, "start": 0, "end": len(note["body"]), **style}] if style else []
            document = self.document(_render(self.project))
            text = document.getAllText(0).text()
            self.assertIn("Progress Info", text)
            self.assertNotIn("Review", text)
            return document.render(0, QSize(595, 842))

        plain, bold, italic = render(), render(bold=True), render(italic=True)
        self.assertNotEqual(plain, bold)
        self.assertNotEqual(plain, italic)
        self.assertNotEqual(italic, bold)

    def test_date_filter_and_mocked_send_verify_only_the_originating_history(self):
        settings = SmtpSettings(host="relay.example.test", sender="reports@example.test")
        service = SimpleNamespace(settings=lambda: settings)
        address = "manager@example.test"
        dialog = SendProgressDialog(self.pending, SimpleNamespace(addresses=lambda: [address]), service, self.read)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.windowTitle(), "Send Pending Teask")
        day = "2026-12-23"
        pdf = _render(self.pending, date_range=(day, day))
        text = self.document(pdf).getAllText(0).text()
        self.assertIn("Review", text)
        self.assertNotIn("OlderTask", text)
        self.project["comments"].clear()
        _deliver(self.read, self.pending, service, address, pdf, settings)
        message = self.transport.call_args.args[1]
        self.assertIn("Pending Teask", message["Subject"])
        self.assertIn("pending tasks", message.get_body().get_content())
        attachment, = message.iter_attachments()
        self.assertEqual(attachment.get_filename(), "FP-9-Pending-Teask.pdf")
        self.assertEqual(attachment.get_content(), pdf)
        self.note["styles"].clear()
        with self.assertRaisesRegex(ProgressMailError, "Pending Teask"):
            _deliver(self.read, self.pending, service, address, pdf, settings)
        self.transport.assert_called_once()
