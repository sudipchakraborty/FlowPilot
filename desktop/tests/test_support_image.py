"""! Exercise support image processing with disposable, locally generated images."""

import unittest
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import QSize
from PySide6.QtGui import QColor, QImage

from flowpilot_desktop.support_image import load_support_image
from flowpilot_desktop.support_mail import MAX_IMAGE_BYTES


class SupportImageTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def _picture(self, encoding):
        image = QImage(160, 80, QImage.Format.Format_ARGB32)
        image.fill(QColor(30, 100, 225, 153))
        image.setText("Description", "private metadata")
        path = self.root / "private-name.png"
        self.assertTrue(image.save(str(path), encoding))
        return path

    def test_png_preserves_pixels_and_transparency_but_omits_metadata_and_path(self):
        path = self._picture("PNG")
        original = path.read_bytes()
        self.assertIn(b"private metadata", original)
        attachment, preview = load_support_image(path)
        self.assertEqual((attachment.filename, attachment.subtype), ("support-image.png", "png"))
        self.assertEqual(preview.size(), QSize(64, 32))
        self.assertNotIn(b"private metadata", attachment.content)
        saved = QImage.fromData(attachment.content, "PNG")
        self.assertEqual(saved.size(), QSize(160, 80))
        self.assertEqual(saved.pixelColor(0, 0), QColor(30, 100, 225, 153))
        self.assertEqual(path.read_bytes(), original)

    def test_jpeg_uses_actual_format_and_applies_camera_orientation_before_stripping_exif(self):
        path = self._picture("JPEG")
        jpeg = path.read_bytes()
        # A little-endian EXIF orientation tag of 6 specifies a 90-degree clockwise rotation.
        exif = bytes.fromhex("ff e1 0022 457869660000 49492a00 08000000 0100 1201 0300 01000000 06000000 00000000")
        path.write_bytes(jpeg[:2] + exif + jpeg[2:])
        attachment, preview = load_support_image(str(path))
        self.assertEqual((attachment.filename, attachment.subtype), ("support-image.jpg", "jpeg"))
        self.assertEqual(preview.size(), QSize(24, 48))
        self.assertEqual(QImage.fromData(attachment.content, "JPEG").size(), QSize(80, 160))
        self.assertNotIn(b"Exif", attachment.content)
        self.assertNotIn(b"private metadata", attachment.content)

    def test_rejects_missing_nonfiles_broken_and_unsupported_images_without_reporting_paths(self):
        broken = self.root / "broken.jpg"
        broken.write_bytes(b"not an image")
        for path in (self.root, self.root / "absent.png", broken, self._picture("BMP")):
            with self.subTest(path=path), self.assertRaises(ValueError) as caught:
                load_support_image(path)
            self.assertNotIn(str(self.root), str(caught.exception))

    def test_rejects_excessive_file_and_pixel_sizes(self):
        path = self._picture("PNG")
        with path.open("ab") as stream:
            stream.truncate(MAX_IMAGE_BYTES + 1)
        with self.assertRaisesRegex(ValueError, "5 MiB"):
            load_support_image(path)
        large = QImage(6000, 4100, QImage.Format.Format_Mono)
        large.fill(1)
        self.assertTrue(large.save(str(path), "PNG"))
        self.assertLess(path.stat().st_size, MAX_IMAGE_BYTES)
        with self.assertRaisesRegex(ValueError, "24 megapixels"):
            load_support_image(path)

    def test_rejects_truncated_images_even_when_qt_can_display_partial_pixels(self):
        for encoding in ("JPEG", "PNG"):
            path = self._picture(encoding)
            path.write_bytes(path.read_bytes()[:-2])
            with self.subTest(encoding=encoding), self.assertRaises(ValueError):
                load_support_image(path)

    def test_rechecks_size_after_converting_grayscale_to_color_pixels(self):
        image = QImage(120, 80, QImage.Format.Format_Grayscale8)
        image.bits()[:] = Random(42).randbytes(image.sizeInBytes())
        path = self.root / "gray.png"
        self.assertTrue(image.save(str(path), "PNG"))
        with patch("flowpilot_desktop.support_image.MAX_IMAGE_BYTES", path.stat().st_size):
            with self.assertRaisesRegex(ValueError, "prepared image"):
                load_support_image(path)
