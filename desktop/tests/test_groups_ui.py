"""! Exercise the native group administration workflow against a temporary library."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from flowpilot_desktop.administration.dialog import SuperuserDialog
from flowpilot_desktop.administration.service import SuperuserService
from flowpilot_desktop.core import WorkspaceError
from flowpilot_desktop.workspace_library import WorkspaceLibrary, account_file
from tests.test_core import seed_data


class GroupAdministrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory())).resolve() / "home.json"
        home.write_text(json.dumps(seed_data()), encoding="utf-8")
        library = WorkspaceLibrary(home, home)
        accounts = library.accounts(home)
        founder = accounts.bootstrap("founder", "founder password")
        accounts.save_account(founder, "alex", "viewer", "home password")
        target, lead = library.create("Studio", "lead", "studio password")
        self.accounts = library.accounts(target)
        self.accounts.save_account(lead, "alex", "editor", "team password")
        self.service = SuperuserService(library, home, founder, "founder password")
        self.dialog = SuperuserDialog(self.service, workspaces=True)
        self.addCleanup(self.dialog.close)
        self.dialog.show()
        self.app.processEvents()
        self.assertIn("Groups", [self.dialog.tabs.tabText(i) for i in range(self.dialog.tabs.count())])
        self.dialog.workspaces.search.setText("Studio")
        self.workspace = self.dialog.workspaces.selected
        self.people = {u.origin: u.key for u in self.dialog.data.users if u.key.username == "alex"}

    def modal(self, trigger, interact):
        errors = []

        def handle():
            popup = self.app.activeModalWidget()
            try:
                self.assertIsNotNone(popup)
                interact(popup)
            except Exception as error:
                errors.append(error)
            finally:
                if popup is not None and popup.isVisible():
                    popup.reject()

        QTimer.singleShot(0, handle)
        trigger()
        if errors:
            raise errors[0]

    def confirm(self, message):
        self.assertIsInstance(message, QMessageBox)
        self.assertEqual(message.defaultButton(), message.button(QMessageBox.StandardButton.Cancel))
        next(button for button in message.buttons() if button != message.defaultButton()).click()

    def test_search_preserves_checked_members_and_distinguishes_identical_usernames(self):
        dialog = self.dialog
        dialog.tabs.setCurrentWidget(dialog.groups)

        def toggle(form, workspace):
            form.search.setText("alex")
            member = next(form.table.topLevelItem(i) for i in range(form.table.topLevelItemCount())
                          if form.table.topLevelItem(i).text(2) == workspace and not form.table.topLevelItem(i).isHidden())
            form.table.setCurrentItem(member)
            QTest.keyClick(form.table, Qt.Key.Key_Space)

        def create(form):
            form.name.setText("Design")
            toggle(form, "Example")
            form.search.setText("no matches")
            form.save.click()

        self.modal(dialog.add_group.click, create)
        group, = self.service.groups()
        self.assertEqual(group.members, {self.people["Example"]})

        def edit(form):
            form.name.setText("Production")
            toggle(form, "Example")
            toggle(form, "Studio")
            form.save.click()

        self.modal(dialog.edit_group.click, edit)
        changed, = self.service.groups()
        self.assertEqual(changed.id, group.id)
        self.assertEqual(changed.name, "Production")
        self.assertEqual(changed.members, {self.people["Studio"]})
        dialog.groups.search.setText("Design")
        self.assertFalse(dialog.delete_group.isEnabled())
        dialog.groups.search.setText("Studio")
        self.modal(dialog.delete_group.click, lambda popup: popup.reject())
        self.assertTrue(self.service.groups())
        self.modal(dialog.delete_group.click, self.confirm)
        self.assertFalse(self.service.groups())

    def test_workspace_restrictions_preview_aliases_and_restore_direct_access(self):
        dialog = self.dialog
        team = self.service.save_group(None, "Studio team", {self.people["Studio"], self.people["Example"]})
        leads = self.service.save_group(None, "Design leads", {self.people["Example"]})
        dialog.refresh.click()

        def preview(form):
            entries = [form.table.topLevelItem(i) for i in range(form.table.topLevelItemCount())]
            roles = {entry.text(0): entry.text(3) for entry in entries}
            self.assertEqual(roles, {"alex": "View", "alex.2": "Write", "lead": "Admin"})

        def restrict(form):
            form.restricted.click()
            self.assertFalse(form.save.isEnabled())
            for group, level in ((team, "view"), (leads, "write")):
                choice = form.levels[group.id]
                choice.setCurrentIndex(choice.findData(level))
            self.modal(form.preview.click, preview)
            form.save.click()

        self.modal(dialog.group_access.click, restrict)
        self.assertEqual(dict(self.service.group_policy(self.workspace).grants), {team.id: "view", leads.id: "write"})
        self.assertEqual(self.accounts.authenticate("alex", "team password").role, "view")
        self.assertEqual(self.accounts.authenticate("alex.2", "home password").role, "editor")
        self.assertEqual(dialog.workspaces.selected.key, self.workspace.key)
        self.assertIn("Groups", dialog.workspaces.table.currentItem().text(4))
        dialog.tabs.setCurrentWidget(dialog.groups)
        self.assertFalse(dialog.delete_group.isEnabled())
        dialog.tabs.setCurrentWidget(dialog.workspaces)

        def restore(form):
            self.assertTrue(form.restricted.isChecked())
            form.restricted.click()
            self.modal(form.save.click, lambda prompt: prompt.reject())
            self.assertTrue(form.isVisible())
            self.modal(form.save.click, self.confirm)

        self.modal(dialog.group_access.click, restore)
        self.assertFalse(self.service.group_policy(self.workspace).grants)
        self.assertEqual(self.accounts.authenticate("alex", "team password").role, "editor")
        with self.assertRaises(WorkspaceError):
            self.accounts.authenticate("alex.2", "home password")

    def test_linked_owner_returns_to_group_access_after_transfer(self):
        dialog = self.dialog
        linked = next(user for user in dialog.data.users if user.key == self.people["Example"])
        group = self.service.save_group(None, "Observers", {linked.key})
        policy = self.service.group_policy(self.workspace)
        self.service.set_group_policy(self.workspace, policy, {group.id: "read"})
        self.service.transfer_workspace(self.workspace, linked)
        dialog.refresh.click()
        dialog.new_owner.setCurrentIndex(next(i for i in range(dialog.new_owner.count())
                                              if dialog.new_owner.itemData(i).key == self.workspace.owner))

        def transfer(prompt):
            self.assertIn("group permissions", prompt.text())
            self.confirm(prompt)

        self.modal(dialog.move_workspace.click, transfer)
        self.assertEqual(self.accounts.authenticate("alex.2", "home password").role, "viewer")

    def test_concurrent_membership_change_rejects_stale_edit_and_keeps_form_open(self):
        dialog = self.dialog
        group = self.service.save_group(None, "Reviewers", {self.people["Studio"]})
        dialog.refresh.click()
        dialog.tabs.setCurrentWidget(dialog.groups)

        def stale(form):
            self.service.save_group(group, "Reviewers", {self.people["Example"]})
            form.name.setText("Renamed")
            form.save.click()
            self.assertTrue(form.isVisible())
            self.assertTrue(form.feedback.text())

        self.modal(dialog.edit_group.click, stale)
        current, = self.service.groups()
        self.assertEqual(current.members, {self.people["Example"]})
        self.assertEqual(current.name, "Reviewers")

    def test_empty_directory_guides_creation_and_protected_only_access_requires_confirmation(self):
        dialog = self.dialog
        dialog.group_access.click()
        self.assertIs(dialog.tabs.currentWidget(), dialog.groups)
        self.assertEqual(dialog.workspaces.selected.key, self.workspace.key)
        group = self.service.save_group(None, "Observers", set())
        dialog.refresh.click()
        dialog.tabs.setCurrentWidget(dialog.workspaces)

        def enable(form):
            form.restricted.click()
            field = form.levels[group.id]
            field.setCurrentIndex(field.findData("read"))
            self.modal(form.save.click, lambda prompt: prompt.reject())
            self.assertFalse(self.service.group_policy(self.workspace).grants)
            self.modal(form.save.click, self.confirm)

        self.modal(dialog.group_access.click, enable)
        with self.assertRaises(WorkspaceError):
            self.accounts.authenticate("alex", "team password")
        self.assertEqual(self.accounts.authenticate("lead", "studio password").role, "admin")

    def test_missing_group_can_be_repaired_without_implicitly_restoring_direct_logins(self):
        group = self.service.save_group(None, "Missing", set())
        policy = self.service.group_policy(self.workspace)
        self.service.set_group_policy(self.workspace, policy, {group.id: "read"})
        # Simulate the library directory being restored from a different backup.
        path = account_file(self.service.library.home)
        data = json.loads(path.read_text(encoding="utf-8"))
        data["groupAccess"]["groups"].clear()
        path.write_text(json.dumps(data), encoding="utf-8")
        self.dialog._reload()

        def repair(form):
            self.assertTrue(form.restricted.isChecked())
            self.assertFalse(form.save.isEnabled())
            self.assertIn("missing", form.hint.text().lower())
            form.restricted.click()
            self.modal(form.save.click, self.confirm)

        self.modal(self.dialog.group_access.click, repair)
        self.assertFalse(self.service.group_policy(self.workspace).grants)
