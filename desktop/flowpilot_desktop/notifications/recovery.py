"""! Deliver password recovery codes through a workspace's SMTP configuration."""

from collections.abc import Callable
from functools import partial
from sqlite3 import Error as SqliteError
from uuid import uuid4

from ..collaboration.recovery import CODE_LIFETIME_SECONDS
from ..core.errors import WorkspaceError
from .credentials import SmtpCredentials
from .settings import SmtpSettings
from .smtp import Notice, send_email


class RecoveryEmail:
    """! Read current workspace relay settings and deliver recovery mail directly.

    @param read_settings Callable returning this workspace's SMTP settings.
    @param transport Optional SMTP delivery adapter.
    @param credentials Optional host vault shared with the workspace notification service.
    """

    def __init__(self, read_settings: Callable[[], SmtpSettings], *, transport=None,
                 credentials: SmtpCredentials | None = None):
        self._read_settings = read_settings
        self._credentials = credentials
        self._transport = transport or partial(send_email, credentials=credentials)

    def _settings(self) -> SmtpSettings:
        message = "Password recovery email is unavailable. Ask a workspace administrator to configure SMTP with TLS or STARTTLS."
        try:
            settings = self._read_settings().validated()
            available = (settings.credentials_available if self._credentials is None
                         else not settings.username or bool(self._credentials.password(settings)))
        except (OSError, SqliteError, ValueError) as error:
            raise WorkspaceError(message, code="recovery_mail_unavailable", status=503) from error
        if not settings.configured or not available or settings.security == "plain":
            raise WorkspaceError(message, code="recovery_mail_unavailable", status=503)
        return settings

    def require_available(self) -> None:
        """! Report missing relay setup without using any account information."""
        self._settings()

    def send_code(self, recipient: str, code: str) -> None:
        """! Deliver a reset code to the registered mailbox without writing it to the outbox."""
        settings = self._settings()
        self._transport(settings, Notice(
            uuid4().hex, recipient, "FlowPilot password reset code",
            f"Your FlowPilot password reset code is {code}.\n\n"
            f"Enter this code in the FlowPilot password reset window within {CODE_LIFETIME_SECONDS // 60} minutes. "
            "If you did not request a reset, you can ignore this email.",
        ))
