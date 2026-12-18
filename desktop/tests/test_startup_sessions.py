"""Exercise native startup across launches with temporary data and an in-memory vault."""

import json
import os
import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from flowpilot_desktop.administration.service import SuperuserService
from flowpilot_desktop.connections import SignInDialog
from flowpilot_desktop.desktop_workspaces import DesktopWorkspaces
from flowpilot_desktop.notifications import NotificationService
from flowpilot_desktop.remember_sign_in import RememberedSignIn
from flowpilot_desktop.workspace_library import WorkspaceLibrary
from tests.test_core import seed_data
from tests.test_sign_in_options import _MemoryStore


class StartupSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.home = root / "home.json"
        self.seed = root / "seed.json"
        self.settings = root / "prefs.ini"
        self.seed.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.home.write_bytes(self.seed.read_bytes())
        self.library = WorkspaceLibrary(self.home, self.seed)
        self.accounts = self.library.accounts(self.home)
        self.owner = self.accounts.bootstrap("owner", "original password")
        self.vault = RememberedSignIn("Test", backend=_MemoryStore())
        self.desktop = None
        worker = patch.object(NotificationService, "start")
        worker.start()
        self.addCleanup(worker.stop)
        self.addCleanup(self.close_window)

    @staticmethod
    def scope(path):
        return "local:" + os.path.normcase(str(path))

    def close_window(self):
        if self.desktop is not None:
            if self.desktop.window is not None:
                self.desktop.window.close()
            self.desktop._resources.close()
            self.desktop = None
            self.app.processEvents()

    def new_launch(self):
        self.close_window()
        self.desktop = DesktopWorkspaces(
            WorkspaceLibrary(self.home, self.seed), self.seed, remember=self.vault,
            settings_factory=lambda: QSettings(str(self.settings), QSettings.Format.IniFormat),
        )
        return self.desktop

    def opens_directly(self, path, username="owner"):
        desktop = self.new_launch()
        # Check construction to catch a flashing login window even when exec() is skipped.
        with patch("flowpilot_desktop.desktop_workspaces.SignInDialog") as dialog:
            dialog.side_effect = AssertionError("Unexpected sign-in window")
            self.assertTrue(desktop.startup())
            dialog.assert_not_called()
        self.assertTrue(desktop.window.isVisible())
        self.assertEqual(desktop.window.workspace_path, path)
        self.assertEqual(desktop.window.repository.account.username, username)

    @contextmanager
    def cancel_sign_in(self, *, signed_out=False):
        prompts = []

        def cancel(dialog):
            prompts.append(dialog)
            if signed_out:
                self.assertFalse(dialog.local_password.text())
            return QDialog.DialogCode.Rejected

        with patch.object(SignInDialog, "exec", cancel):
            yield
        self.assertEqual(len(prompts), 1)

    def expect_prompt(self, *, signed_out=False):
        desktop = self.new_launch()
        with self.cancel_sign_in(signed_out=signed_out):
            self.assertFalse(desktop.startup())
        self.assertIsNone(desktop.window)

    def test_existing_saved_login_skips_dialog_on_upgrade_and_normal_close(self):
        self.vault.save(self.scope(self.home), "owner", "original password")
        self.opens_directly(self.home)
        self.opens_directly(self.home)
        self.assertNotIn(b"original password", self.settings.read_bytes())

    def test_cancel_after_sign_out_stays_signed_out_until_remembered_login(self):
        self.vault.save(self.scope(self.home), "owner", "original password")
        self.opens_directly(self.home)
        self.desktop._sign_out()
        self.expect_prompt(signed_out=True)
        self.expect_prompt(signed_out=True)

        def submit(dialog):
            dialog.local_user.setText("owner")
            dialog.local_password.setText("original password")
            dialog.local_memory.choice.setChecked(True)
            dialog.local_open.click()
            return dialog.result()

        with patch.object(SignInDialog, "exec", submit):
            self.assertTrue(self.new_launch().startup())
        self.opens_directly(self.home)

    def test_run_returns_to_interactive_login_on_file_sign_out(self):
        self.vault.save(self.scope(self.home), "owner", "original password")
        desktop = self.new_launch()

        def sign_out():
            self.assertEqual(event_loop.exec.call_count, 1)
            file_menu = desktop.window.menuBar().actions()[0].menu()
            next(a for a in file_menu.actions() if a.text() == "Sign out").trigger()
            return 0

        event_loop = Mock()
        event_loop.exec.side_effect = sign_out
        with self.cancel_sign_in(signed_out=True):
            self.assertEqual(desktop.run(event_loop), 0)
            event_loop.exec.assert_called_once()

    def test_missing_wrong_and_unreadable_credentials_fall_back_to_login(self):
        self.expect_prompt()
        self.vault.save(self.scope(self.home), "owner", "incorrect password")
        self.expect_prompt()
        self.vault.save(self.scope(self.home), "owner", "original password")
        with patch.object(self.vault, "load", side_effect=OSError("vault unavailable")):
            self.expect_prompt()

    def test_failed_vault_removal_cannot_reverse_sign_out(self):
        self.vault.save(self.scope(self.home), "owner", "original password")
        self.opens_directly(self.home)
        with patch.object(self.vault, "forget", side_effect=OSError("vault busy")), patch.object(QMessageBox, "warning"):
            self.desktop._sign_out()
        self.expect_prompt(signed_out=True)

    def test_sign_out_clears_linked_aliases_and_leaves_another_users_login_alone(self):
        other, _ = self.library.create("Imported", "owner", "someone else's password")
        service = SuperuserService(self.library, self.home, self.owner, "original password")
        directory = service.directory()
        alias = service.transfer_workspace(next(w for w in directory.workspaces if w.name == "Imported"),
                                           next(u for u in directory.users if u.is_superuser))
        self.assertNotEqual(alias, "owner")
        shared, actor = self.library.create_for("Shared", self.home, self.owner)
        self.library.accounts(shared).save_account(actor, "member", "viewer", "member password")
        self.vault.save(self.scope(self.home), "owner", "original password")
        self.vault.save(self.scope(other), alias, "original password")
        self.vault.save(self.scope(shared), "member", "member password")
        self.opens_directly(self.home)
        self.desktop.make_active(other)
        self.opens_directly(other, alias)
        self.desktop._sign_out()
        self.assertIsNone(self.vault.load(self.scope(self.home)))
        self.assertIsNone(self.vault.load(self.scope(other)))
        self.assertEqual(self.vault.load(self.scope(shared)), ("member", "member password"))

    def test_unremembered_login_cannot_reopen_previous_user_if_vault_cleanup_fails(self):
        self.accounts.save_account(self.owner, "other", "viewer", "another password")
        self.vault.save(self.scope(self.home), "owner", "original password")

        def submit(dialog):
            dialog.local_user.setText("other")
            dialog.local_password.setText("another password")
            dialog.local_memory.choice.setChecked(False)
            dialog.local_open.click()
            return dialog.result()

        with patch.object(self.vault, "forget", side_effect=OSError("vault busy")), \
                patch.object(QMessageBox, "warning"), patch.object(SignInDialog, "exec", submit):
            self.assertTrue(self.new_launch().sign_in(self.home))
        self.assertEqual(self.desktop.window.repository.account.username, "other")
        self.expect_prompt()

    def test_sidebar_switch_restores_linked_workspace_without_copying_password(self):
        child, _ = self.library.create_for("Team", self.home, self.owner)
        self.vault.save(self.scope(self.home), "owner", "original password")
        self.opens_directly(self.home)
        self.desktop.make_active(child)
        self.assertEqual(self.desktop.window.workspace_path, child)
        self.opens_directly(child)
        self.assertIsNone(self.vault.load(self.scope(child)))
        self.desktop._sign_out()
        self.expect_prompt(signed_out=True)

    def test_missing_last_workspace_cannot_silently_open_another_destination(self):
        child, _ = self.library.create_for("Team", self.home, self.owner)
        self.vault.save(self.scope(self.home), "owner", "original password")
        self.opens_directly(self.home)
        self.desktop.make_active(child)
        self.close_window()
        child.parent.rename(child.parent.with_name("unavailable"))
        self.expect_prompt()

    def test_transferred_workspace_never_reopens_as_another_saved_user(self):
        child, actor = self.library.create_for("Team", self.home, self.owner)
        self.library.accounts(child).save_account(actor, "other", "admin", "another password")
        self.vault.save(self.scope(self.home), "owner", "original password")
        self.vault.save(self.scope(child), "other", "another password")
        self.opens_directly(self.home)
        self.desktop.make_active(child)
        self.opens_directly(child)
        self.assertEqual(self.vault.load(self.scope(child)), ("other", "another password"))
        self.close_window()
        service = SuperuserService(self.library, self.home, self.owner, "original password")
        directory = service.directory()
        service.transfer_workspace(next(w for w in directory.workspaces if w.name == "Team"),
                                   next(u for u in directory.users if u.key.username == "other"))
        self.expect_prompt()
