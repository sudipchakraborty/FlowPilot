"""! Check for source updates before opening a workspace. Publishing requires separate opt-in."""

import os
import subprocess
import sys

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QMessageBox

from .operation_progress import OperationProgress
from .source_git import SourceSyncError
from .source_sync import synchronize
from .source_updates import StartupConflict, check_at_startup


_RELAUNCH = "FLOWPILOT_SOURCE_RELAUNCH"


class SourceSession(QObject):
    """! Keep normal updates separate from the explicitly enabled developer sync service.

    @param root Checkout containing the desktop package.
    @param pull_only Check once before opening with no watcher or exit transfer.
    @param started_ns Process startup time for detecting overlapping launches.
    """

    stage = Signal(str)

    def __init__(self, root, *, pull_only=True, started_ns=None):
        super().__init__()
        self.root = root
        self.pull_only = pull_only
        self.started_ns = started_ns

    def open(self, progress):
        """Return false when the caller should exit before loading any workspace."""
        if os.environ.pop(_RELAUNCH, None) == str(self.root):
            return True
        return self._check(progress, opening=True)

    def close(self):
        if self.pull_only:
            return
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
                progress.set_stage("Checking for FlowPilot updates on GitHub…" if opening else
                                   "Checking for code changes to push…")
                try:
                    if self.pull_only:
                        changed = progress.wait_for(lambda: check_at_startup(
                            self.root, notify=self.stage.emit, started_ns=self.started_ns,
                        ))
                    else:
                        changed = progress.wait_for(
                            lambda: synchronize(self.root, pull=opening, notify=self.stage.emit)
                        )
                except StartupConflict as error:
                    progress.hide()
                    QMessageBox.warning(None, "FlowPilot startup", str(error))
                    return False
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
