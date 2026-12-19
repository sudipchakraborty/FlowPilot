"""! Verify support delivery at the SMTP boundary with disposable in-memory credentials."""

import os
import smtplib
import ssl
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flowpilot_desktop.support_mail import (
    MAX_IMAGE_BYTES, SupportImage, SupportMail, SupportMailError, SupportRequest,
)


class MemoryVault:
    available = True

    def __init__(self):
        self.entries = {}

    def load(self, scope):
        return self.entries.get(scope)

    def save(self, scope, user, password):
        self.entries[scope] = (user, password)

    def forget(self, scope):
        self.entries.pop(scope, None)


class SupportMailTests(unittest.TestCase):
    def setUp(self):
        self.vault = MemoryVault()
        self.env = {"SMTP_USER": "sender@example.test", "SMTP_PASSWORD": "demo test mail code"}
        self.ssl = self.enterContext(patch("smtplib.SMTP_SSL"))
        self.smtp = self.enterContext(patch("smtplib.SMTP"))
        self.request = SupportRequest("  Sync problem  ", "First line\nSecond line")

    def relay(self, **changes):
        return SupportMail(environ={**self.env, **changes}, vault=self.vault)

    def test_project_file_controls_delivery_without_exporting_settings_or_mixing_credentials(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        path = root / ".env"
        path.write_text(
            "# Local delivery\nSMTP_HOST=smtp.gmail.com\nSMTP_PORT=465\nSMTP_SECURE=true\n"
            "SMTP_USER=sender@example.test\nSMTP_PASSWORD='local test code'\n"
            "SUPPORT_RECEIVER=help@example.test\nOTHER_SETTING=unrelated\n", encoding="utf-8-sig")
        self.relay().save_password("old")
        with patch("flowpilot_desktop.support_mail.resource_root", return_value=root), \
                patch.dict(os.environ, {"SMTP_HOST": "unexpected.example.test", "SMTP_PASSWORD": "other"}, clear=True):
            mail = SupportMail(vault=self.vault)
            self.assertTrue(mail.uses_env_file)
            self.assertFalse(mail.can_save_password)
            self.assertEqual(mail.receiver, "help@example.test")
            self.assertNotIn("OTHER_SETTING", os.environ)
            self.assertNotIn("SMTP_USER", os.environ)
            self.assertEqual(os.environ["SMTP_PASSWORD"], "other")
            mail.send(self.request)
            self.assertEqual(self.ssl.call_args.args, ("smtp.gmail.com", 465))
            client = self.ssl.return_value
            client.login.assert_called_once_with("sender@example.test", "localtestcode")
            message = client.send_message.call_args.args[0]
            self.assertEqual(message["To"], "help@example.test")
            self.assertNotIn("localtestcode", str(message))
            with self.assertRaises(SupportMailError):
                mail.save_password("different")
            with self.assertRaises(SupportMailError):
                mail.forget_password()
            path.write_text("SMTP_USER=sender@example.test\n", encoding="utf-8")
            with self.assertRaises(SupportMailError):
                SupportMail(vault=self.vault).send(self.request)
            self.ssl.assert_called_once()
            self.assertTrue(self.relay().password_saved)

    def test_missing_file_falls_back_and_bad_file_reports_no_secrets(self):
        path = Path(self.enterContext(TemporaryDirectory())) / ".env"
        with patch.dict(os.environ, self.env, clear=True):
            service = SupportMail(env_path=path, vault=self.vault)
            self.assertFalse(service.uses_env_file)
            self.assertEqual(service.settings.sender, "sender@example.test")
        for line in ("SMTP_PASSWORD='private", "SMTP_PASSWORD=private\nSMTP_PASSWORD=duplicate", "SMTP_PORT=private"):
            path.write_text(f"SMTP_USER=sender@example.test\n{line}\n", encoding="utf-8")
            with self.assertRaises(ValueError) as invalid:
                SupportMail(env_path=path, vault=self.vault)
            self.assertNotIn("private", str(invalid.exception))
        self.ssl.assert_not_called()

    def test_gmail_defaults_fixed_sender_recipient_and_reply_to_with_image(self):
        mail = self.relay()
        content = b"\x89PNG\r\n\x1a\n" + b"test-pixels"
        request = replace(self.request, name="  Anna  ", reply_to="  user@example.test  ",
                          image=SupportImage(r"C:\private\screen.png", content, "png"))
        mail.send(request)
        self.smtp.assert_not_called()
        self.assertEqual(self.ssl.call_args.args, ("smtp.gmail.com", 465))
        self.assertEqual(self.ssl.call_args.kwargs["context"].verify_mode, ssl.CERT_REQUIRED)
        client = self.ssl.return_value
        client.login.assert_called_once_with("sender@example.test", "demotestmailcode")
        client.send_message.assert_called_once()
        message = client.send_message.call_args.args[0]
        self.assertEqual(message["From"], "sender@example.test")
        self.assertEqual(message["To"], "info@sukalyanai.com")
        self.assertEqual(message["Reply-To"], "user@example.test")
        self.assertIn("Sync problem", message["Subject"])
        self.assertIsNone(message["Cc"])
        self.assertIsNone(message["Bcc"])
        self.assertIn("Anna", message.get_body().get_content())
        self.assertIn("First line\nSecond line", message.get_body().get_content())
        image, = message.iter_attachments()
        self.assertEqual((image.get_content_type(), image.get_filename()), ("image/png", "screen.png"))
        self.assertEqual(image.get_payload(decode=True), content)
        self.assertNotIn("demotestmailcode", str(message))
        self.assertNotIn("private", str(message))
        client.quit.assert_called_once()

    def test_starttls_before_login_preserves_custom_password_and_optional_fields(self):
        mail = self.relay(SMTP_USER="sender@example.test", SMTP_HOST="mail.example.test",
                          SMTP_SECURE="false", SMTP_PORT="587", SUPPORT_RECEIVER="help@example.test",
                          SMTP_PASSWORD=" pass with spaces ")
        mail.send(self.request)
        self.ssl.assert_not_called()
        self.assertEqual(self.smtp.call_args.args, ("mail.example.test", 587))
        client = self.smtp.return_value
        self.assertEqual([call[0] for call in client.method_calls], ["starttls", "login", "send_message", "quit"])
        client.login.assert_called_once_with("sender@example.test", " pass with spaces ")
        message = client.send_message.call_args.args[0]
        self.assertEqual(message["From"], "sender@example.test")
        self.assertEqual(message["To"], "help@example.test")
        self.assertIsNone(message["Reply-To"])
        self.assertFalse(message.is_multipart())
        self.assertIn("First line\nSecond line", message.get_content())

    def test_bad_configuration_is_rejected_before_connecting(self):
        for setting in ({"SMTP_HOST": ""}, {"SMTP_HOST": "server/path"}, {"SMTP_PORT": "abc"},
                        {"SMTP_PORT": "65536"}, {"SMTP_SECURE": "plain"}, {"SMTP_USER": ""},
                        {"SMTP_USER": "malformed@"}, {"SUPPORT_RECEIVER": "a@x.test,b@y.test"}):
            with self.subTest(setting=setting), self.assertRaises(ValueError):
                self.relay(**setting)

    def test_relay_and_recipient_remain_fixed_during_submission(self):
        mail = self.relay()
        with self.assertRaises(AttributeError):
            mail.receiver = "other@example.test"
        with self.assertRaises(AttributeError):
            mail.settings = replace(mail.settings, host="other.test")

    def test_request_limits_and_no_injected_headers(self):
        self.assertEqual(self.request.validated().subject, "Sync problem")
        valid = SupportRequest("s" * 160, "d" * 12000, name="n" * 100)
        self.assertEqual(valid.validated(), valid)
        for change in ({"subject": " "}, {"subject": "x" * 161}, {"description": " "},
                       {"description": "x" * 12001}, {"name": "x" * 101}, {"name": "Joe\nBen"},
                       {"reply_to": "x" * 249 + "@a.test"}, {"reply_to": "wrong"},
                       {"reply_to": "e@x.test\r\nBcc: b@x.test"}, {"subject": "x\nTo: b@x.test"}):
            with self.subTest(fields=change.keys()), self.assertRaises(ValueError):
                replace(self.request, **change).validated()

    def test_invalid_submission_reports_safe_errors_before_connecting(self):
        mail = self.relay()
        for change in ({"subject": ""}, {"description": None}, {"reply_to": None}, {"image": "file.png"}):
            with self.subTest(fields=change.keys()), self.assertRaises(SupportMailError):
                mail.send(replace(self.request, **change))
        self.ssl.assert_not_called()
        self.smtp.assert_not_called()

    def test_rejects_oversize_mismatched_and_invalid_attachments(self):
        jpeg = SupportImage("capture.jpg", b"\xff\xd8\xfftest", "jpeg")
        self.relay().send(replace(self.request, image=jpeg))
        message = self.ssl.return_value.send_message.call_args.args[0]
        self.assertEqual(next(message.iter_attachments()).get_content_type(), "image/jpeg")
        self.assertEqual(MAX_IMAGE_BYTES, 5 * 1024 * 1024)
        for change in ({"content": b""}, {"content": jpeg.content + bytes(MAX_IMAGE_BYTES)},
                       {"filename": "pic.jpg\nCc: other"}, {"subtype": "png"}, {"subtype": "gif"}):
            with self.subTest(fields=change.keys()), self.assertRaises(ValueError):
                replace(self.request, image=replace(jpeg, **change)).validated()

    def test_missing_password_and_placeholder_never_use_notification_credentials(self):
        for value in ("", " ", "YOUR_GOOGLE_APP_PASSWORD", "copied\nnewline", "embedded\x00null"):
            mail = self.relay(SMTP_PASSWORD=value, FLOWPILOT_SMTP_PASSWORD="different")
            self.assertFalse(mail.password_from_environment)
            with self.assertRaises(SupportMailError):
                mail.save_password(value)
            with self.assertRaises(SupportMailError):
                mail.send(self.request)
        self.assertFalse(self.vault.entries)
        self.ssl.assert_not_called()
        self.smtp.assert_not_called()

    def test_saved_password_is_specific_to_the_relay_and_login_with_environment_fallback(self):
        mail = self.relay()
        self.assertTrue(mail.can_save_password)
        mail.save_password("local test")
        self.assertTrue(self.relay().password_saved)
        self.relay().send(self.request)
        self.ssl.return_value.login.assert_called_once_with("sender@example.test", "localtest")
        for changes in ({"SMTP_PORT": "466"}, {"SMTP_SECURE": "false"}, {"SMTP_HOST": "other.test"},
                        {"SMTP_USER": "other@example.test"}):
            with self.subTest(changes=changes):
                self.assertFalse(self.relay(**changes).password_saved)
        mail.forget_password()
        self.assertFalse(mail.password_saved)
        self.assertTrue(mail.password_from_environment)
        mail.send(self.request)
        self.ssl.return_value.login.assert_called_with("sender@example.test", "demotestmailcode")

    def test_missing_and_failing_vault_never_discloses_password(self):
        mail = self.relay()
        self.vault.available = False
        self.assertFalse(mail.can_save_password)
        with self.assertRaises(SupportMailError):
            mail.save_password("demo")
        mail.send(self.request)
        self.vault.available = True
        with patch.object(self.vault, "save", side_effect=OSError("private detail")):
            with self.assertRaises(SupportMailError) as raised:
                mail.save_password("demo")
            self.assertNotIn("private detail", str(raised.exception))
        with patch.object(self.vault, "forget", side_effect=OSError("private detail")):
            with self.assertRaises(SupportMailError) as raised:
                mail.forget_password()
            self.assertNotIn("private detail", str(raised.exception))

    def test_smtp_failures_are_safe_and_connections_are_closed(self):
        client = self.ssl.return_value
        for failure in (smtplib.SMTPAuthenticationError(535, b"private detail"),
                        smtplib.SMTPDataError(550, b"private detail"), OSError("private detail")):
            with self.subTest(error=type(failure).__name__):
                client.login.side_effect = failure
                with self.assertRaises(SupportMailError) as raised:
                    self.relay().send(self.request)
                self.assertNotIn("private detail", str(raised.exception))
                client.send_message.assert_not_called()
                client.quit.assert_called_once()
                client.reset_mock()
