"""! Name a personal workspace or provision an independent import."""

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QLineEdit

from .controls import button, text_label
from .core import WorkspaceError
from .password_field import PasswordField


class CreateWorkspaceDialog(QDialog):
    """! Create a workspace using an injected local provisioning service.

    @param create Callable taking just a name. Imports also pass administrator credentials.
    @param parent Optional owner of the dialog.
    @param username Current local user, or suggested administrator for an import.
    @param import_name Optional destination name for an independent import.
    @param summary Plain text describing an import and its source.
    """

    def __init__(self, create, parent=None, *, username="", import_name="", summary=""):
        super().__init__(parent)
        self._create = create
        self._importing = bool(import_name)
        self.created = None
        self.setWindowTitle("Import workspace" if import_name else "Create workspace")
        self.setMinimumWidth(470)
        form = QFormLayout(self)
        form.setContentsMargins(20, 18, 20, 18)
        form.setSpacing(12)
        help_text = text_label(summary or f"Create an empty workspace for {username}. It will open right away.", "muted")
        help_text.setWordWrap(True)
        form.addRow(help_text)
        self.name = QLineEdit()
        self.name.setAccessibleName("Workspace name")
        self.name.setMaxLength(80)
        self.name.setText(import_name)
        form.addRow("Workspace name", self.name)

        if self._importing:
            self._administrator_fields(form, username)

        self.feedback = text_label()
        self.feedback.setObjectName("errorText")
        self.feedback.setWordWrap(True)
        form.addRow(self.feedback)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.submit = button("Import and make active" if import_name else "Create workspace", primary=True)
        buttons.addButton(self.submit, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.submit.setDefault(True)
        self.name.setFocus()

    def _administrator_fields(self, form, username):
        form.addRow(text_label("Administrator", "strong"))
        self.username = QLineEdit(username)
        self.username.setAccessibleName("Username")
        self.username.setMaxLength(80)
        self.password = PasswordField("Password")
        self.password.setPlaceholderText("At least 10 characters")
        self.repeat = PasswordField("Confirm password")
        self.email = QLineEdit()
        self.email.setAccessibleName("Recovery email")
        self.email.setMaxLength(254)
        self.email.setPlaceholderText("Optional")
        form.addRow("Username", self.username)
        form.addRow("Password", self.password)
        form.addRow("Confirm password", self.repeat)
        form.addRow("Recovery email", self.email)

    def accept(self):
        """! Keep the form open on validation or creation errors."""
        name = self.name.text().strip()
        if not name:
            self.feedback.setText("Enter a workspace name.")
            self.name.setFocus()
            return
        fields = ()
        if self._importing:
            username, password = self.username.text().strip(), self.password.text()
            if not username:
                self.feedback.setText("Enter a username for the administrator.")
                self.username.setFocus()
                return
            if not 10 <= len(password) <= 256:
                self.feedback.setText("Use a password with 10–256 characters.")
                self.password.setFocus()
                return
            if password != self.repeat.text():
                self.feedback.setText("The passwords do not match.")
                self.repeat.setFocus()
                return
            fields = (username, password, self.email.text().strip())
        try:
            self.created = self._create(name, *fields)
        except (OSError, ValueError, WorkspaceError) as error:
            self.feedback.setText(str(error))
        else:
            super().accept()

    def done(self, result):
        """! Clear both password fields on acceptance, cancellation or close."""
        if self._importing:
            for field in (self.password, self.repeat):
                field.setText("")
                field.mask()
        super().done(result)
