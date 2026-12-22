"""! Native workspace settings and ownership workflows with disposable identities."""

import os
import unittest
from dataclasses import replace
from unittest.mock import Mock

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from flowpilot_desktop.administration.dialog import SuperuserDialog
from flowpilot_desktop.app import WorkspaceWindow
from flowpilot_desktop.core import WorkspaceError
from flowpilot_desktop.dialogs import WorkspaceSettingsDialog
from tests.test_admin_dialog import directory
from tests.test_core import seed_data


class WorkspaceAccessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def modal(self, trigger, interact):
        errors = []

        def inspect():
            popup = self.app.activeModalWidget()
            try:
                interact(popup)
            except Exception as error:
                errors.append(error)
            finally:
                if popup is not None and popup.isVisible():
                    popup.reject()

        QTimer.singleShot(0, inspect)
        trigger()
        if errors:
            raise errors[0]

    def settings(self, command=None, *, remote=False):
        repository = Mock(spec=["read", "is_remote"], is_remote=remote)
        repository.read.return_value = seed_data()
        window = WorkspaceWindow(repository, superuser=command, connection_settings=QWidget)
        self.addCleanup(window.close)
        return window

    def test_settings_closes_before_reauthenticating_for_workspace_ownership(self):
        command = Mock(side_effect=lambda **_: self.assertIsNone(self.app.activeModalWidget()))
        window = self.settings(command)

        def run(dialog):
            self.assertIsInstance(dialog, WorkspaceSettingsDialog)
            tabs = dialog.tabs
            labels = [tabs.tabText(i) for i in range(tabs.count())]
            tabs.setCurrentIndex(labels.index("Workspace access"))
            pane = tabs.currentWidget()
            pane.collaboration.click()
            self.assertEqual(tabs.tabText(tabs.currentIndex()), "Collaboration")
            tabs.setCurrentWidget(pane)
            pane.manage.click()

        self.modal(window.open_settings, lambda dialog: dialog.reject())
        command.assert_not_called()
        self.modal(window.open_settings, run)
        command.assert_called_once_with(workspaces=True)

    def test_no_library_panel_for_ordinary_administrator_or_remote_session(self):
        def check(dialog):
            tabs = dialog.tabs
            labels = [tabs.tabText(i) for i in range(tabs.count())]
            self.assertNotIn("Workspace access", labels)
            self.assertIn("Collaboration", labels)

        self.modal(self.settings().open_settings, check)
        self.modal(self.settings(Mock(), remote=True).open_settings, check)

    def administration(self, data):
        self.service = Mock()
        self.service.directory.return_value = data
        dialog = SuperuserDialog(self.service, workspaces=True)
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        self.assertEqual(dialog.tabs.currentWidget(), dialog.workspaces)
        return dialog

    def test_permissions_lock_owner_and_preserve_original_snapshot_on_error(self):
        from flowpilot_desktop.administration.models import Permission

        data = directory()
        dialog = self.administration(data)
        dialog.workspaces.search.setText("absent workspace")
        self.assertFalse(dialog.manage_access.isEnabled())
        dialog.workspaces.search.setText("Studio")
        rows = (Permission("alex.2", "admin", True, True, "2"),
                Permission("alex", "editor", True, False, "3"),
                Permission("user", "viewer", False, False, "4"))
        self.service.permissions.return_value = rows
        self.service.set_permissions.side_effect = [WorkspaceError("Refresh and try again."), None]

        def edit(form):
            self.assertFalse(form.save.isEnabled())
            protected, member, blocked = [form.table.topLevelItem(i) for i in range(3)]
            self.assertFalse(protected.flags() & Qt.ItemFlag.ItemIsUserCheckable)
            self.assertEqual(protected.checkState(0), Qt.CheckState.Checked)
            self.assertEqual(blocked.checkState(0), Qt.CheckState.Unchecked)
            for account in (member, blocked):
                form.table.setCurrentItem(account)
                QTest.keyClick(form.table, Qt.Key.Key_Space)
            form.save.click()
            self.assertTrue(form.isVisible())
            self.assertIn("Refresh", form.feedback.text())
            form.save.click()
            self.assertTrue(form.result())

        self.modal(dialog.manage_access.click, lambda form: form.reject())
        self.service.set_permissions.assert_not_called()
        self.modal(dialog.manage_access.click, edit)
        self.service.set_permissions.assert_called_with(data.workspaces[1], rows, {"alex.2", "user"})
        self.assertEqual(dialog.workspaces.selected, data.workspaces[1])

    def test_transferring_local_owner_defaults_to_removal_with_explicit_opt_out(self):
        data = directory()
        local = replace(data.workspaces[1], owner=data.users[2].key)
        dialog = self.administration(replace(data, workspaces=(data.workspaces[0], local)))
        self.service.transfer_workspace.return_value = "owner"
        dialog.workspaces.table.setCurrentItem(dialog.workspaces.table.topLevelItem(1))
        dialog.new_owner.setCurrentIndex(0)
        self.modal(dialog.move_workspace.click, lambda prompt: prompt.reject())
        self.service.transfer_workspace.assert_not_called()

        def approve(prompt):
            self.assertIsInstance(prompt, QMessageBox)
            self.assertIn("Studio", prompt.text())
            self.assertTrue(prompt.checkBox().isChecked())
            self.assertEqual(prompt.defaultButton(), prompt.button(QMessageBox.StandardButton.Cancel))
            if keep:
                prompt.checkBox().click()
            next(button for button in prompt.buttons() if button != prompt.defaultButton()).click()

        for keep in (False, True):
            dialog.new_owner.setCurrentIndex(0)
            self.modal(dialog.move_workspace.click, approve)
            extras = {} if keep else {"revoke_previous": True}
            self.service.transfer_workspace.assert_called_with(local, data.users[0], **extras)
            self.assertEqual(dialog.workspaces.selected, local)
