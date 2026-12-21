"""Check local recipient storage and native list editing using disposable settings."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from flowpilot_desktop.mailing_list import MailingList, MailingListDialog


class MailingListTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "preferences.ini"

    def settings(self, workspace="one"):
        settings = QSettings(str(self.path), QSettings.Format.IniFormat)
        settings.beginGroup("workspaces/" + workspace)
        return settings

    def test_saved_addresses_belong_to_one_account_and_workspace(self):
        owner = MailingList(self.settings(), account_id="Taylor")
        self.assertEqual(owner.add("  Taylor+reports@example.test  "), "Taylor+reports@example.test")
        owner.add("manager@bücher.test")
        self.assertEqual(MailingList(self.settings(), account_id="other").addresses(), [])
        self.assertEqual(MailingList(self.settings("two"), account_id="Taylor").addresses(), [])
        self.assertEqual(MailingList(self.settings()).addresses(), [])
        reopened = MailingList(self.settings(), account_id="taylor")
        self.assertEqual(reopened.addresses(), ["Taylor+reports@example.test", "manager@xn--bcher-kva.test"])
        reopened.remove("Taylor+reports@example.test")
        self.assertEqual(owner.addresses(), ["manager@xn--bcher-kva.test"])

    def test_in_memory_list_rejects_duplicates_malformed_and_multiple_mailboxes(self):
        contacts = MailingList(None)
        contacts.add("lead@example.test")
        for value in ("LEAD@EXAMPLE.TEST", "", "lead@", "a@[", "name", "Manager <mgr@example.test>",
                      "a@example.test, b@example.test", "a@example.test\r\nBcc: hidden@example.test",
                      "a" * 245 + "@example.test"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                contacts.add(value)
        contacts.addresses().clear()
        self.assertEqual(contacts.addresses(), ["lead@example.test"])
        self.assertEqual(MailingList(None).addresses(), [])

    def test_invalid_saved_entries_are_not_offered_as_recipients(self):
        settings = self.settings()
        contacts = MailingList(settings)
        contacts.add("old@example.test")
        key, = settings.allKeys()
        for malformed in ("not json", "null", '{"address":"test@example.test"}'):
            settings.setValue(key, malformed)
            self.assertEqual(contacts.addresses(), [])
        settings.setValue(key, json.dumps([None, "bad@", "a@example.test", "A@EXAMPLE.TEST"]))
        self.assertEqual(contacts.addresses(), ["a@example.test"])

    def open_dialog(self, contacts):
        dialog = MailingListDialog(contacts)
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        return dialog

    def test_add_on_enter_then_remove_with_delete_only_in_the_list(self):
        contacts = MailingList(self.settings())
        dialog = self.open_dialog(contacts)
        self.assertFalse(dialog.remove_button.isEnabled())
        dialog.email.setText("manager@example.test")
        QTest.keyClick(dialog.email, Qt.Key.Key_Return)
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.recipients.item(0).text(), "manager@example.test")
        self.assertTrue(dialog.remove_button.isEnabled())
        dialog.email.setText("MANAGER@example.test")
        dialog.add_button.click()
        self.assertIn("already", dialog.feedback.text())
        self.assertEqual(dialog.recipients.count(), 1)
        dialog.email.selectAll()
        QTest.keyClick(dialog.email, Qt.Key.Key_Delete)
        self.assertEqual(dialog.email.text(), "")
        self.assertEqual(contacts.addresses(), ["manager@example.test"])
        dialog.recipients.setFocus()
        QTest.keyClick(dialog.recipients, Qt.Key.Key_Delete)
        self.assertFalse(dialog.remove_button.isEnabled())
        self.assertEqual(MailingList(self.settings()).addresses(), [])

    def test_errors_leave_the_input_and_previous_recipients_available(self):
        settings = self.settings()
        contacts = MailingList(settings)
        contacts.add("one@example.test")
        dialog = self.open_dialog(contacts)
        dialog.email.setText("bad-address")
        dialog.add_button.click()
        self.assertTrue(dialog.feedback.isVisible())
        self.assertEqual(dialog.email.text(), "bad-address")
        dialog.email.setText("two@example.test")
        with patch.object(settings, "status", return_value=QSettings.Status.AccessError):
            dialog.add_button.click()
            self.assertTrue(dialog.feedback.isVisible())
            self.assertEqual(dialog.email.text(), "two@example.test")
            dialog.recipients.setCurrentRow(0)
            dialog.remove_button.click()
            self.assertTrue(dialog.feedback.isVisible())
        self.assertEqual(dialog.recipients.count(), 1)
        self.assertEqual(MailingList(self.settings()).addresses(), ["one@example.test"])
