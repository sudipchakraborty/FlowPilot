"""! Send a user-submitted support request independently of workspace mail rules."""

import os
import smtplib
from dataclasses import dataclass, field, replace
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path, PureWindowsPath

from .core.mailbox import mailbox
from .notifications.settings import SmtpSettings
from .notifications.smtp import send_message
from .paths import data_directory, resource_root
from .remember_sign_in import RememberedSignIn
from .settings_file import read_settings_file


MAX_IMAGE_BYTES = 5 * 1024 * 1024
_GMAIL_HOST = "smtp.gmail.com"
_MAIL_KEYS = frozenset(("SMTP_HOST", "SMTP_PORT", "SMTP_SECURE", "SMTP_USER", "SMTP_PASSWORD", "SUPPORT_RECEIVER"))
_SIGNATURES = {"png": b"\x89PNG\r\n\x1a\n", "jpeg": b"\xff\xd8\xff"}


class SupportMailError(Exception):
    """! A setup or delivery error safe to display in the support form."""


class SupportCredentialError(SupportMailError):
    """! A missing or rejected credential that can be corrected through email setup."""


@dataclass(frozen=True, slots=True)
class SupportImage:
    """! An image already decoded and cleaned by the attachment picker."""

    filename: str
    content: bytes = field(repr=False)
    subtype: str

    def validated(self) -> "SupportImage":
        """! Bound the preprocessed image and remove any local folder from the filename."""
        filename = PureWindowsPath(self.filename).name if isinstance(self.filename, str) else ""
        if not filename or not filename.isprintable() or len(filename) > 255:
            raise ValueError("Choose an image with a valid filename.")
        if (not isinstance(self.subtype, str) or self.subtype not in _SIGNATURES or not isinstance(self.content, bytes)
                or len(self.content) > MAX_IMAGE_BYTES or not self.content.startswith(_SIGNATURES[self.subtype])):
            raise ValueError("Choose a PNG or JPEG image up to 5 MiB.")
        return replace(self, filename=filename)


@dataclass(frozen=True, slots=True)
class SupportRequest:
    """! Only fields supplied or confirmed by the user on the support form."""

    subject: str
    description: str
    reply_to: str = ""
    name: str = ""
    image: SupportImage | None = None

    def validated(self) -> "SupportRequest":
        """! Return a cleaned copy, rejecting invalid fields before any SMTP request."""
        if any(not isinstance(value, str) for value in (self.subject, self.description, self.name, self.reply_to)):
            raise ValueError("Check the text fields in the support request.")
        if self.image is not None and not isinstance(self.image, SupportImage):
            raise ValueError("Choose a PNG or JPEG image.")
        if not self.subject.strip() or len(self.subject.strip()) > 160 or not self.subject.isprintable():
            raise ValueError("Enter a subject on one line, up to 160 characters.")
        if not self.description.strip() or len(self.description.strip()) > 12000 or "\x00" in self.description:
            raise ValueError("Enter a description of up to 12,000 characters.")
        if not self.name.isprintable() or len(self.name.strip()) > 100:
            raise ValueError("Enter a name on one line, up to 100 characters.")
        address = mailbox(self.reply_to)
        if self.reply_to.strip() and (not address or len(address) > 254):
            raise ValueError("Enter a valid reply email address of up to 254 characters.")
        return replace(self, subject=self.subject.strip(), description=self.description.strip(),
                       name=self.name.strip(), reply_to=address,
                       image=self.image.validated() if self.image is not None else None)


def _message(settings: SmtpSettings, receiver: str, request: SupportRequest) -> EmailMessage:
    """! Build mail with the configured sender and destination, plus optional reply information."""
    message = EmailMessage()
    message["From"] = settings.sender
    message["To"] = receiver
    message["Subject"] = f"[FlowPilot Support] {request.subject}"
    message["Date"] = formatdate(usegmt=True)
    message["Message-ID"] = make_msgid(domain=settings.sender.rsplit("@", 1)[1])
    contact = []
    if request.name:
        contact.append(f"Name: {request.name}")
    if request.reply_to:
        message["Reply-To"] = request.reply_to
        contact.append(f"Reply email: {request.reply_to}")
    body = "\n".join(contact) + "\n\n" if contact else ""
    message.set_content(body + request.description, cte="quoted-printable")
    if request.image is not None:
        image = request.image
        message.add_attachment(image.content, maintype="image", subtype=image.subtype, filename=image.filename)
    return message


