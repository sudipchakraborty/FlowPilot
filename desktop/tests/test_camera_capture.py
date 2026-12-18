"""Exercise camera controls with Qt video frames and no physical device."""

import os
import unittest
from unittest.mock import patch

from PySide6 import QtMultimedia as media
from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from flowpilot_desktop.camera_capture import CameraDialog, capture_photo


class _Device:
    def __init__(self, name):
        self.name = name

    def description(self):
        return self.name

    def isDefault(self):
        return self.name == "Front"


class _Camera(QObject):
    Error = media.QCamera.Error
    errorOccurred = Signal(Error, str)

    def __init__(self, device, parent=None):
        super().__init__(parent)
        self.device = device
        self.active = False

    def start(self):
        self.active = True

    def stop(self):
        self.active = False


class _Session(QObject):
    def setCamera(self, camera):
        self.camera = camera

    def setVideoSink(self, sink):
        self.sink = sink


def _frame(color):
    image = QImage(120, 60, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    with QPainter(image) as painter:
        # The green corner is outside the center crop and identifies orientation.
        painter.fillRect(0, 0, 30, 30, QColor("green"))
    return media.QVideoFrame(image)


class CameraCaptureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.devices = [_Device("Front"), _Device("USB")]
        self.session = _Session()
        self.enterContext(patch.object(media.QMediaDevices, "videoInputs", return_value=self.devices))
        self.enterContext(patch.object(media, "QCamera", _Camera))
        self.enterContext(patch.object(media, "QMediaCaptureSession", return_value=self.session))

    def capture(self, interact):
        failures = []

        def check():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, CameraDialog)
                interact(dialog)
            except Exception as error:
                failures.append(error)
            finally:
                if dialog and dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(0, check)
        photo = capture_photo()
        if failures:
            raise failures[0]
        return photo

    def test_take_freezes_center_preview_and_retake_returns_new_oriented_frame(self):
        def edit(dialog):
            first, sink = self.session.camera, self.session.sink
            self.assertTrue(first.active)
            self.assertFalse(dialog.take.isEnabled())
            sink.setVideoFrame(_frame("red"))
            self.app.processEvents()
            preview = dialog.preview.pixmap().toImage()
            self.assertEqual(preview.width(), preview.height())
            self.assertEqual(preview.pixelColor(preview.width() // 8, preview.height() // 4), QColor("red"))
            dialog.take.click()
            self.assertFalse(first.active)
            sink.setVideoFrame(_frame("blue"))
            self.app.processEvents()
            self.assertEqual(dialog.preview.pixmap().toImage(), preview)
            self.assertEqual(dialog.photo.pixelColor(60, 30), QColor("red"))

            dialog.retake.click()
            self.assertFalse(dialog.take.isEnabled())
            second = self.session.camera
            self.assertTrue(second.active)
            frame = _frame("orange")
            frame.setRotation(media.QtVideo.Rotation.Clockwise90)
            frame.setMirrored(True)
            self.session.sink.setVideoFrame(frame)
            self.app.processEvents()
            dialog.take.click()
            dialog.use.click()
            self.assertFalse(second.active)

        photo = self.capture(edit)
        self.assertEqual((photo.width(), photo.height()), (60, 120))
        self.assertEqual(photo.pixelColor(5, 5), QColor("green"))
        self.assertEqual(photo.pixelColor(55, 5), QColor("orange"))

    def test_switch_discards_previous_frame_and_escape_releases_camera(self):
        def cancel(dialog):
            first = self.session.camera
            self.session.sink.setVideoFrame(_frame("red"))
            self.app.processEvents()
            self.assertTrue(dialog.take.isEnabled())
            dialog.devices.setCurrentIndex(1)
            self.assertFalse(first.active)
            second = self.session.camera
            self.assertIs(second.device, self.devices[1])
            first.errorOccurred.emit(_Camera.Error.CameraError, "Disconnected")
            self.app.processEvents()
            self.assertTrue(second.active)
            self.assertFalse(dialog.take.isEnabled())
            QTest.keyClick(dialog, Qt.Key.Key_Escape)
            self.assertFalse(second.active)

        self.assertIsNone(self.capture(cancel))

    def test_close_discards_photo_awaiting_confirmation(self):
        def close(dialog):
            self.session.sink.setVideoFrame(_frame("red"))
            self.app.processEvents()
            dialog.take.click()
            self.assertTrue(dialog.use.isVisible())
            dialog.close()

        self.assertIsNone(self.capture(close))

    def test_restoring_dialog_resumes_only_a_live_preview(self):
        dialog = CameraDialog(self.devices)
        self.addCleanup(dialog.close)
        dialog.show()
        first = self.session.camera
        dialog.hide()
        self.assertFalse(first.active)
        dialog.show()
        self.assertTrue(self.session.camera.active)
        self.session.sink.setVideoFrame(_frame("red"))
        self.app.processEvents()
        dialog.take.click()
        dialog.hide()
        dialog.show()
        self.assertIsNone(self.session.camera)
        self.assertTrue(dialog.use.isVisible())
        self.assertEqual(dialog.photo.pixelColor(60, 30), QColor("red"))

        dialog.retake.click()
        self.session.camera.errorOccurred.emit(_Camera.Error.CameraError, "Busy")
        self.app.processEvents()
        dialog.hide()
        dialog.show()
        self.assertIsNone(self.session.camera)
        self.assertTrue(dialog.retake.isVisible())

    def test_error_and_timeout_release_camera_and_allow_retry(self):
        def retry(dialog):
            camera = self.session.camera
            camera.errorOccurred.emit(_Camera.Error.CameraError, "Busy")
            self.app.processEvents()
            self.assertFalse(camera.active)
            self.assertFalse(dialog.take.isEnabled())
            dialog.retake.click()
            camera = self.session.camera
            self.assertTrue(camera.active)
            self.assertTrue(dialog.timeout.isActive())
            dialog.timeout.start(1)
            QTest.qWait(50)
            self.assertFalse(camera.active)
            self.assertFalse(dialog.take.isEnabled())
            self.assertTrue(dialog.retake.isVisible())

        self.assertIsNone(self.capture(retry))

    def test_no_device_reports_failure_without_opening_a_dialog(self):
        self.devices.clear()
        with self.assertRaises(RuntimeError):
            capture_photo()
