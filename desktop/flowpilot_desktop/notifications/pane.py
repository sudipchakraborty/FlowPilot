"""Native settings pane for the workspace host's notification service."""

import sqlite3
from dataclasses import replace

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QFrame, QGroupBox, QHBoxLayout, QLineEdit,
    QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from ..controls import button, text_label
from ..core import WorkspaceError
from ..password_field import PasswordField
from .settings import SMTP_PASSWORD_ENV, SmtpSettings


class NotificationSettingsPane(QWidget):
    """! Edit mail routing and view delivery status on the authoritative workspace host.

    @param service NotificationService to configure.
    @param snapshot Workspace snapshot giving available workflow statuses.
    @param parent Optional owning Qt widget.
    @param authorize Optional live authorization check run before saving rules.
    @param open_owner_recovery Optional callback for the linked owner's original
        workspace. The callback must check permissions in that workspace.
    """

    def __init__(self, service, snapshot, parent=None, *, authorize=None, open_owner_recovery=None):
        super().__init__(parent)
        self._service = service
        self._authorize = authorize
        self._open_owner_recovery = open_owner_recovery
        error_message = ""
        try:
            self._saved = service.settings()
        except (OSError, ValueError, sqlite3.Error):
            self._saved = SmtpSettings()
            error_message = "The saved notification configuration could not be opened."

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 4, 0, 0)
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        column.addWidget(scroll, 1)
        content = QWidget()
        scroll.setWidget(content)
        groups = QVBoxLayout(content)
        groups.setContentsMargins(4, 4, 8, 4)

        relay = QGroupBox("Password recovery and outgoing email")
        groups.addWidget(relay)
        relay_fields = QFormLayout(relay)
        relay_fields.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        if open_owner_recovery is not None:
            guidance = ("Your linked sign-in uses the email settings in your original workspace. "
                        "These settings apply to local accounts, project reports and notifications in this workspace.")
        else:
            guidance = ("Use your mail provider’s SMTP settings. Reset codes go to the recovery email "
                        "in each user’s profile. Progress Info reports work with notification rules off.")
        guide = text_label(guidance, "muted")
        guide.setWordWrap(True)
        relay_fields.addRow(guide)
        self.owner_recovery = None
        if open_owner_recovery is not None:
            self.owner_recovery = button("Configure my recovery email service…")
            self.owner_recovery.setAutoDefault(False)
            self.owner_recovery.clicked.connect(self._configure_owner_recovery)
            relay_fields.addRow(self.owner_recovery)
        self.sender = self._text(relay_fields, "Sender email", self._saved.sender, "sender@example.com")
        self.host = self._text(relay_fields, "SMTP host", self._saved.host, "smtp.example.com")
        self.port = QSpinBox()
        self.port.setAccessibleName("SMTP port")
        self.port.setRange(1, 65535)
        self.port.setValue(self._saved.port)
        self.security = QComboBox()
        self.security.setAccessibleName("Transport security")
        for label, key in (("STARTTLS", "starttls"), ("TLS", "tls"), ("Plain (trusted relay)", "plain")):
            self.security.addItem(label, key)
        self.security.setCurrentIndex(self.security.findData(self._saved.security))
        transport = QHBoxLayout()
        transport.addWidget(self.security, 1)
        transport.addWidget(text_label("Port"))
        transport.addWidget(self.port)
        relay_fields.addRow("Encryption", transport)
        self.username = self._text(relay_fields, "SMTP username", self._saved.username, "If the relay requires sign-in")
        self.password = PasswordField("SMTP password or app password", max_length=2560)
        relay_fields.addRow("SMTP password", self.password)
        self.forget_password = QCheckBox("Remove saved password when saving")
        relay_fields.addRow(self.forget_password)
        self.password_hint = text_label(role="muted")
        self.password_hint.setWordWrap(True)
        relay_fields.addRow(self.password_hint)
        self.security.currentIndexChanged.connect(self._set_default_port)
        self.security.currentIndexChanged.connect(self._password_options)
        self.forget_password.toggled.connect(self._password_options)
        self._attached = False
        self._read_credentials()

        rules = QGroupBox("Notification rules")
        groups.addWidget(rules)
        rule_fields = QFormLayout(rules)
        rule_fields.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.remind = QCheckBox("Remind when delivery is overdue")
        self.remind.setChecked(self._saved.overdue_enabled)
        rule_fields.addRow(self.remind)
        self.reminder_recipient = self._text(rule_fields, "Reminder fallback email",
                                             self._saved.reminder_recipient, "Optional")
        self.reminder_recipient.setToolTip("Used when the assigned person has no valid email address.")
        self.completed_status = self._status_field(rule_fields, "Completed status", "Standard completion names",
                                                   snapshot["statuses"], self._saved.completed_status_id)
        self.completed_status.setToolTip("Standard completion and cancellation names also count.")
        self.send_issues = QCheckBox("Send issues automatically")
        self.send_issues.setChecked(self._saved.auto_issue_enabled)
        rule_fields.addRow(self.send_issues)
        self.issue_recipient = self._text(rule_fields, "Issue recipient email", self._saved.issue_recipient)
        self.issue_status = self._status_field(rule_fields, "Issue status", "Standard issue names",
                                               snapshot["statuses"], self._saved.issue_status_id)
        self.issue_status.setToolTip("Work items explicitly marked as an issue also trigger an alert.")

        groups.addStretch()

        footer = QHBoxLayout()
        self.queue_status = text_label(role="muted")
        self.queue_status.setWordWrap(True)
        self.queue_status.setAccessibleName("Email queue status")
        footer.addWidget(self.queue_status, 1)
        self.save_button = button("Save email settings", primary=True)
        self.save_button.clicked.connect(self._save)
        footer.addWidget(self.save_button)
        column.addLayout(footer)
        self.message = text_label(error_message, "muted")
        self.message.setWordWrap(True)
        self.message.setVisible(bool(error_message))
        column.addWidget(self.message)

        self._refresh_status()
        timer = QTimer(self)
        timer.setInterval(5000)
        timer.timeout.connect(self._refresh_status)
        timer.start()

    @staticmethod
    def _text(form, label, value, placeholder=""):
        field = QLineEdit(value)
        field.setPlaceholderText(placeholder)
        field.setAccessibleName(label)
        field.setMaxLength(320)
        form.addRow(label, field)
        return field

    @staticmethod
    def _status_field(form, label, fallback, statuses, selected):
        field = QComboBox()
        field.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        field.setMinimumContentsLength(12)
        field.setAccessibleName(label)
        field.addItem(fallback, "")
        for status in statuses:
            field.addItem(status["name"], status["id"])
        index = field.findData(selected)
        if index < 0:
            field.addItem("Previously selected status (unavailable)", selected)
            index = field.count() - 1
        field.setCurrentIndex(index)
        form.addRow(label, field)
        return field

    def _set_default_port(self):
        if self.port.value() in (25, 465, 587):
            self.port.setValue({"plain": 25, "tls": 465, "starttls": 587}[self.security.currentData()])

    def showEvent(self, event):
        """! Keep drafts between tabs but clear unsaved passwords when the owning dialog closes."""
        super().showEvent(event)
        if not self._attached and isinstance(self.window(), QDialog):
            self.window().finished.connect(self._clear_password)
            self._attached = True

    def closeEvent(self, event):
        """! Clear a password when this pane is used in a standalone window."""
        self._clear_password()
        super().closeEvent(event)

    def _clear_password(self):
        self.password.setText("")
        self.password.mask()

    def _configure_owner_recovery(self):
        self.password.mask()
        self.message.hide()
        try:
            if self._authorize is not None:
                self._authorize()
            self._open_owner_recovery()
        except WorkspaceError as error:
            self._clear_password()
            self.message.setText(str(error))
            self.message.show()
        except (OSError, ValueError, sqlite3.Error):
            self.message.setText("Could not open the email settings in your original workspace.")
            self.message.show()

    def _read_credentials(self):
        try:
            self._has_password = self._service.credentials.saved(self._saved)
        except OSError:
            self._has_password = None
        self.forget_password.setVisible(bool(self._has_password))
        self.forget_password.setChecked(False)
        self._password_options()

    def _password_options(self):
        secure = self.security.currentData() != "plain"
        can_save = self._service.credentials.can_save and self._has_password is not None
        self.password.setEnabled(secure and can_save and not self.forget_password.isChecked())
        if not self.password.isEnabled():
            self._clear_password()
        self.password.setPlaceholderText("Saved on this computer · type to replace" if self._has_password
                                         else "Password or app password")
        if not secure:
            hint = "Password recovery requires STARTTLS or TLS. Plain SMTP supports reports and alerts without a login."
        elif not can_save:
            hint = f"Windows Credential Manager is unavailable. For SMTP sign-in, set {SMTP_PASSWORD_ENV} on this host."
        elif self._has_password:
            hint = "Changing the host, port, encryption or username removes the old password from Windows Credential Manager."
        elif self._saved.username and self._saved.credentials_available:
            hint = f"Using {SMTP_PASSWORD_ENV}. A saved password takes priority on this computer."
        else:
            hint = "Use STARTTLS or TLS for password recovery. Passwords are saved in Windows Credential Manager."
        self.password_hint.setText(hint)

    def _save(self):
        settings = replace(
            self._saved,
            host=self.host.text(), port=self.port.value(), security=self.security.currentData(),
            sender=self.sender.text().strip(), username=self.username.text().strip(),
            overdue_enabled=self.remind.isChecked(), reminder_recipient=self.reminder_recipient.text().strip(),
            completed_status_id=self.completed_status.currentData(),
            auto_issue_enabled=self.send_issues.isChecked(), issue_recipient=self.issue_recipient.text().strip(),
            issue_status_id=self.issue_status.currentData(),
        )
        try:
            if self._authorize is not None:
                self._authorize()
            settings = settings.validated()
            self._service.save_settings(settings, password=self.password.text(),
                                        forget_password=self.forget_password.isChecked())
        except WorkspaceError as error:
            self._clear_password()
            self.message.setText(str(error))
        except ValueError as error:
            self.message.setText(str(error))
        except OSError:
            self.message.setText("Could not save the SMTP login. Check Windows Credential Manager on this computer.")
        except sqlite3.Error:
            self.message.setText("The email settings could not be saved.")
        else:
            self._saved = settings
            self._clear_password()
            self._read_credentials()
            self.message.setText("Email settings saved.")
            self._refresh_status()
        self.message.show()

    def _refresh_status(self):
        try:
            status = self._service.status()
        except (OSError, sqlite3.Error):
            self.queue_status.setText("Notification queue unavailable.")
            return
        counts = f"{status.pending} pending · {status.sent} sent"
        scope = "Local account recovery" if self.owner_recovery else "Recovery email"
        if not self._saved.configured:
            recovery = f"{scope} needs an SMTP host and sender"
        elif self._saved.security == "plain":
            recovery = f"{scope} requires TLS or STARTTLS"
        elif self._has_password is None:
            recovery = f"{scope} cannot access the saved login"
        elif not self._has_password and not self._saved.credentials_available:
            recovery = f"{scope} needs an SMTP password"
        else:
            recovery = f"{scope} configured"
        if status.last_error:
            counts += f" · {status.last_error}"
        elif self._saved.overdue_enabled or self._saved.auto_issue_enabled:
            counts += " · Worker running" if status.running else " · Worker stopped"
        self.queue_status.setText(f"{recovery}\n{counts}")
