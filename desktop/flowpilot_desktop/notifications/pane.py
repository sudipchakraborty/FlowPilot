"""Native settings pane for the workspace host's notification service."""

import sqlite3
from dataclasses import replace

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QFrame, QGroupBox, QHBoxLayout, QLineEdit,
    QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from ..controls import button, text_label
from ..core import WorkspaceError
from .settings import SMTP_PASSWORD_ENV, SmtpSettings


class NotificationSettingsPane(QWidget):
    """! Edit mail routing and view delivery status on the authoritative workspace host.

    @param service NotificationService to configure.
    @param snapshot Workspace snapshot giving available workflow statuses.
    @param parent Optional owning Qt widget.
    @param authorize Optional live authorization check run before saving rules.
    """

    def __init__(self, service, snapshot, parent=None, *, authorize=None):
        super().__init__(parent)
        self._service = service
        self._authorize = authorize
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

        rules = QGroupBox("Notification rules")
        groups.addWidget(rules)
        rule_fields = QFormLayout(rules)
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

        relay = QGroupBox("SMTP relay")
        groups.addWidget(relay)
        relay_fields = QFormLayout(relay)
        self.host = self._text(relay_fields, "SMTP host", self._saved.host, "Hostname or IP address")
        self.port = QSpinBox()
        self.port.setAccessibleName("SMTP port")
        self.port.setRange(1, 65535)
        self.port.setValue(self._saved.port)
        relay_fields.addRow("SMTP port", self.port)
        self.security = QComboBox()
        self.security.setAccessibleName("Transport security")
        for label, key in (("STARTTLS", "starttls"), ("TLS", "tls"), ("Plain (trusted relay)", "plain")):
            self.security.addItem(label, key)
        self.security.setCurrentIndex(self.security.findData(self._saved.security))
        self.security.currentIndexChanged.connect(self._set_default_port)
        relay_fields.addRow("Transport security", self.security)
        self.sender = self._text(relay_fields, "Sender email", self._saved.sender)
        self.username = self._text(relay_fields, "SMTP username", self._saved.username, "Optional")
        secret = text_label(
            f"For authenticated SMTP, set {SMTP_PASSWORD_ENV} in the host process environment before launching FlowPilot.",
            "muted",
        )
        secret.setWordWrap(True)
        relay_fields.addRow(secret)
        groups.addStretch()

        footer = QHBoxLayout()
        self.queue_status = text_label(role="muted")
        self.queue_status.setWordWrap(True)
        self.queue_status.setAccessibleName("Email queue status")
        footer.addWidget(self.queue_status, 1)
        self.save_button = button("Save notifications", primary=True)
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
            self._service.save_settings(settings)
        except (ValueError, WorkspaceError) as error:
            self.message.setText(str(error))
        except (OSError, sqlite3.Error):
            self.message.setText("The notification settings could not be saved.")
        else:
            self._saved = settings
            self.message.setText("Notification settings saved.")
            self._refresh_status()
        self.message.show()

    def _refresh_status(self):
        try:
            status = self._service.status()
        except (OSError, sqlite3.Error):
            self.queue_status.setText("Notification queue unavailable.")
            return
        counts = f"{status.pending} pending · {status.sent} sent"
        if not self._saved.configured:
            detail = "SMTP relay setup needed"
        elif not self._saved.credentials_available:
            detail = f"Waiting for {SMTP_PASSWORD_ENV}"
        elif status.last_error:
            detail = status.last_error
        elif not (self._saved.overdue_enabled or self._saved.auto_issue_enabled):
            detail = "Email rules are off"
        elif not status.running:
            detail = "Delivery worker is stopped"
        else:
            detail = "Delivery worker is running"
        self.queue_status.setText(f"{counts}\n{detail}")
