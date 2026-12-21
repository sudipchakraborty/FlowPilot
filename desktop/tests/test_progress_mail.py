"""! Check single-recipient PDF delivery with a disposable workspace and no network."""

import smtplib
import sqlite3
import unittest
from dataclasses import replace
from email import policy
from email.parser import BytesParser
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from flowpilot_desktop.notifications import NotificationService, SmtpSettings
from flowpilot_desktop.progress_mail import ProgressMailError, report_filename, send_progress_pdf


class ProgressMailTests(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "workspace.json"
        self.service = NotificationService(path, lambda: self.fail("No workspace data is needed."),
                                           vault=SimpleNamespace(available=False))
        self.settings = SmtpSettings(host="relay.example.test", sender="reports@example.test", username="reports")
        self.service.save_settings(self.settings)
        self.password = self.enterContext(
            patch.object(self.service.credentials, "password", return_value="test-secret")
        )
        self.smtp = self.enterContext(patch("smtplib.SMTP"))
        self.ssl = self.enterContext(patch("smtplib.SMTP_SSL"))
        self.pdf = b"%PDF-1.7\n\x00\xfe\x01\n%%EOF"

    def send(self, recipient="manager@example.test", title="Bridge design"):
        send_progress_pdf(self.service, recipient, "FP-12", title, self.pdf)

    def test_sends_one_pdf_to_only_the_selected_address_using_workspace_smtp(self):
        self.send("  manager@exämple.test  ", "Café renewal")
        self.password.assert_called_once_with(self.settings)
        self.ssl.assert_not_called()
        self.assertEqual(self.smtp.call_args.args, ("relay.example.test", 587))
        client = self.smtp.return_value
        self.assertEqual([call[0] for call in client.method_calls], ["starttls", "login", "send_message", "quit"])
        client.login.assert_called_once_with("reports", "test-secret")
        data = client.send_message.call_args.args[0].as_bytes(policy=policy.SMTP)
        self.assertNotIn(b"test-secret", data)
        message = BytesParser(policy=policy.default).parsebytes(data)
        self.assertEqual(message["To"], "manager@xn--exmple-cua.test")
        self.assertEqual(message["From"], "reports@example.test")
        self.assertIsNone(message["Cc"])
        self.assertIsNone(message["Bcc"])
        for text in ("Progress Info", "FP-12", "Café renewal"):
            self.assertIn(text, message["Subject"])
        self.assertIn("Café renewal", message.get_body().get_content())
        attachment, = message.iter_attachments()
        self.assertEqual(attachment.get_filename(), "FP-12-Progress-Info.pdf")
        self.assertEqual(attachment.get_content_type(), "application/pdf")
        self.assertEqual(attachment.get_content(), self.pdf)
        self.assertEqual(self.service.status().pending, 0)

    def test_imported_project_strings_cannot_supply_headers_or_paths(self):
        key = "../../private\\plans\r\nCc: second@example.test"
        send_progress_pdf(self.service, "manager@example.test", key, "Title\x00\r\nBcc: third@example.test", self.pdf)
        message = self.smtp.return_value.send_message.call_args.args[0]
        self.assertIsNone(message["Bcc"])
        self.assertIsNone(message["Cc"])
        self.assertNotRegex(message["Subject"], r"[\x00-\x1f]")
        attachment, = message.iter_attachments()
        self.assertEqual(attachment.get_filename(), report_filename(key))
        for value in (key, ":", "X" * 1000, "Πρόοδος"):
            self.assertRegex(report_filename(value), r"^[A-Za-z0-9_-]{1,100}-Progress-Info\.pdf$")

    def test_invalid_address_or_attachment_fails_before_connection(self):
        for address in ("", "missing@", "nobody", "a@test,b@test", "a@test\nBcc: b@test", "a" * 250 + "@example.test"):
            with self.subTest(address=address), self.assertRaises(ProgressMailError):
                self.send(address)
        with self.assertRaises(ProgressMailError):
            send_progress_pdf(self.service, "manager@example.test", "FP-1", "Bridge", b"not a PDF")
        self.password.assert_not_called()
        self.smtp.assert_not_called()
        self.ssl.assert_not_called()

    def test_missing_or_unreadable_workspace_setup_does_not_connect(self):
        with self.assertRaises(ProgressMailError):
            send_progress_pdf(None, "manager@example.test", "FP-1", "Bridge", self.pdf)
        with patch.object(self.service, "settings", side_effect=sqlite3.Error("private path")):
            with self.assertRaises(ProgressMailError) as failure:
                self.send()
            self.assertNotIn("private path", str(failure.exception))
        self.password.return_value = None
        with self.assertRaisesRegex(ProgressMailError, "password"):
            self.send()
        self.service.save_settings(SmtpSettings())
        with self.assertRaisesRegex(ProgressMailError, "Email & notifications"):
            self.send()
        self.smtp.assert_not_called()
        self.ssl.assert_not_called()

    def test_trusted_relay_can_deliver_without_a_login(self):
        self.service.save_settings(replace(self.settings, username="", security="plain"))
        self.send()
        self.password.assert_not_called()
        self.smtp.return_value.login.assert_not_called()
        self.smtp.return_value.send_message.assert_called_once()

    def test_failed_login_never_submits_an_envelope_or_report(self):
        client = self.smtp.return_value
        client.login.side_effect = smtplib.SMTPAuthenticationError(535, b"private")
        with self.assertRaisesRegex(ProgressMailError, "SMTP login") as failure:
            self.send()
        self.assertNotIn("private", str(failure.exception))
        client.send_message.assert_not_called()
        client.quit.assert_called_once()

    def test_delivery_failures_hide_details_and_do_not_retry(self):
        client = self.smtp.return_value
        for error in (smtplib.SMTPRecipientsRefused({"private": (550, b"private")}),
                      smtplib.SMTPDataError(550, b"private"), OSError("private")):
            with self.subTest(error=type(error).__name__):
                client.send_message.side_effect = error
                with self.assertRaises(ProgressMailError) as failure:
                    self.send()
                self.assertNotIn("private", str(failure.exception))
                client.send_message.assert_called_once()
                client.quit.assert_called_once()
                self.assertEqual(self.service.status().pending, 0)
                client.reset_mock()
