"""! Exercise named local password resets in temporary desktop libraries."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QComboBox, QDialog

from flowpilot_desktop.core import WorkspaceError
from flowpilot_desktop.desktop_workspaces import LocalServices
from flowpilot_desktop.library_recovery import LibraryRecovery
from flowpilot_desktop.notifications.recovery import RecoveryEmail
from flowpilot_desktop.password_recovery_dialog import PasswordRecoveryDialog
from flowpilot_desktop.workspace_library import WorkspaceLibrary, account_file
from tests.test_core import seed_data


_EMAIL = "owner@example.test"
_NEW = "replacement password"


class LibraryRecoveryTest(unittest.TestCase):
    """! Use real account stores and capture reset codes before any network delivery."""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve() / "home.json"
        self.home.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.library = WorkspaceLibrary(self.home, self.home)
        self.original = self.library.accounts(self.home)
        self.owner = self.original.bootstrap("owner", "original password", _EMAIL)
        self.other, _ = self.library.create("Studio", "owner", "studio password", _EMAIL)
        self.deliveries = []
        self.enterContext(patch.object(RecoveryEmail, "require_available", lambda relay: None))
        self.enterContext(patch.object(RecoveryEmail, "send_code",
                                       lambda relay, email, code: self.deliveries.append((email, code))))

    def services(self, path):
        return LocalServices(path, library=self.library)

    def recovery(self):
        return LibraryRecovery(self.library, self.services)

    def wait_for(self, predicate):
        """! Wait for the dialog's own completion slot, which follows the worker's status update."""
        deadline = monotonic() + 5
        while not predicate() and monotonic() < deadline:
            sleep(0.01)
            self.app.processEvents()
        self.assertTrue(predicate())

    def test_direct_dialog_has_no_workspace_field(self):
        direct = self.services(self.home).recovery
        dialog = PasswordRecoveryDialog(direct.request, direct.reset)
        self.addCleanup(dialog.close)
        self.assertIsNone(dialog.workspace_name)

    def test_blank_typed_name_required_before_request_and_only_that_account_changes(self):
        recovery = self.recovery()
        dialog = PasswordRecoveryDialog(recovery.request, recovery.reset, username="owner",
                                        workspace_required=recovery.workspace_required)
        self.addCleanup(dialog.close)
        dialog.show()
        self.assertFalse(dialog.findChildren(QComboBox))
        self.assertEqual(dialog.workspace_name.text(), "")
        self.assertIsNone(dialog.workspace_name.completer())
        dialog.email.setText(_EMAIL)
        dialog.send.click()
        self.assertTrue(dialog.send.isEnabled())
        self.assertTrue(dialog.code.isHidden())
        self.assertFalse(self.deliveries)
        dialog.workspace_name.setText(" studio ")
        dialog.send.click()
        self.wait_for(dialog.code.isVisible)
        self.assertTrue(dialog.workspace_name.isReadOnly())
        self.assertEqual([address for address, _ in self.deliveries], [_EMAIL])
        dialog.code.setText(self.deliveries[0][1])
        dialog.password.setText(_NEW)
        dialog.confirm.setText(_NEW)
        dialog.save.click()
        self.wait_for(lambda: dialog.result() == QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.workspace_name.text(), "")
        self.assertEqual(recovery.reset_scope, self.services(self.other).scope)
        self.library.accounts(self.other).authenticate("owner", _NEW)
        self.original.authenticate("owner", "original password")

    def test_existing_code_requires_a_name_and_keeps_it_fixed_across_retries(self):
        self.services(self.other).recovery.request("owner", _EMAIL)
        recovery = self.recovery()
        dialog = PasswordRecoveryDialog(recovery.request, recovery.reset, username="owner",
                                        workspace_required=True)
        self.addCleanup(dialog.close)
        dialog.show()
        dialog.have_code.click()
        dialog.email.setText(_EMAIL)
        dialog.code.setText("wrong")
        dialog.password.setText(_NEW)
        dialog.confirm.setText(_NEW)
        dialog.save.click()
        self.assertTrue(dialog.save.isEnabled())
        self.assertFalse(dialog.workspace_name.isReadOnly())
        dialog.workspace_name.setText("Studio")
        dialog.save.click()
        self.wait_for(dialog.save.isEnabled)
        self.assertTrue(dialog.workspace_name.isReadOnly())
        self.assertIsNone(recovery.reset_scope)
        dialog.code.setText(self.deliveries[0][1])
        dialog.save.click()
        self.wait_for(lambda: dialog.result() == QDialog.DialogCode.Accepted)
        self.assertEqual(len(self.deliveries), 1)
        self.assertEqual(recovery.reset_scope, self.services(self.other).scope)

    def test_unknown_workspace_and_unavailable_mail_have_generic_results(self):
        recovery = self.recovery()
        with patch.object(RecoveryEmail, "require_available", side_effect=WorkspaceError("Private mail setup")):
            for name in ("Missing", "Studio"):
                self.assertIsNone(recovery.request("owner", _EMAIL, name))
                with self.assertRaises(WorkspaceError) as error:
                    recovery.reset("owner", _EMAIL, "bad", _NEW, name)
                self.assertEqual(error.exception.code, "invalid_reset_code")
                self.assertIsNone(recovery.reset_scope)
        self.assertFalse(self.deliveries)

    def test_replacing_name_mid_request_never_tries_the_replacement_store(self):
        recovery = self.recovery()
        recovery.request("owner", _EMAIL, "Studio")
        code = self.deliveries[0][1]
        snapshot = json.loads(self.other.read_text(encoding="utf-8"))
        snapshot["workspace"]["name"] = "Renamed"
        self.other.write_text(json.dumps(snapshot), encoding="utf-8")
        replacement, _ = self.library.create("Studio", "owner", "new studio password", _EMAIL)
        self.services(replacement).recovery.request("owner", _EMAIL)
        before = account_file(replacement).read_bytes()
        with self.assertRaises(WorkspaceError) as error:
            recovery.reset("owner", _EMAIL, code, _NEW, "Studio")
        self.assertEqual(error.exception.code, "invalid_reset_code")
        self.assertEqual(account_file(replacement).read_bytes(), before)
        self.assertIsNone(recovery.reset_scope)
        recovery.for_dialog().reset("owner", _EMAIL, code, _NEW, "Renamed")
        self.library.accounts(self.other).authenticate("owner", _NEW)

    def test_wrong_code_consumes_one_attempt_only_in_the_requested_workspace(self):
        recovery = self.recovery()
        self.services(self.home).recovery.request("owner", _EMAIL)
        recovery.request("owner", _EMAIL, "Studio")
        before = account_file(self.home).read_bytes()
        with self.assertRaises(WorkspaceError):
            recovery.reset("owner", _EMAIL, self.deliveries[0][1], _NEW, "Studio")
        self.assertIsNone(recovery.reset_scope)
        self.assertEqual(account_file(self.home).read_bytes(), before)
        records = json.loads(account_file(self.other).read_text(encoding="utf-8"))
        self.assertEqual(records["accounts"]["owner"]["recovery"]["attempts"], 1)

    def test_linked_owner_keeps_the_original_password_in_the_original_workspace(self):
        child, _ = self.library.create_for("Child", self.home, self.owner)
        recovery = self.recovery()
        recovery.request("owner", _EMAIL, "Child")
        recovery.reset("owner", _EMAIL, self.deliveries[0][1], _NEW, "Child")
        self.assertEqual(recovery.reset_scope, self.services(child).scope)
        self.library.accounts(child).authenticate("owner", _NEW)
        self.original.authenticate("owner", "original password")
        self.library.accounts(self.other).authenticate("owner", "studio password")
