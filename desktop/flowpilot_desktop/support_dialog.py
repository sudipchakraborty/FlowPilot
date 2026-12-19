"""! Desktop forms for submitting support requests and configuring local delivery."""

from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QGridLayout, QHBoxLayout, QLineEdit,
    QPlainTextEdit, QVBoxLayout,
)

from .background import BackgroundJob
from .controls import button, text_label
from .core import WorkspaceError
from .password_field import PasswordField
from .support_image import load_support_image
from .support_mail import SupportCredentialError, SupportMail, SupportMailError, SupportRequest


def _action(title, callback, *, primary=False):
    """! Require an explicit button activation, even when Enter is pressed in a field."""
    control = button(title, primary=primary)
    control.setAutoDefault(False)
    control.clicked.connect(callback)
    return control


def _feedback():
    label = text_label()
    label.setObjectName("errorText")
    label.setWordWrap(True)
    label.hide()
    return label


class SupportDialog(QDialog):
    """! Compose one request in memory and send it without blocking the UI.

    @param mail Support delivery service for this computer.
    @param name Optional editable display name for the request.
    @param authorize_setup Callback that verifies local admin access, or None to hide setup.
    """

    def __init__(self, mail: SupportMail, *, name="", authorize_setup=None, parent=None):
        super().__init__(parent)
        self._mail = mail
        self._authorize_setup = authorize_setup
        self._image = None
        self._job = BackgroundJob(self)
        self._job.finished.connect(self._completed)
        self.setWindowTitle("Contact support")
        available = self.screen().availableGeometry()
        compact = available.height() < 600
        self.resize(min(560, available.width() - 24), min(540, available.height() - 56))
        layout = QVBoxLayout(self)
        margin = 10 if compact else 18
        layout.setContentsMargins(20, margin, 20, margin)
        layout.setSpacing(6 if compact else 10)
        layout.addWidget(text_label("Contact support", "heading"))
        destination = text_label(f"Send a message to {mail.receiver}", "muted")
        destination.setWordWrap(True)
        layout.addWidget(destination)

        fields = QGridLayout()
        fields.setHorizontalSpacing(12)
        fields.setVerticalSpacing(4 if compact else 6)
        self.subject = QLineEdit()
        self.subject.setMaxLength(160)
        self.subject.setPlaceholderText("What do you need help with?")
        self.description = QPlainTextEdit()
        self.description.setMinimumHeight(60 if compact else 90)
        self.description.setTabChangesFocus(True)
        self.description.setPlaceholderText("Describe what happened and what you expected. Leave out passwords.")
        self.name = QLineEdit()
        self.name.setMaxLength(100)
        self.name.setText(name or "")
        self.reply_to = QLineEdit()
        self.reply_to.setMaxLength(254)
        self.reply_to.setPlaceholderText("Where can we reply?")
        for field, title, row, column, width in (
            (self.subject, "Subject", 0, 0, 2),
            (self.description, "Description", 2, 0, 2),
            (self.name, "Your name (optional)", 4, 0, 1),
            (self.reply_to, "Reply email (optional)", 4, 1, 1),
        ):
            label = text_label(title, "strong")
            label.setBuddy(field)
            field.setAccessibleName(title)
            fields.addWidget(label, row, column, 1, width)
            fields.addWidget(field, row + 1, column, 1, width)
        fields.setRowStretch(3, 1)
        layout.addLayout(fields, 1)

        layout.addWidget(text_label("Image (optional)", "strong"))
        attachment = QHBoxLayout()
        self.browse = _action("Browse…", self._browse)
        self.preview = text_label()
        self.preview.setAccessibleName("Attached image preview")
        self.image_info = text_label("", "muted")
        self.remove = _action("Remove", self._remove_image)
        attachment.addWidget(self.browse)
        attachment.addWidget(self.preview)
        attachment.addWidget(self.image_info, 1)
        attachment.addWidget(self.remove)
        layout.addLayout(attachment)
        self.feedback = _feedback()
        layout.addWidget(self.feedback)
        self._remove_image()

        actions = QHBoxLayout()
        self.setup = _action("Email setup…", self._open_setup)
        self.setup.setVisible(authorize_setup is not None and not mail.uses_env_file and mail.settings.configured)
        actions.addWidget(self.setup)
        actions.addStretch()
        actions.addWidget(_action("Cancel", self.reject))
        self.submit = _action("Submit", self._submit, primary=True)
        actions.addWidget(self.submit)
        layout.addLayout(actions)
        self.subject.setFocus()

    def _error(self, message):
        self.feedback.setText(message)
        self.feedback.show()

    def _browse(self):
        """! Replace the previous image only after a successful read and preview."""
        filename, _ = QFileDialog.getOpenFileName(self, "Attach an image", "", "Images (*.png *.jpg *.jpeg)")
        if not filename:
            return
        try:
            image, thumbnail = load_support_image(filename)
        except ValueError as error:
            self._error(str(error))
            return
        self._image = image
        self.preview.setPixmap(QPixmap.fromImage(thumbnail))
        self.image_info.setText(f"{image.filename}  ·  {max(1, round(len(image.content) / 1024)):,} KiB")
        self.preview.show()
        self.remove.show()
        self.feedback.hide()

    def _remove_image(self):
        self._image = None
        self.preview.clear()
        self.preview.hide()
        self.remove.hide()
        self.image_info.setText("PNG or JPG, up to 5 MiB")
        self.feedback.hide()

    def _open_setup(self):
        if self._authorize_setup is None or self.setup.isHidden():
            return
        try:
            self._authorize_setup()
        except (WorkspaceError, OSError) as error:
            self._error(str(error) if isinstance(error, WorkspaceError) else "Could not verify administrator access.")
            return
        setup = SupportEmailSetup(self._mail, self._authorize_setup, self)
        try:
            if setup.exec() == QDialog.DialogCode.Accepted:
                self.feedback.hide()
        finally:
            setup.deleteLater()

    def _submit(self):
        if self._job.running:
            return
        try:
            request = SupportRequest(subject=self.subject.text(), description=self.description.toPlainText(),
                                     reply_to=self.reply_to.text(), name=self.name.text(), image=self._image).validated()
        except ValueError as error:
            self._error(str(error))
            return
        self.feedback.hide()
        self.submit.setText("Sending…")
        self.setEnabled(False)
        self._job.start(self._mail.send, request)

    def reject(self):
        """! Keep the form open while the server is accepting the message."""
        if not self._job.running:
            super().reject()

    def _completed(self, _result, error):
        if error is None:
            self.accept()
            return
        self.setEnabled(True)
        self.submit.setText("Submit")
        if isinstance(error, SupportCredentialError):
            if self._authorize_setup is None:
                next_step = "Ask a local administrator to check the app password."
            elif self._mail.uses_env_file or not self._mail.settings.configured:
                next_step = "Check SMTP_USER and SMTP_PASSWORD in .env, then reopen Support."
            else:
                next_step = "Open Email setup to check the app password."
            self._error(f"{error} {next_step}")
        elif isinstance(error, SupportMailError):
            self._error(str(error))
        else:
            self._error("Could not send your message. Please try again.")


