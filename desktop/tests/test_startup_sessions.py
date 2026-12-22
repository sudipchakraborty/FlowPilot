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

    def new_launch(self, *, restore=True):
        self.close_window()
        self.desktop = DesktopWorkspaces(
            WorkspaceLibrary(self.home, self.seed), self.seed, remember=self.vault, restore=restore,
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
    def sign_in_prompt(self, username=None, password=None, *, remember=False):
        """! Require exactly one blank form, even after a failed attempt to resume a saved login."""
        prompts = []

        def interact(dialog):
            prompts.append(dialog)
            self.assertFalse(dialog.local_user.text())
            self.assertFalse(dialog.local_password.text())
            self.assertFalse(dialog.local_memory.choice.isChecked())
            self.assertFalse(dialog.local_feedback.text())
            if username is None:
                return QDialog.DialogCode.Rejected
            dialog.local_user.setText(username)
            dialog.local_password.setText(password)
            dialog.local_memory.choice.setChecked(remember)
            dialog.local_open.click()
            if not dialog.result():
                self.assertIsNone(dialog.session)
                self.assertTrue(dialog.local_feedback.text())
            return dialog.result()

        with patch.object(SignInDialog, "exec", interact):
            yield
        self.assertEqual(len(prompts), 1)

    def expect_prompt(self):
        desktop = self.new_launch()
        with self.sign_in_prompt():
            self.assertFalse(desktop.startup())
        self.assertIsNone(desktop.window)

    def open_as(self, username, password, expected, *, remember=False, restore=True):
        """! Start a new instance and submit credentials without providing a workspace hint."""
        desktop = self.new_launch(restore=restore)
        with self.sign_in_prompt(username, password, remember=remember):
            self.assertEqual(desktop.startup(), expected is not None)
        if expected is None:
            self.assertIsNone(desktop.window)
        else:
            self.assertEqual(desktop.window.workspace_path, expected)
            self.assertEqual(desktop.window.repository.account.username, username.strip().lower())

    def test_existing_saved_login_skips_dialog_on_upgrade_and_normal_close(self):
        self.vault.save(self.scope(self.home), "owner", "original password")
        self.opens_directly(self.home)
        self.opens_directly(self.home)
        self.assertNotIn(b"original password", self.settings.read_bytes())

    def test_credentials_select_independent_accounts_without_merging_permissions_or_saving_passwords(self):
        first, owner = self.library.create("Personal", "author", "personal password")
        other, manager = self.library.create("Business", "owner", "business password")
        self.library.accounts(other).save_account(manager, "author", "viewer", "also business")
        self.open_as("author", "personal password", first)
        self.assertEqual(self.desktop.workspace_choices(), [(first, "Personal", True)])
        self.assertEqual(self.desktop.window.repository.account.role, "admin")
        self.open_as("author", "also business", other)
        self.assertEqual(self.desktop.workspace_choices(), [(other, "Business", True)])
        self.assertEqual(self.desktop.window.repository.account.role, "viewer")
        self.open_as(" Author ", "personal password", first)
        self.open_as("owner", "business password", other)
        self.library.accounts(first).save_profile(
            owner, current_password="personal password", new_password="new personal password")
        self.open_as("author", "personal password", None)
        self.open_as("author", "new personal password", first)
        for path in (self.home, first, other):
            self.assertIsNone(self.vault.load(self.scope(path)))
        self.assertNotIn(b"personal password", self.settings.read_bytes())
        self.assertNotIn(b"business password", self.settings.read_bytes())

    def test_missing_last_workspace_allows_manual_login_to_another_available_store(self):
        target, _ = self.library.create("Independent", "owner", "other password")
        last, _ = self.library.create("Last", "owner", "last password")
        self.open_as("owner", "last password", last, remember=True)
        self.close_window()
        last.unlink()
        self.open_as("owner", "other password", target)
        self.assertFalse(last.exists())
        self.assertEqual(self.vault.load(self.scope(last)), ("owner", "last password"))
        self.assertIsNone(self.vault.load(self.scope(target)))

    def test_private_password_selects_its_workspace_and_explicit_launch_stays_at_home(self):
        child, actor = self.library.create_for("Other", self.home, self.owner)
        self.library.accounts(child).save_profile(
            actor, current_password="original password", new_password="other password")
        self.open_as("owner", "other password", None, restore=False)
        self.open_as("owner", "original password", self.home, restore=False)
        self.open_as("owner", "other password", child, remember=True)
        self.assertEqual(self.desktop.workspace_choices(), [(child, "Other", True)])
        self.assertIsNone(self.vault.load(self.scope(self.home)))
        self.assertEqual(self.vault.load(self.scope(child)), ("owner", "other password"))
        self.opens_directly(child)
        self.desktop._sign_out()
        self.open_as("owner", "original password", self.home)
        self.assertEqual(self.desktop.workspace_choices(), [(self.home, "Example", True)])

    def test_revoked_source_still_allows_login_to_an_authorized_linked_workspace(self):
        self.accounts.save_account(self.owner, "sam", "viewer", "member password")
        member = self.accounts.authenticate("sam", "member password")
        child, _ = self.library.create_for("Assigned", self.home, member)
        service = SuperuserService(self.library, self.home, self.owner, "original password")
        home = next(row for row in service.directory().workspaces if not row.key)
        service.set_permissions(home, service.permissions(home), {"owner"})
        self.open_as("sam", "member password", child)
        self.assertEqual(self.desktop.workspace_choices(), [(child, "Assigned", True)])
        self.assertEqual(self.desktop.window.sidebar.workspace_list.count(), 1)

    def test_replaced_account_with_identical_credentials_requires_manual_login(self):
        first, manager = self.library.create("Team", "lead", "team password")
        accounts = self.library.accounts(first)
        accounts.save_account(manager, "owner", "viewer", "team member password")
        self.open_as("owner", "team member password", first, remember=True)
        self.close_window()
        accounts.remove_account(manager, "owner")
        accounts.save_account(manager, "owner", "viewer", "team member password")
        self.expect_prompt()
        self.open_as("owner", "team member password", first)
        self.assertEqual(self.desktop.window.repository.account.role, "viewer")

    def test_cancel_after_sign_out_stays_signed_out_until_remembered_login(self):
        self.vault.save(self.scope(self.home), "owner", "original password")
        self.opens_directly(self.home)
        self.desktop._sign_out()
        self.expect_prompt()
        self.expect_prompt()
        self.open_as("owner", "original password", self.home, remember=True)
        self.opens_directly(self.home)

    def test_file_sign_out_accepts_another_workspace_login_without_restarting(self):
        other, _ = self.library.create("Other", "owner", "other password")
        self.vault.save(self.scope(self.home), "owner", "original password")
        desktop = self.new_launch()

        def run_window():
            if event_loop.exec.call_count == 1:
                self.assertEqual(desktop.window.workspace_path, self.home)
                file_menu = desktop.window.menuBar().actions()[0].menu()
                next(a for a in file_menu.actions() if a.text() == "Sign out").trigger()
            else:
                self.assertEqual(desktop.window.workspace_path, other)
                self.assertEqual(desktop.workspace_choices(), [(other, "Other", True)])
                desktop.window.close()
            return 0

        event_loop = Mock()
        event_loop.exec.side_effect = run_window
        with self.sign_in_prompt("owner", "other password"):
            self.assertEqual(desktop.run(event_loop), 0)
        self.assertEqual(event_loop.exec.call_count, 2)
        self.assertIsNone(self.vault.load(self.scope(self.home)))
        self.assertIsNone(self.vault.load(self.scope(other)))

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
        self.expect_prompt()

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
        self.assertEqual(self.vault.load(self.scope(self.home))[0], "owner")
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
        self.expect_prompt()

    def change_password(self):
        window = self.desktop.window
        updated = window.repository.save_profile(current_password="original password", new_password="changed password")
        window._password_changed(updated.username, "changed password")

    def test_switched_password_change_moves_resume_to_destination_and_signs_out_independently(self):
        child, _ = self.library.create_for("Team", self.home, self.owner)
        self.vault.save(self.scope(self.home), "owner", "original password")
        self.opens_directly(self.home)
        self.desktop.make_active(child)
        self.opens_directly(child)
        self.change_password()
        self.assertEqual(self.vault.load(self.scope(self.home)), ("owner", "original password"))
        self.assertEqual(self.vault.load(self.scope(child)), ("owner", "changed password"))
        self.assertNotIn(b"changed password", self.settings.read_bytes())
        self.opens_directly(child)
        self.desktop._sign_out()
        self.assertIsNone(self.vault.load(self.scope(child)))
        self.assertEqual(self.vault.load(self.scope(self.home)), ("owner", "original password"))
        self.expect_prompt()

    def test_password_change_with_another_login_at_destination_keeps_both_saved_entries(self):
        child, actor = self.library.create_for("Team", self.home, self.owner)
        self.library.accounts(child).save_account(actor, "member", "viewer", "member password")
        self.vault.save(self.scope(self.home), "owner", "original password")
        self.vault.save(self.scope(child), "member", "member password")
        self.opens_directly(self.home)
        self.desktop.make_active(child)
        self.change_password()
        self.assertEqual(self.vault.load(self.scope(self.home)), ("owner", "original password"))
        self.assertEqual(self.vault.load(self.scope(child)), ("member", "member password"))
        self.expect_prompt()

    def test_password_change_after_opt_out_does_not_refresh_a_stale_saved_entry(self):
        self.vault.save(self.scope(self.home), "owner", "original password")
        desktop = self.new_launch()
        local = desktop._services(self.home)
        desktop._activate(local.session(self.owner), local, remembered=False)
        self.change_password()
        self.assertEqual(self.vault.load(self.scope(self.home)), ("owner", "original password"))
        self.expect_prompt()

    def test_remembered_group_destination_rechecks_membership_and_disables_view_transfers(self):
        self.accounts.save_account(self.owner, "auditor", "viewer", "auditor password")
        member = self.accounts.authenticate("auditor", "auditor password")
        child, _ = self.library.create("Reports", "other", "second password")
        service = SuperuserService(self.library, self.home, self.owner, "original password")
        row = next(w for w in service.directory().workspaces if w.key)
        group = service.save_group(None, "Review", {self.accounts.identity(member, "")})
        service.set_group_policy(row, service.group_policy(row), {group.id: "view"})
        self.vault.save(self.scope(self.home), "auditor", "auditor password")
        self.opens_directly(self.home, "auditor")
        self.desktop._updates = Mock()
        with (patch("flowpilot_desktop.desktop_workspaces.SyncController",
                    side_effect=AssertionError("Unexpected project sync")) as sync,
              patch.object(NotificationService, "start") as notify,
              patch.object(QMessageBox, "warning") as warnings):
            self.desktop.make_active(child)
            warnings.assert_not_called()
            self.assertEqual(self.desktop.window.repository.account.role, "view")
            sync.assert_not_called()
            notify.assert_not_called()
        self.assertIsNone(self.vault.load(self.scope(child)))
        self.opens_directly(child, "auditor")
        service.save_group(group, group.name, set())
        self.expect_prompt()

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
