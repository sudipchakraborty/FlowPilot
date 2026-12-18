"""! Confirm the current account before showing private library data."""

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QVBoxLayout

from ..controls import button, text_label
from ..core import WorkspaceError
from ..password_field import PasswordField


class UnlockDialog(QDialog):
    """! Request a fresh password for a privileged task, without storing the secret.

    @param unlock Callable accepting the password and returning an authorized service.
    @param parent Window of the signed-in user.
    """

    def __init__(self, unlock, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Superuser")
        self.setMinimumWidth(390)
        self._unlock = unlock
        self.service = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        layout.addWidget(text_label("Confirm your password", "strong"))
        hint = text_label("Enter your current FlowPilot password to manage all users and workspaces in this library.",
                          "muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.password = PasswordField("Current password")
        self.password.setPlaceholderText("Current password")
        layout.addWidget(self.password)
        self.feedback = text_label()
        self.feedback.setObjectName("errorText")
        self.feedback.setWordWrap(True)
        self.feedback.hide()
        layout.addWidget(self.feedback)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.submit = button("Open Superuser", primary=True)
        buttons.addButton(self.submit, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.submit.setDefault(True)
        self.password.setFocus()

    def accept(self):
        """! Keep the dialog open on failure and never prefill a saved sign-in."""
        try:
            self.service = self._unlock(self.password.text())
        except (OSError, WorkspaceError) as error:
            self.feedback.setText(str(error) if isinstance(error, WorkspaceError) else "Unable to open the library.")
            self.feedback.show()
            self.password.setText("")
            self.password.mask()
            self.password.setFocus()
            return
        super().accept()

    def done(self, result):
        self.password.setText("")
        super().done(result)
