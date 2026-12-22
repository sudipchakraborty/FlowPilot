"""! Reusable Qt dialog for resetting a password with an emailed code."""

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLineEdit

from .background import BackgroundJob
from .controls import button, text_label
from .password_field import PasswordField


class PasswordRecoveryDialog(QDialog):
    """! Request a code and reset credentials through an injected recovery service.

    @param request_code Callable accepting the username and recovery email.
    @param reset_password Callable accepting the username, email, code, and new password.
    @param username Optional initial username from the sign-in form.
    @param workspace_required Require a typed workspace name as the final argument to both callbacks.
    @param parent Optional Qt parent widget.
    """

    def __init__(self, request_code, reset_password, *, username="", workspace_required=False, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Reset password")
        self.setMinimumWidth(460)
        self.request_code = request_code
        self.reset_password = reset_password
        self._resetting = False
        self.form = QFormLayout(self)
        instructions = ("Enter the workspace name, username and recovery email." if workspace_required
                        else "Enter your username and recovery email for this workspace.")
        help_text = text_label(f"{instructions} Only this workspace’s password will change.", "muted")
        help_text.setWordWrap(True)
        self.form.addRow(help_text)

        self.workspace_name = None
        if workspace_required:
            self.workspace_name = QLineEdit()
            self.workspace_name.setAccessibleName("Workspace name")
            self.workspace_name.setToolTip("To change the workspace after submitting, reopen Forgot password.")
            self.workspace_name.setMaxLength(91)  # 80 characters plus a duplicate-name suffix.
            self.form.addRow("Workspace name", self.workspace_name)
        self.username = QLineEdit(username)
        self.username.setAccessibleName("Username")
        self.username.setMaxLength(80)
        self.email = QLineEdit()
        self.email.setAccessibleName("Recovery email")
        self.email.setMaxLength(254)
        self.code = QLineEdit()
        self.code.setAccessibleName("Email reset code")
        self.code.setMaxLength(64)
        self.password = PasswordField("New password")
        self.password.setPlaceholderText("At least 10 characters")
        self.confirm = PasswordField("Confirm new password")
        self.send = button("Email reset code")
        self.send.clicked.connect(self._request_code)
        self.email.returnPressed.connect(self._request_code)
        self.have_code = button("I have a code")
        self.have_code.clicked.connect(self._show_code_fields)
        self.save = button("Set new password", primary=True)
        self.save.clicked.connect(self._reset_password)
        self.confirm.returnPressed.connect(self._reset_password)

        self.form.addRow("Username", self.username)
        self.form.addRow("Recovery email", self.email)
        actions = QHBoxLayout()
        actions.addWidget(self.send)
        actions.addWidget(self.have_code)
        actions.addStretch()
        self.form.addRow(actions)
        self.form.addRow("Reset code", self.code)
        self.form.addRow("New password", self.password)
        self.form.addRow("Confirm password", self.confirm)
        self.form.addRow(self.save)
        self.feedback = text_label()
        self.feedback.setWordWrap(True)
        self.form.addRow(self.feedback)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.buttons.rejected.connect(self.reject)
        self.form.addRow(self.buttons)
        for action in (self.send, self.have_code, self.save, self.buttons.button(QDialogButtonBox.StandardButton.Cancel)):
            action.setAutoDefault(False)
        for field in (self.code, self.password, self.confirm, self.save):
            self.form.setRowVisible(field, False)

        self.job = BackgroundJob(self)
        self.job.finished.connect(self._completed)
        (self.workspace_name or (self.email if username else self.username)).setFocus()

    def _message(self, message, *, failed=False):
        self.feedback.setObjectName("errorText" if failed else "")
        self.feedback.style().unpolish(self.feedback)
        self.feedback.style().polish(self.feedback)
        self.feedback.setText(message)

    def _set_busy(self, busy):
        if self.workspace_name is not None:
            # Both requesting a code and submitting an existing one bind this dialog.
            self.workspace_name.setReadOnly(True)
            self.workspace_name.setDisabled(busy)
        for widget in (self.username, self.email, self.code, self.password, self.confirm, self.send,
                       self.have_code, self.save):
            widget.setDisabled(busy)
        self.buttons.setDisabled(busy and self._resetting)

    def _show_code_fields(self):
        for field in (self.code, self.password, self.confirm, self.save):
            self.form.setRowVisible(field, True)
        self.have_code.hide()
        self.code.setFocus()

    def _details(self):
        """! Validate inputs on the UI thread and preserve the direct and LAN callback signatures."""
        workspace = ()
        if self.workspace_name is not None:
            name = self.workspace_name.text().strip()
            if not name:
                self._message("Enter the workspace name.", failed=True)
                self.workspace_name.setFocus()
                return None
            workspace = (name,)
        username, email = self.username.text().strip(), self.email.text().strip()
        if not username or not email:
            self._message("Enter your username and recovery email.", failed=True)
            return None
        return username, email, workspace

    def _request_code(self):
        if self.job.running:
            return
        details = self._details()
        if details is None:
            return
        username, email, workspace = details
        self._resetting = False
        self._message("Requesting a reset code…")
        self._set_busy(True)
        self.job.start(self.request_code, username, email, *workspace)

    def _reset_password(self):
        if self.job.running or self.save.isHidden():
            return
        details = self._details()
        if details is None:
            return
        username, email, workspace = details
        password = self.password.text()
        if not self.code.text().strip() or not password:
            self._message("Enter the reset code and a new password.", failed=True)
            return
        if password != self.confirm.text():
            self._message("The passwords do not match.", failed=True)
            return
        self._resetting = True
        self._message("Updating your password…")
        self._set_busy(True)
        self.job.start(self.reset_password, username, email, self.code.text().strip(), password, *workspace)

    def _completed(self, _result, error):
        resetting = self._resetting
        self._resetting = False
        self._set_busy(False)
        if error is not None:
            self._message(str(error), failed=True)
        elif resetting:
            self.accept()
        else:
            self._show_code_fields()
            self._message("If recovery is available for these details, check your email for a code. It expires in 10 minutes.")

    def done(self, result):
        """! Discard the entered workspace, email, code, and passwords when closing."""
        if self.workspace_name is not None:
            self.workspace_name.setText("")
        for field in (self.email, self.code, self.password, self.confirm):
            field.setText("")
        super().done(result)

    def reject(self):
        """! Keep the result visible while a password update is in progress."""
        if not (self.job.running and self._resetting):
            super().reject()
