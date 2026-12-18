"""! Standalone Qt camera picker. No audio, file writes or account dependencies."""

from PySide6.QtCore import QRectF, Qt, QTimer, Slot
from PySide6.QtGui import QImage, QPainter, QPixmap, QTransform
from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout


def capture_photo(parent=None) -> QImage | None:
    """! Open a square viewfinder only when requested by the caller.

    @param parent Optional owner of the modal dialog.
    @return The approved, oriented frame at its original resolution, or None on cancel.
    @throws RuntimeError The computer has no available video input or multimedia runtime.
    """
    # Keep the rest of the application usable even if a multimedia DLL cannot load.
    try:
        from PySide6.QtMultimedia import QMediaDevices
    except ImportError as error:
        raise RuntimeError("Camera support could not load. Choose a photo from a file.") from error
    devices = QMediaDevices.videoInputs()
    if not devices:
        raise RuntimeError("No camera found. Connect a camera or choose a photo from a file.")
    dialog = CameraDialog(devices, parent)
    try:
        if dialog.exec() == QDialog.DialogCode.Accepted:
            return dialog.photo
        return None
    finally:
        dialog.deleteLater()


class CameraDialog(QDialog):
    """! Preview the center square, stop on capture and let the user review or retake.

    @param devices Non-empty sequence of available QCameraDevice objects.
    @param parent The window requesting the photo.
    """

    def __init__(self, devices, parent=None):
        super().__init__(parent)
        from PySide6.QtMultimedia import QMediaCaptureSession

        self.setWindowTitle("Take a photo")
        self._inputs = devices
        self._session = QMediaCaptureSession(self)
        self._camera = self._sink = self._frame = self.photo = None
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.setInterval(8000)
        self.timeout.timeout.connect(self._unavailable)

        body = QVBoxLayout(self)
        body.setContentsMargins(18, 18, 18, 18)
        body.setSpacing(12)
        self.devices = QComboBox()
        self.devices.setAccessibleName("Camera")
        self.devices.setFixedWidth(320)
        for index, device in enumerate(devices):
            self.devices.addItem(device.description() or f"Camera {index + 1}")
            if device.isDefault():
                self.devices.setCurrentIndex(index)
        self.devices.setVisible(len(devices) > 1)
        self.devices.currentIndexChanged.connect(self._start)
        body.addWidget(self.devices)

        self.preview = QLabel()
        self.preview.setAccessibleName("Camera preview")
        self.preview.setFixedSize(320, 320)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setWordWrap(True)
        body.addWidget(self.preview)
        row = QHBoxLayout()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.retake = QPushButton("Retake")
        self.retake.clicked.connect(self._start)
        self.take = QPushButton("Take photo")
        self.take.clicked.connect(self._freeze)
        self.use = QPushButton("Use photo")
        self.use.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addStretch()
        for action in (self.retake, self.take, self.use):
            row.addWidget(action)
        for action in (cancel, self.retake, self.take, self.use):
            action.setAutoDefault(False)
        for action in (self.take, self.use):
            action.setProperty("primary", True)
        self.retake.hide()
        self.use.hide()
        body.addLayout(row)
        self.setFixedSize(self.sizeHint())

    def showEvent(self, event):
        """! Restore a live preview without reopening the camera during review or retry."""
        super().showEvent(event)
        if self._camera is None and not self.take.isHidden():
            self._start()

    def hideEvent(self, event):
        """! Release the device on Cancel, Escape, close or forced session expiry."""
        self._stop()
        super().hideEvent(event)

    def _start(self):
        from PySide6.QtMultimedia import QCamera, QVideoSink

        self._stop()
        self.photo = None
        self.preview.setText("Starting camera…")
        self.devices.setEnabled(True)
        self.retake.hide()
        self.use.hide()
        self.take.show()
        self.take.setDefault(True)
        # Each stream gets a fresh sink so delayed frames cannot replace a retake.
        self._sink = QVideoSink(self)
        self._camera = QCamera(self._inputs[self.devices.currentIndex()], self)
        self._sink.videoFrameChanged.connect(self._update_preview)
        # Let device attachment finish before tearing down a failed camera.
        self._camera.errorOccurred.connect(self._camera_error, Qt.ConnectionType.QueuedConnection)
        self._session.setVideoSink(self._sink)
        self._session.setCamera(self._camera)
        self.timeout.start()
        self._camera.start()

    def _stop(self):
        self.timeout.stop()
        self.take.setEnabled(False)
        camera, sink = self._camera, self._sink
        self._camera = self._sink = self._frame = None
        if camera is not None:
            camera.stop()
            self._session.setCamera(None)
            self._session.setVideoSink(None)
            camera.deleteLater()
            sink.deleteLater()

    @Slot()
    def _camera_error(self):
        if self._camera is not None and self.sender() is self._camera:
            self._unavailable()

    def _unavailable(self):
        self._stop()
        self.preview.setText("Camera unavailable. Check camera permissions and close other apps "
                             "using the camera, then try again.")
        self.take.hide()
        self.retake.setText("Try again")
        self.retake.show()

    @Slot()
    def _update_preview(self):
        if self._sink is None or self.sender() is not self._sink:
            return
        frame = self._sink.videoFrame()
        image = frame.toImage()
        if image.isNull():
            return
        if frame.rotation().value:
            image = image.transformed(QTransform().rotate(frame.rotation().value))
        if frame.mirrored():
            image = image.flipped(Qt.Orientation.Horizontal)
        side = min(image.width(), image.height())
        source = QRectF((image.width() - side) / 2, (image.height() - side) / 2, side, side)
        preview = QPixmap(self.preview.size())
        with QPainter(preview) as painter:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(QRectF(preview.rect()), image, source)
        self.preview.setPixmap(preview)
        self._frame = image
        self.take.setEnabled(True)
        self.timeout.start()

    def _freeze(self):
        # Detach the exact displayed frame from the camera's buffer before stopping.
        self.photo = self._frame.copy()
        self._stop()
        self.devices.setEnabled(False)
        self.take.hide()
        self.retake.setText("Retake")
        self.retake.show()
        self.use.show()
        self.use.setDefault(True)
        self.use.setFocus()
