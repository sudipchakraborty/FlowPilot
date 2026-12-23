"""! Send a project report once using the active workspace's outgoing email settings."""

import re
import smtplib
import sqlite3
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from .core.mailbox import mailbox
from .core.note_entries import note_title
from .notifications.smtp import send_message


class ProgressMailError(Exception):
    """! A setup or delivery problem safe to display without SMTP or credential details."""


def report_filename(project_key: str, note_field="comments") -> str:
    """! Return a portable filename shared by Save As and the PDF attachment."""
    key = re.sub(r"[^A-Za-z0-9_-]+", "-", project_key)[:80].strip("-_") or "Project"
    return f"{key}-{note_title(note_field).replace(' ', '-')}.pdf"


def send_progress_pdf(service, recipient: str, project_key: str, project_title: str, pdf: bytes,
                      *, expected_settings=None, note_field="comments") -> None:
    """! Submit one report to the workspace relay without queuing or retrying it.

    @param service Workspace provider with settings() and credentials.password(settings).
    @param recipient Single mailbox selected by the user.
    @param project_key Display key used in the email and attachment filename.
    @param project_title Project title as shown in the report.
    @param pdf Rendered report bytes, never a local path.
    @param expected_settings Optional settings shown when the user chose the recipient.
    @param note_field Project history shown in the subject and attachment name.
    @throws ProgressMailError Invalid input, unavailable configuration or unconfirmed delivery.
    """
    address = mailbox(recipient)
    if not address or len(address) > 254:
        raise ProgressMailError("Select one valid address from the mailing list.")
    if not isinstance(pdf, bytes) or not pdf.startswith(b"%PDF-"):
        raise ProgressMailError("The PDF could not be prepared. Check the report and try again.")
    if service is None:
        raise ProgressMailError("Open the workspace on its host computer to send email.")
    try:
        settings = service.settings().validated()
        if not settings.configured:
            raise ProgressMailError("Set up outgoing email in Workspace settings → Email & notifications.")
        if expected_settings is not None and settings != expected_settings:
            raise ProgressMailError("Email settings changed. Reopen Send to review the sender.")
        password = service.credentials.password(settings) if settings.username else None
    except (OSError, sqlite3.Error, ValueError):
        raise ProgressMailError("Could not read the workspace email settings. Check Email & notifications.") from None
    if settings.username and not password:
        raise ProgressMailError("Set the SMTP password in Workspace settings → Email & notifications.")

    # Imported project keys and titles can contain line breaks and control characters.
    name = "".join(c if c.isprintable() else " " for c in f"{project_key} {project_title}")
    name = " ".join(name.split())
    message = EmailMessage()
    message["From"] = settings.sender
    message["To"] = address
    message["Subject"] = f"{note_title(note_field)} — {name[:250]}"
    message["Date"] = formatdate(usegmt=True)
    message["Message-ID"] = make_msgid(domain=settings.sender.rsplit("@", 1)[1])
    description = "list of pending tasks" if note_field == "pendingTasks" else "progress report"
    message.set_content(f"Attached is the {description} for {name}.", cte="quoted-printable")
    message.add_attachment(pdf, maintype="application", subtype="pdf", filename=report_filename(project_key, note_field))
    try:
        send_message(settings, message, password=password)
    except smtplib.SMTPAuthenticationError:
        raise ProgressMailError("Sign-in failed. Check the SMTP login in Email & notifications.") from None
    except smtplib.SMTPRecipientsRefused:
        raise ProgressMailError("The mail server rejected the selected address. Check the mailing list.") from None
    except smtplib.SMTPDataError:
        raise ProgressMailError("The mail server rejected the report. Check its attachment size limit.") from None
    except (OSError, ValueError):
        # SMTPException also derives from OSError. A dropped connection can leave acceptance unclear.
        raise ProgressMailError("Delivery unconfirmed. Check the connection and mail server before retrying.") from None
