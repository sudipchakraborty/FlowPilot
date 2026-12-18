"""Workspace-local settings for FlowPilot email."""

import os
from dataclasses import dataclass, replace

from ..core.mailbox import mailbox


SMTP_PASSWORD_ENV = "FLOWPILOT_SMTP_PASSWORD"
SMTP_SECURITY_CHOICES = ("starttls", "tls", "plain")


@dataclass(frozen=True, slots=True)
class SmtpSettings:
    """! Settings for an optional SMTP relay and the two notification rules.

    The local credential vault or host process environment supplies passwords at send time.
    """

    host: str = ""
    port: int = 587
    security: str = "starttls"
    username: str = ""
    sender: str = ""
    overdue_enabled: bool = False
    reminder_recipient: str = ""
    completed_status_id: str = ""
    auto_issue_enabled: bool = False
    issue_recipient: str = ""
    issue_status_id: str = ""

    @property
    def configured(self) -> bool:
        """! Whether a relay and sender have been configured."""
        return bool(self.host and self.sender)

    @property
    def credentials_available(self) -> bool:
        """! Whether this process can send without a workspace vault entry."""
        return not self.username or bool(os.environ.get(SMTP_PASSWORD_ENV))

    def validated(self) -> "SmtpSettings":
        """! Normalize address fields and reject incomplete or unsafe settings."""
        text_values = (self.host, self.username, self.sender, self.reminder_recipient, self.completed_status_id,
                       self.issue_recipient, self.issue_status_id)
        if any(not isinstance(value, str) for value in text_values):
            raise ValueError("The saved SMTP configuration has invalid text fields.")
        if type(self.overdue_enabled) is not bool or type(self.auto_issue_enabled) is not bool:
            raise ValueError("The saved SMTP configuration has invalid notification rules.")
        if self.security not in SMTP_SECURITY_CHOICES:
            raise ValueError("Choose a supported SMTP connection type.")
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError("Enter a valid SMTP port between 1 and 65535.")
        host = self.host.strip()
        if len(host) > 253 or any(not (char.isalnum() or char in ".:-_") for char in host):
            raise ValueError("Enter an SMTP hostname or IP address.")
        if len(self.username) > 320 or any(ord(char) < 32 for char in self.username):
            raise ValueError("Enter a valid SMTP username.")
        if self.security == "plain" and self.username.strip():
            raise ValueError("Use TLS or STARTTLS when the SMTP relay requires a username.")
        addresses = {}
        for field, label in (("sender", "sender"), ("reminder_recipient", "reminder fallback"),
                             ("issue_recipient", "issue recipient")):
            value = getattr(self, field)
            address = mailbox(value)
            if value and not address:
                raise ValueError(f"Enter a valid {label} email address.")
            addresses[field] = address
        if self.overdue_enabled or self.auto_issue_enabled:
            if not host or not addresses["sender"]:
                raise ValueError("Enter the SMTP host and sender before enabling notifications.")
        if self.auto_issue_enabled and not addresses["issue_recipient"]:
            raise ValueError("Enter an email address to receive issue notifications.")
        if self.issue_status_id and self.issue_status_id == self.completed_status_id:
            raise ValueError("Choose different workflow statuses for completion and issues.")
        return replace(self, host=host, username=self.username.strip(), **addresses)
