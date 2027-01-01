"""! Check for a newer Windows installer and offer its download link."""

import sys

from PySide6.QtCore import QObject, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QMessageBox

from ..background import BackgroundJob
from .client import UpdateError, check_update
from .release import VERSION


_CHECKING = "Checking for FlowPilot updates…"


def _packaged():
    return sys.platform == "win32" and getattr(sys, "frozen", False)


class UpdateController(QObject):
    """! Share a single startup check across successive workspace windows."""

    def __init__(self):
        super().__init__()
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
        self._action.setEnabled(not self._check.running)
        if self._startup or self._pending:
            self._timer.start(0)

    def detach(self):
        """! Release a workspace without restarting an in-flight application check."""
        if self._window is not None:
            if self._activity:
                self._activity("")
            self._window.destroyed.disconnect(self._forget)
            self._action.setEnabled(False)
            self._action.deleteLater()
            if self._dialog is not None:
                self._dialog.hide()
                self._dialog.deleteLater()
            self._forget()

    def _forget(self):
        self._timer.stop()
        self._activity = None
        self._window = self._action = self._dialog = None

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
            self._message(str(error) if isinstance(error, UpdateError) else "Unable to check for updates. Try again.",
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
            f"You have {VERSION}. Your browser will download the installer, FlowPilot-Setup.msi. "
            "When it finishes, close FlowPilot and open the installer. Your workspaces stay in place."
        )
        download = box.addButton("Download installer", QMessageBox.ButtonRole.AcceptRole)
        later = box.addButton("Later", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(later)
        box.setEscapeButton(later)

        def decide():
            if window is self._window and box.clickedButton() is download:
                if not QDesktopServices.openUrl(QUrl(release.installer_url)):
                    self._message(f"Could not open your browser. Download the installer from:\n{release.installer_url}",
                                  warning=True)

        self._show(box)
        box.finished.connect(decide)