class SupportEmailSetup(QDialog):
    """! Set or remove a support credential without displaying a saved password.

    @param mail Service bound to the configured sender and SMTP host.
    @param authorize Recheck local administrator access before each change.
    """

    def __init__(self, mail: SupportMail, authorize, parent=None):
        super().__init__(parent)
        self._mail = mail
        self._authorize = authorize
        self.setWindowTitle("Support email setup")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        layout.addWidget(text_label("Support email setup", "heading"))
        settings = mail.settings
        layout.addWidget(text_label(settings.sender, "strong"))
        layout.addWidget(text_label(f"{settings.host}  ·  {settings.port}  ·  {settings.security.upper()}", "muted"))
        saved = mail.password_saved
        status = "Enter the sender’s app password to save it in Windows Credential Manager for this Windows account."
        if not mail.can_save_password:
            status = "Windows Credential Manager is unavailable. Configure SMTP_PASSWORD in the app environment."
        elif saved:
            status = "An app password is saved in Windows Credential Manager. Enter a new one to replace it."
        if mail.password_from_environment:
            status += " SMTP_PASSWORD is available when no saved password is set."
        hint = text_label(status, "muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.password = PasswordField("App password")
        self.password.setPlaceholderText("App password")
        self.password.setEnabled(mail.can_save_password)
        layout.addWidget(self.password)
        self.forget = QCheckBox("Remove saved app password")
        self.forget.setVisible(saved)
        self.forget.toggled.connect(self.password.setDisabled)
        self.forget.toggled.connect(self.password.clear)
        layout.addWidget(self.forget)
        self.feedback = _feedback()
        layout.addWidget(self.feedback)
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(_action("Cancel", self.reject))
        self.save = _action("Save", self._save, primary=True)
        self.save.setEnabled(mail.can_save_password)
        actions.addWidget(self.save)
        layout.addLayout(actions)
        self.resize(440, self.heightForWidth(440))

    def _save(self):
        try:
            self._authorize()
            if self.forget.isChecked():
                self._mail.forget_password()
            else:
                self._mail.save_password(self.password.text())
        except (WorkspaceError, OSError, SupportMailError) as error:
            self.feedback.setText("Could not verify administrator access." if isinstance(error, OSError) else str(error))
            self.feedback.show()
            return
        self.accept()

    def done(self, result):
        """! Clear sensitive entry on save, cancellation or forced sign-out."""
        self.password.clear()
        self.password.mask()
        super().done(result)
