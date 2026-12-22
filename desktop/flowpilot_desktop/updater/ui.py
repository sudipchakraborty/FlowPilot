"""! Application-level signed Windows update checks and voluntary install handoff."""

import os
import sys
from pathlib import Path
from threading import Event

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog

from ..background import BackgroundJob
from .client import UpdateError, check_update, download_update
from .install import launch_install
from .release import VERSION


_CHECKING = "Checking for FlowPilot updates…"


def _packaged():
    return sys.platform == "win32" and getattr(sys, "frozen", False)


def _prepare(release, arguments, detached):
    """! Run download, verification and helper preparation outside the GUI thread."""
    local = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    path = download_update(release, Path(local) / "FlowPilot" / "Updates")
    launched = False
    try:
        if not detached.is_set():
            launch_install(release, path, Path(sys.executable), arguments)
            launched = True
    finally:
        # A prepared helper owns the download until the original app exits.
        if not launched:
            path.unlink(missing_ok=True)


class _InstallProgress(QProgressDialog):
    """! Keep the application modal until the helper is ready or preparation fails."""

    def reject(self):
        """! Escape must not hide an installation in progress."""

    def done(self, result):
        """! Session expiry dismisses editors, but the installer must finish its handoff."""

    def closeEvent(self, event):
        event.ignore()


class UpdateController(QObject):
    """! Share a single startup check across successive workspace windows.

    @param arguments Restart flags for the original library or workspace.
    @param can_leave GUI-thread callback confirming that LAN hosting may stop.
    """

    def __init__(self, arguments, can_leave):
        super().__init__()
        self._arguments = list(arguments)
        self._can_leave = can_leave
        self._window = self._action = self._dialog = None
        self._activity = None
        self._startup = True
        self._manual = False
        self._pending = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._poll)
        self._check = BackgroundJob(self)
        self._check.finished.connect(self._checked)
        self._install = BackgroundJob(self)
        self._install.finished.connect(self._prepared)
        self._detached = Event()

    def attach(self, window, help_menu, *, activity=None):
        """! Bind the Help command and defer the first check until the workspace is visible."""
        self.detach()
        self._window = window
        self._activity = activity
        if activity and self._check.running:
            activity(_CHECKING)
        window.destroyed.connect(self._forget)
        self._action = help_menu.addAction("Check for updates…" if _packaged() else "Source update status…")
        self._action.triggered.connect(self._request)
        self._action.setEnabled(not (self._check.running or self._install.running))
        if self._startup or self._pending:
            self._timer.start(0)

    def detach(self):
        """! Release a workspace without restarting an in-flight application check."""
        if self._window is not None:
            if self._activity:
                self._activity("")
            self._window.destroyed.disconnect(self._forget)
            self._window.removeEventFilter(self)
            self._action.setEnabled(False)
            self._action.deleteLater()
            if self._dialog is not None:
                self._dialog.hide()
                self._dialog.deleteLater()
            self._forget()

    def _forget(self):
        self._timer.stop()
        self._detached.set()
        self._activity = None
        self._window = self._action = self._dialog = None

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Close and self._install.running and watched is self._window:
            event.ignore()
            return True
        return False

    def _poll(self):
        window = self._window
        if window is None:
            return
        if not window.isVisible():
            self._timer.start(300)
            return
        if self._startup:
            self._startup = False
            if _packaged():
                self._start_check(manual=False)
        if not self._pending:
            return
        if window.isMinimized() or QApplication.activeModalWidget() or QApplication.activePopupWidget():
            self._timer.start(300)
            return
        release, error = self._pending
        self._pending = None
        if error:
            self._message(str(error) if isinstance(error, UpdateError) else "Unable to update FlowPilot. Try again.",
                          warning=True)
        elif release:
            self._offer(release)
        else:
            self._message(f"FlowPilot {VERSION} is up to date.")

    def _request(self):
        self._startup = False
        if not _packaged():
            from ..paths import resource_root
            from ..source_sync import enabled
            from ..source_updates import status_message
            root = resource_root()
            if enabled(root):
                self._message("Two-way Git code sync is enabled. FlowPilot checks for updates before sign-in "
                              "and can publish local code changes automatically.")
            else:
                self._message(status_message(root))
        elif not self._pending:
            self._start_check(manual=True)

    def _start_check(self, *, manual):
        self._manual = manual
        self._action.setEnabled(False)
        if self._activity:
            self._activity(_CHECKING)
        else:
            self._window.statusBar().showMessage(_CHECKING)
        self._check.start(check_update, VERSION)

    def _checked(self, release, error):
        if self._action is not None:
            self._action.setEnabled(True)
            if self._activity:
                self._activity("")
            elif self._window.statusBar().currentMessage() == _CHECKING:
                self._window.statusBar().clearMessage()
        if release or self._manual:
            self._pending = release, error
            self._poll()

    def _message(self, text, *, warning=False):
        icon = QMessageBox.Icon.Warning if warning else QMessageBox.Icon.Information
        box = QMessageBox(icon, "FlowPilot updates", text, QMessageBox.StandardButton.Ok, self._window)
        self._show(box)

    def _show(self, box):
        self._dialog = box
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.setWindowModality(Qt.WindowModality.ApplicationModal)
        box.finished.connect(self._dismissed)
        box.show()

    def _dismissed(self):
        self._dialog = None

    def _offer(self, release):
        window = self._window
        box = QMessageBox(window)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle("New version available")
        box.setText(f"FlowPilot {release.version} is available.")
        box.setInformativeText(
            f"You have {VERSION}. Update now to download {release.size / 1024**2:.1f} MB and restart FlowPilot, "
            "or choose Later to keep working."
        )
        update = box.addButton("Update now", QMessageBox.ButtonRole.AcceptRole)
        later = box.addButton("Later", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(later)
        box.setEscapeButton(later)

        def decide():
            if (window is self._window and box.clickedButton() is update
                    and self._can_leave() and window is self._window):
                self._begin_install(release)

        self._show(box)
        box.finished.connect(decide)

    def _begin_install(self, release):
        self._action.setEnabled(False)
        self._window.installEventFilter(self)
        progress = _InstallProgress(f"Updating FlowPilot to {release.version}…\nDownloading and verifying the update.",
                                    None, 0, 0, self._window)
        progress.setWindowTitle("Updating FlowPilot")
        progress.setWindowModality(Qt.WindowModality.ApplicationModal)
        progress.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        progress.setMinimumDuration(0)
        self._dialog = progress
        progress.show()
        self._detached = Event()
        self._install.start(_prepare, release, self._arguments, self._detached)

    def _prepared(self, _result, error):
        if self._action is not None:
            self._action.setEnabled(True)
        if self._detached.is_set():
            return
        self._window.removeEventFilter(self)
        self._dialog.hide()
        self._dialog.deleteLater()
        self._dialog = None
        if error:
            self._pending = None, error
            self._poll()
        else:
            # Normal close keeps the saved sign-in and lets the host finish project sync.
            self._window.close()
