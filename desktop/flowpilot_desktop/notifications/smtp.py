"""! Common SMTP delivery and notification outbox message construction."""

import os
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formatdate
from hashlib import sha256

from .credentials import SmtpCredentials
from .settings import SMTP_PASSWORD_ENV, SmtpSettings


@dataclass(frozen=True, slots=True)
class Notice:
    """! A single-recipient notification with a stable delivery key."""

    key: str
    recipient: str
    subject: str
    body: str


def send_email(settings: SmtpSettings, notice: Notice, *, credentials: SmtpCredentials | None = None) -> None:
    """! Deliver a notice through the configured SMTP relay.

    @param settings Relay configuration without the secret.
    @param notice Message and stable outbox identifier.
    @param credentials Optional workspace vault adapter. Legacy callers use the environment.
    @throws OSError The connection or configured credential is unavailable.
    @throws SMTPException The relay rejects the mail transaction.
    """
    password = credentials.password(settings) if credentials else os.environ.get(SMTP_PASSWORD_ENV)
    message = EmailMessage()
    message["From"] = settings.sender
    message["To"] = notice.recipient
    message["Subject"] = notice.subject
    message["Date"] = formatdate(usegmt=True)
    digest = sha256(notice.key.encode("utf-8", errors="surrogatepass")).hexdigest()
    message["Message-ID"] = f"<flowpilot.{digest}@{settings.sender.rsplit('@', 1)[1]}>"
    message.set_content(notice.body, cte="quoted-printable")
    send_message(settings, message, password=password)


def send_message(settings: SmtpSettings, message: EmailMessage, *, password: str | None) -> None:
    """! Deliver a prepared message using credentials resolved by the calling service.

    @param settings Validated relay settings, including the SMTP username.
    @param message Fully addressed mail, optionally containing attachments.
    @param password The relay credential, or None for unauthenticated delivery.
    """
    if settings.username and not password:
        raise OSError("The configured SMTP password is unavailable.")
    if settings.security == "tls":
        client = smtplib.SMTP_SSL(settings.host, settings.port, timeout=10, context=ssl.create_default_context())
    else:
        client = smtplib.SMTP(settings.host, settings.port, timeout=10)
    try:
        if settings.security == "starttls":
            client.starttls(context=ssl.create_default_context())
        if settings.username:
            client.login(settings.username, password)
        client.send_message(message)
    finally:
        try:
            client.quit()
        except OSError:
            # A failed QUIT does not undo a message already accepted by the relay.
            client.close()
