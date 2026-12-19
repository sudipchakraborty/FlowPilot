"""Progress for desktop operations without a known completion percentage."""

from time import monotonic

from PySide6.QtCore import QEventLoop, QTimer, Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QProgressBar, QVBoxLayout

from .background import BackgroundJob
from .controls import text_label


class OperationProgress(QDialog):
    """Show the current step, elapsed time and a message for longer waits."""

    def __init__(self, title, parent=None, *, slow_message=""):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setWindowTitle(title)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        if parent is not None:
            self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setFixedWidth(420)
        self.setObjectName("operationProgress")
        self.setStyleSheet("QDialog#operationProgress { background: palette(base); border: 1px solid palette(mid); }")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        heading = QHBoxLayout()
        if not self.windowIcon().isNull():
            logo = QLabel()
            logo.setPixmap(self.windowIcon().pixmap(28, 28))
            heading.addWidget(logo)
        heading.addWidget(text_label(title, "heading"), 1)
        self.elapsed = text_label(role="muted")
        heading.addWidget(self.elapsed)
        layout.addLayout(heading)
        self.stage = text_label()
        self.stage.setWordWrap(True)
        layout.addWidget(self.stage)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 0)
        self.bar.setFixedHeight(8)
        layout.addWidget(self.bar)
        self._slow = text_label(slow_message, "muted")
        self._slow.setWordWrap(True)
        layout.addWidget(self._slow)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

    def set_stage(self, text):
        """Display a new phase without resetting the elapsed time between phases."""
        self.stage.setText(text)
        self.bar.setAccessibleName(text)
        if not self.isVisible():
            self._started = monotonic()
            self._timer.start(1000)
        self._tick()
        self.show()

    def _tick(self):
        seconds = int(monotonic() - self._started)
        self.elapsed.setText(f"{seconds} s" if seconds else "")
        self._slow.setVisible(bool(self._slow.text()) and seconds >= 5)
        # Include each wrapped line at the panel's actual width.
        self.resize(self.width(), self.layout().heightForWidth(self.width()))

    def hideEvent(self, event):  # noqa: N802 -- Qt override.
        self._timer.stop()
        super().hideEvent(event)

    def reject(self):
        """Escape cannot cancel the underlying operation."""

    def wait_for(self, operation, *args):
        """Run one blocking startup operation while Qt paints and responds."""
        loop = QEventLoop()
        job = BackgroundJob()
        results = []

        def finish(value, error):
            results.append((value, error))
            loop.quit()

        job.finished.connect(finish, Qt.ConnectionType.QueuedConnection)
        job.start(operation, *args)
        loop.exec()
        if not results:
            raise OSError("Opening the workspace was interrupted.")
        value, error = results[0]
        if error is not None:
            raise error
        return value
