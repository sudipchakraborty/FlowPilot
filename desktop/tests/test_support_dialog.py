"""Exercise the desktop support window without real accounts or external messages."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from unittest.mock import patch

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QLineEdit, QMenu

from flowpilot_desktop.app import WorkspaceWindow
from flowpilot_desktop.collaboration.accounts import Account
from flowpilot_desktop.core import JsonWorkspaceRepository, WorkspaceError
from flowpilot_desktop.support_dialog import SupportDialog, SupportEmailSetup
from flowpilot_desktop.support_mail import SupportMail
from tests.test_core import seed_data
from tests.test_support_mail import MemoryVault


class SupportDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.mail = SupportMail(environ={"SMTP_USER": "sender@example.test"}, vault=MemoryVault())

    def test_one_click_opens_support_and_help_retains_workspace_information(self):
        seed = self.root / "seed.json"
        seed.write_text(json.dumps(seed_data()), encoding="utf-8")
        window = WorkspaceWindow(JsonWorkspaceRepository(self.root / "local.json", seed))
        self.addCleanup(window.close)
        window.show()
        self.app.processEvents()
        bar = window.menuBar()
        action, = [a for a in bar.actions() if a.text().replace("&", "") == "Support"]
        dialogs = []

        def inspect():
            active = self.app.activeModalWidget() or self.app.activePopupWidget()
            if isinstance(active, QDialog):
                dialogs.append(active.windowTitle())
                active.reject()
            elif isinstance(active, QMenu):
                active.close()

        timer = QTimer(window)
        timer.setSingleShot(True)
        timer.timeout.connect(inspect)
        timer.start(0)
        with patch("flowpilot_desktop.support_mail.SupportMail", return_value=self.mail):
            QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.actionGeometry(action).center())
        self.app.processEvents()
        timer.stop()
        self.assertEqual(dialogs, ["Contact support"])
        self.assertIn("Workspace information", [a.text() for a in bar.help_menu.actions()])
        self.assertEqual(window.repository.read()["revision"], 0)

    def test_viewer_and_remote_admin_can_contact_support_without_account_email_or_setup(self):
        seed = self.root / "seed.json"
        seed.write_text(json.dumps(seed_data()), encoding="utf-8")
        for role, remote in (("viewer", False), ("admin", True)):
            with self.subTest(role=role):
                repository = JsonWorkspaceRepository(self.root / "local.json", seed)
                repository.account = Account("taylor", role, email="private@example.test", display_name="Taylor")
                repository.is_remote = remote
                window = WorkspaceWindow(repository)
                self.addCleanup(window.close)
                forms = []

                def inspect(dialog):
                    forms.append((dialog.name.text(), dialog.reply_to.text(), dialog.setup.isHidden()))
                    return QDialog.DialogCode.Rejected

                with patch("flowpilot_desktop.support_mail.SupportMail", return_value=self.mail), \
                        patch.object(SupportDialog, "exec", new=inspect):
                    window._open_support()
                    window._accept_sync(None, WorkspaceError("Signed out", status=401))
                    window._open_support()
                self.assertEqual(forms, [("Taylor", "", True)])

    def form(self, *, admin=False):
        dialog = SupportDialog(self.mail, name="Taylor", authorize_setup=(lambda: None) if admin else None)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.app.processEvents()
        return dialog

    def wait_for(self, condition):
        deadline = monotonic() + 4
        while not condition() and monotonic() < deadline:
            QTest.qWait(10)
        self.assertTrue(condition())

    def test_invalid_form_keeps_fields_and_never_submits(self):
        dialog = self.form()
        self.assertFalse(dialog.setup.isVisible())
        with patch.object(self.mail, "send") as send:
            dialog.submit.click()
            self.assertTrue(dialog.feedback.isVisible())
            dialog.subject.setText("Can I export a project?")
            dialog.submit.click()
            self.assertTrue(dialog.feedback.isVisible())
            dialog.description.setPlainText("Please help.")
            dialog.reply_to.setText("bad-address")
            dialog.submit.click()
            self.assertTrue(dialog.feedback.isVisible())
            self.assertEqual(dialog.description.toPlainText(), "Please help.")
            send.assert_not_called()

    def test_choose_replace_remove_and_submit_only_the_selected_image(self):
        dialog = self.form()
        image = QImage(64, 32, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.green)
        selected = self.root / "sample.png"
        self.assertTrue(image.save(str(selected)))
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(selected), "")):
            dialog.browse.click()
            self.assertTrue(dialog.remove.isVisible())
            self.assertFalse(dialog.preview.pixmap().isNull())
            dialog.remove.click()
            self.assertFalse(dialog.remove.isVisible())
            dialog.browse.click()
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.root / "missing.jpg"), "")):
            dialog.browse.click()
        self.assertTrue(dialog.feedback.isVisible())
        self.assertTrue(dialog.remove.isVisible())
        selected.unlink()
        dialog.subject.setText("Attachment question")
        dialog.description.setPlainText("See screenshot")
        dialog.reply_to.setText("Taylor@example.test")
        sent = []
        with patch.object(self.mail, "send", side_effect=sent.append):
            dialog.submit.click()
            self.wait_for(lambda: not dialog.isVisible())
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        request, = sent
        self.assertEqual((request.name, request.reply_to), ("Taylor", "Taylor@example.test"))
        self.assertEqual(request.subject, "Attachment question")
        self.assertEqual(request.description, "See screenshot")
        self.assertEqual(QImage.fromData(request.image.content).size(), image.size())

    def test_failure_retains_draft_and_sending_prevents_duplicate_or_premature_close(self):
        dialog = self.form()
        dialog.subject.setText("A question")
        dialog.description.setPlainText("Details")
        started, resume = Event(), Event()
        self.addCleanup(resume.set)
        requests = []

        def failing_send(request):
            requests.append(request)
            started.set()
            resume.wait(3)
            raise RuntimeError("private relay diagnostic")

        with patch.object(self.mail, "send", side_effect=failing_send):
            dialog.submit.click()
            self.wait_for(started.is_set)
            self.assertFalse(dialog.submit.isEnabled())
            dialog.submit.click()
            dialog.reject()
            self.assertTrue(dialog.isVisible())
            resume.set()
            self.wait_for(dialog.submit.isEnabled)
        self.assertEqual(len(requests), 1)
        self.assertTrue(dialog.feedback.isVisible())
        self.assertNotIn("private", dialog.feedback.text())
        self.assertEqual(dialog.description.toPlainText(), "Details")
        self.assertIsNone(requests[0].image)
        with patch.object(self.mail, "send", side_effect=requests.append):
            dialog.submit.click()
            self.wait_for(lambda: not dialog.isVisible())
        self.assertEqual(requests, [requests[0], requests[0]])

    def test_local_admin_can_save_and_remove_a_masked_credential_without_prefilling_it(self):
        dialog = self.form(admin=True)
        self.assertTrue(dialog.setup.isVisible())
        setup = SupportEmailSetup(self.mail, lambda: None)
        self.addCleanup(setup.deleteLater)
        setup.show()
        self.assertEqual(setup.password.echoMode(), QLineEdit.EchoMode.Password)
        setup.password.setText("example-code")
        setup.save.click()
        self.assertTrue(self.mail.password_saved)
        self.assertEqual(setup.password.text(), "")
        remove = SupportEmailSetup(self.mail, lambda: None)
        self.addCleanup(remove.deleteLater)
        remove.show()
        self.assertEqual(remove.password.text(), "")
        remove.forget.setChecked(True)
        remove.save.click()
        self.assertFalse(self.mail.password_saved)

    def test_missing_credential_points_admin_to_setup_before_retrying_same_draft(self):
        dialog = self.form(admin=True)
        dialog.subject.setText("Issue with a project")
        dialog.description.setPlainText("Steps to reproduce")

        def configure():
            setup = self.app.activeModalWidget()
            if isinstance(setup, SupportEmailSetup):
                setup.password.setText("demo-code")
                setup.save.click()
                if setup.isVisible():
                    setup.reject()

        with patch("smtplib.SMTP_SSL") as relay:
            dialog.submit.click()
            self.wait_for(dialog.feedback.isVisible)
            relay.assert_not_called()
            self.assertIn("Email setup", dialog.feedback.text())
            QTimer.singleShot(0, configure)
            dialog.setup.click()
            self.assertTrue(self.mail.password_saved)
            self.assertFalse(dialog.feedback.isVisible())
            self.assertEqual(dialog.description.toPlainText(), "Steps to reproduce")
            dialog.submit.click()
            self.wait_for(lambda: not dialog.isVisible())
            relay.return_value.send_message.assert_called_once()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_setup_rechecks_permission_before_writing(self):
        self.form(admin=True)

        def denied():
            raise WorkspaceError("Sign in again.")

        setup = SupportEmailSetup(self.mail, denied)
        self.addCleanup(setup.deleteLater)
        setup.show()
        setup.password.setText("example-code")
        setup.save.click()
        self.assertFalse(self.mail.password_saved)
        self.assertTrue(setup.feedback.isVisible())
        self.assertEqual(setup.feedback.text(), "Sign in again.")

    def test_file_managed_email_hides_credential_controls_and_directs_admin_to_file(self):
        path = self.root / ".env"
        path.write_text("SMTP_USER=test@example.test\nSMTP_PASSWORD=\n", encoding="utf-8")
        self.mail = SupportMail(env_path=path, vault=MemoryVault())
        dialog = self.form(admin=True)
        self.assertFalse(dialog.setup.isVisible())
        dialog.subject.setText("Question")
        dialog.description.setPlainText("Details")
        with patch("smtplib.SMTP_SSL") as relay:
            dialog.submit.click()
            self.wait_for(dialog.feedback.isVisible)
            relay.assert_not_called()
        self.assertIn(".env", dialog.feedback.text())
        self.assertNotIn("Email setup", dialog.feedback.text())
