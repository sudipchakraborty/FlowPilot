"""Check an opted-in developer checkout before opening and on final desktop exit."""

import os
import subprocess
import sys

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QMessageBox

from .operation_progress import OperationProgress
from .source_git import SourceSyncError
from .source_sync import synchronize


_RELAUNCH = "FLOWPILOT_SOURCE_RELAUNCH"


class SourceSession(QObject):
    stage = Signal(str)

    def __init__(self, root):
        super().__init__()
        self.root = root

    def open(self, progress):
        """Return false when the caller should exit before loading any workspace."""
        if os.environ.pop(_RELAUNCH, None) == str(self.root):
            return True
        return self._check(progress, opening=True)

    def close(self):
        progress = OperationProgress(
            "Closing FlowPilot",
            slow_message="Please leave this PC on until the final code check and upload finish.",
        )
        try:
            self._check(progress, opening=False)
        finally:
            progress.hide()

    def _check(self, progress, *, opening):
        self.stage.connect(progress.set_stage, Qt.ConnectionType.QueuedConnection)
        try:
            while True:
                progress.set_stage("Checking FlowPilot code on GitHub…" if opening else
                                   "Checking for code changes to push…")
                try:
                    changed = progress.wait_for(
                        lambda: synchronize(self.root, pull=opening, notify=self.stage.emit)
                    )
                except (SourceSyncError, OSError) as error:
                    progress.hide()
                    message = str(error) if isinstance(error, SourceSyncError) else "Check the checkout permissions."
                    choice = self._decision(message, opening=opening)
                    if choice == "retry":
                        continue
                    return choice == "continue"
                if not opening or not changed:
                    return True
                # The interpreter already loaded parts of the old checkout. Start fresh once.
                progress.set_stage("Restarting FlowPilot with the updated code…")
                try:
                    subprocess.Popen(
                        [sys.executable, "-m", "flowpilot_desktop", *sys.argv[1:]],
                        cwd=self.root / "desktop", env={**os.environ, _RELAUNCH: str(self.root)},
                    )
                except OSError:
                    progress.hide()
                    QMessageBox.critical(None, "FlowPilot updated", "Please reopen FlowPilot to load the new code.")
                return False
        finally:
            self.stage.disconnect(progress.set_stage)

    def _decision(self, message, *, opening):
        dialog = QMessageBox()
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setWindowTitle("FlowPilot code sync")
        dialog.setText("This copy may be out of date." if opening else
                       "Code sync needs attention before you switch computers.")
        dialog.setInformativeText(message)
        retry = dialog.addButton(QMessageBox.StandardButton.Retry)
        proceed = dialog.addButton("Open local copy" if opening else "Close anyway",
                                   QMessageBox.ButtonRole.ActionRole)
        cancel = dialog.addButton(QMessageBox.StandardButton.Cancel) if opening else proceed
        dialog.setDefaultButton(retry)
        dialog.setEscapeButton(cancel)
        dialog.exec()
        if dialog.clickedButton() is retry:
            return "retry"
        return "continue" if dialog.clickedButton() is proceed else "cancel"