class SupportMail:
    """! Deliver one request directly through a support-specific SMTP account.

    @param environ Optional explicit mapping, bypassing file and process settings.
    @param vault Optional credential adapter implementing available, load, save and forget.
    @param env_path Optional override for the private .env beside the app's data directory.
    """

    def __init__(self, *, environ=None, vault=None, env_path: Path | None = None):
        file_settings = {}
        if environ is None:
            path = env_path or data_directory(resource_root()).parent / ".env"
            file_settings = read_settings_file(path, _MAIL_KEYS)
            environ = os.environ
        # Credentials and their destination must always come from the same source.
        self.uses_env_file = bool(file_settings)
        self._env = file_settings or {key: environ[key] for key in _MAIL_KEYS if key in environ}
        secure = self._env.get("SMTP_SECURE", "true").strip().lower()
        if secure not in ("true", "false"):
            raise ValueError("Set SMTP_SECURE to true for TLS or false for STARTTLS.")
        try:
            port = int(self._env.get("SMTP_PORT", "465" if secure == "true" else "587"))
        except (TypeError, ValueError):
            raise ValueError("Enter a valid support SMTP port.") from None
        user = self._env.get("SMTP_USER", "")
        self._settings = SmtpSettings(
            host=self._env.get("SMTP_HOST", _GMAIL_HOST), port=port,
            security="tls" if secure == "true" else "starttls", username=user, sender=user,
        ).validated()
        self._receiver = mailbox(self._env.get("SUPPORT_RECEIVER", "info@sukalyanai.com"))
        if not self.receiver or (self._env and not self.settings.configured):
            raise ValueError("Check the support SMTP host, sender and recipient email addresses.")
        self._vault = None
        if not self.uses_env_file and self.settings.configured:
            self._vault = RememberedSignIn("FlowPilot Support SMTP") if vault is None else vault
        self._scope = f"{self.settings.security}://{self.settings.host.casefold()}:{port}/{self.settings.username}"

    @property
    def settings(self) -> SmtpSettings:
        """! The fixed relay associated with the credential scope."""
        return self._settings

    @property
    def receiver(self) -> str:
        """! The configured recipient shown to the user before submitting."""
        return self._receiver

    def _password(self, value: str) -> str:
        if not isinstance(value, str) or not value.isprintable() or value.strip() in ("", "YOUR_GOOGLE_APP_PASSWORD"):
            return ""
        # Google displays its app passwords in space-separated groups.
        return value.replace(" ", "") if self.settings.host.casefold() == _GMAIL_HOST else value

    def _saved_password(self) -> str:
        if self.can_save_password:
            try:
                entry = self._vault.load(self._scope)
            except OSError:
                return ""
            if entry and entry[0] == self.settings.username:
                return self._password(entry[1])
        return ""

    @property
    def can_save_password(self) -> bool:
        """! Whether the local credential adapter is available."""
        return self._vault is not None and self._vault.available

    @property
    def password_saved(self) -> bool:
        """! Check only the exact configured relay and sender."""
        return bool(self._saved_password())

    @property
    def password_from_environment(self) -> bool:
        """! Whether a support password is available as an environment fallback."""
        return bool(self._password(self._env.get("SMTP_PASSWORD", "")))

    def save_password(self, password: str) -> None:
        """! Store a password for this relay in the current user's protected vault."""
        password = self._password(password)
        if not password:
            raise SupportMailError("Enter a valid support email app password.")
        if not self.can_save_password:
            raise SupportMailError("Windows Credential Manager is unavailable. Set SMTP_PASSWORD instead.")
        try:
            self._vault.save(self._scope, self.settings.username, password)
        except OSError:
            raise SupportMailError("Could not save the support email password in Windows Credential Manager.") from None

    def forget_password(self) -> None:
        """! Remove only this support relay's saved credential."""
        if not self.can_save_password:
            raise SupportMailError("No local support credential store is available.")
        try:
            self._vault.forget(self._scope)
        except OSError:
            raise SupportMailError(
                "Could not remove the support email password from Windows Credential Manager."
            ) from None

    def send(self, request: SupportRequest) -> None:
        """! Deliver once without storing the request or exposing SMTP failure details."""
        try:
            request = request.validated()
        except ValueError:
            raise SupportMailError("Check the support request fields and attachment.") from None
        password = self._saved_password() or self._password(self._env.get("SMTP_PASSWORD", ""))
        if not password:
            raise SupportCredentialError("Support email is not configured on this computer.")
        try:
            send_message(self.settings, _message(self.settings, self.receiver, request), password=password)
        except smtplib.SMTPAuthenticationError:
            raise SupportCredentialError("Support email sign-in failed.") from None
        except smtplib.SMTPException:
            raise SupportMailError(
                "The mail server could not accept the support request. Please try again later."
            ) from None
        except (OSError, ValueError):
            raise SupportMailError(
                "Could not connect to the support mail server. Check your connection and try again."
            ) from None
