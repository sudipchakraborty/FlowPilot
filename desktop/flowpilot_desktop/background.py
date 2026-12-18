"""! Bridge bounded blocking work to Qt without blocking the event loop."""

from threading import Thread

from PySide6.QtCore import QObject, Signal


class BackgroundJob(QObject):
    """! Run one callable at a time and deliver its result on the Qt thread."""

    finished = Signal(object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.running = False
        self.finished.connect(self._completed)

    def start(self, function, *args):
        """! Run the supplied callable unless a previous call is still active."""
        if self.running:
            return
        self.running = True

        def execute():
            value, error = None, None
            try:
                value = function(*args)
            except Exception as failure:
                error = failure
            try:
                self.finished.emit(value, error)
            except RuntimeError:
                # The owner can close while a timeout-bound task is still running.
                pass

        Thread(target=execute, daemon=True).start()

    def _completed(self, _value, _error):
        self.running = False
