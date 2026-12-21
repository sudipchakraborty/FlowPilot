"""Native document previews with disposable in-memory fixtures."""

import io
import os
import unittest
import wave
from time import monotonic, sleep
from zipfile import ZipFile

from PySide6.QtCore import QBuffer, QEvent, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter, QPdfWriter
from PySide6.QtWidgets import (
    QApplication, QGraphicsView, QLabel, QPlainTextEdit, QPushButton, QSlider, QSpinBox, QWidget,
)

from flowpilot_desktop.attachments.preview import can_preview, show_preview


def _docx(xml):
    content = io.BytesIO()
    with ZipFile(content, "w") as archive:
        archive.writestr("word/document.xml", xml)
    return content.getvalue()


def _pdf():
    target = QBuffer()
    target.open(QIODevice.OpenModeFlag.WriteOnly)
    writer = QPdfWriter(target)
    painter = QPainter(writer)
    painter.fillRect(30, 30, 500, 500, Qt.GlobalColor.red)
    writer.newPage()
    painter.fillRect(30, 30, 500, 500, Qt.GlobalColor.blue)
    painter.end()
    del painter, writer
    return bytes(target.data())


def _wave():
    output = io.BytesIO()
    with wave.open(output, "wb") as track:
        track.setnchannels(1)
        track.setsampwidth(2)
        track.setframerate(8000)
        track.writeframes(bytes(8000 * 2 * 3))
    return output.getvalue()


class DocumentPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.owner = QWidget()
        self.addCleanup(self._dispose)

    def _dispose(self):
        self.owner.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def _show(self, name, content):
        dialog = show_preview(self.owner, name, content)
        self.app.processEvents()
        self.assertTrue(dialog.isVisible())
        return dialog

    def _button(self, dialog, title):
        return next(button for button in dialog.findChildren(QPushButton) if button.text() == title)

    def test_supported_types_are_case_insensitive_and_never_launch_programs_or_playlists(self):
        for name in ("plan.PDF", "file.txt", "letter.DOCX", "input.csv", "photo.JPG", "sound.mp3",
                     "clip.mp4", "speech.wav", "movie.mov", "music.flac", "gallery.webp", "take.MKV"):
            self.assertTrue(can_preview(name), name)
        for name in ("data", "tool.exe", "report.docx.bat", "playlist.m3u8", "draft.docm"):
            self.assertFalse(can_preview(name), name)

    def test_text_is_literal_and_dialog_is_released_on_close(self):
        sample = '<img src="file:///missing"> · note'
        dialog = self._show("draft.txt", sample.encode("utf-16"))
        editor = dialog.findChild(QPlainTextEdit)
        self.assertTrue(editor.isReadOnly())
        self.assertEqual(editor.toPlainText(), sample)
        destroyed = []
        dialog.destroyed.connect(lambda: destroyed.append(True))
        self._button(dialog, "Close").click()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertEqual(destroyed, [True])

    def test_docx_includes_paragraphs_runs_and_table_cells(self):
        body = _docx(
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
            '<w:p><w:r><w:t>My </w:t></w:r><w:r><w:t>report</w:t><w:br/><w:t>12/12</w:t></w:r></w:p>'
            '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Work</w:t></w:r></w:p></w:tc>'
            '<w:tc><w:p><w:r><w:t>Done</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
            '</w:body></w:document>'
        )
        dialog = self._show("report.docx", body)
        self.assertEqual(dialog.findChild(QPlainTextEdit).toPlainText(), "My report\n12/12\nWork\tDone")

    def test_large_text_is_explicitly_truncated_and_unwrapped(self):
        dialog = self._show("export.json", b"A" * 600_000)
        editor = dialog.findChild(QPlainTextEdit)
        self.assertEqual(len(editor.toPlainText()), 512_000)
        self.assertEqual(editor.lineWrapMode(), QPlainTextEdit.LineWrapMode.NoWrap)
        self.assertTrue(any("Download" in label.text() for label in dialog.findChildren(QLabel)))

    def test_corrupt_files_and_unsafe_content_give_download_guidance(self):
        for name, data in (
            ("wrong.pdf", b"not PDF"), ("bad.docx", b"wrong"), ("bad.jpg", b"<svg/>"),
            ("list.mp4", b"#EXTM3U\nhttps://invalid.invalid/foo"),
            ("oversize.docx", _docx(b" " * (4 * 1024 * 1024 + 1))),
            ("invalid.docx", _docx('<!DOCTYPE doc [<!ENTITY test "bad">]><doc>&test;</doc>')),
        ):
            with self.subTest(name=name):
                dialog = self._show(name, data)
                self.assertTrue(any("Download" in label.text() for label in dialog.findChildren(QLabel)))
                self.assertIsNone(dialog.findChild(QPlainTextEdit))
                dialog.close()

    def test_pdf_page_navigation_and_zoom(self):
        dialog = self._show("pages.pdf", _pdf())
        page = dialog.findChild(QSpinBox)
        self.assertEqual(page.maximum(), 2)
        view = dialog.findChild(QGraphicsView)
        pixmap = view.scene().items()[0].pixmap()
        self.assertEqual(pixmap.toImage().pixelColor(0, 0), Qt.GlobalColor.white)
        before = pixmap.cacheKey()
        self._button(dialog, "Next").click()
        self.assertEqual(page.value(), 2)
        self.assertFalse(self._button(dialog, "Next").isEnabled())
        self.assertNotEqual(view.scene().items()[0].pixmap().cacheKey(), before)
        self._button(dialog, "Previous").click()
        self.assertEqual(page.value(), 1)
        zoom = view.transform().m11()
        self._button(dialog, "Zoom in").click()
        self.assertGreater(view.transform().m11(), zoom)
        self._button(dialog, "Fit").click()
        self.assertAlmostEqual(view.transform().m11(), zoom, places=2)

    def test_image_is_rendered_from_bytes(self):
        target = QBuffer()
        target.open(QIODevice.OpenModeFlag.WriteOnly)
        picture = QImage(40, 30, QImage.Format.Format_RGB32)
        picture.fill(Qt.GlobalColor.green)
        self.assertTrue(picture.save(target, "PNG"))
        dialog = self._show("snapshot.png", bytes(target.data()))
        view = dialog.findChild(QGraphicsView)
        self.assertEqual(view.scene().items()[0].pixmap().size(), picture.size())

    def test_audio_is_loaded_from_memory_and_seeks_without_autoplay(self):
        from PySide6.QtMultimedia import QMediaPlayer

        dialog = self._show("meeting.wav", _wave())
        player = dialog.findChild(QMediaPlayer)
        self.assertIsNotNone(player)
        deadline = monotonic() + 6
        while player.duration() == 0 and monotonic() < deadline:
            self.app.processEvents()
            sleep(0.01)
        self.app.processEvents()
        self.assertEqual(player.duration(), 3000)
        self.assertFalse(player.isPlaying())
        self.assertIsInstance(player.sourceDevice(), QBuffer)
        self.assertTrue(self._button(dialog, "Play").isEnabled())
        slider = dialog.findChild(QSlider)
        self.assertTrue(slider.isEnabled())
        slider.setValue(slider.maximum() // 2)
        self.assertAlmostEqual(player.position(), 1500, delta=1)
        dialog.close()
