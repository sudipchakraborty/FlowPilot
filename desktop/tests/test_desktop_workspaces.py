"""End-to-end native menu and toolbar tests with disposable workspaces and preferences."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import QSettings, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QFrame, QLineEdit, QMessageBox, QPushButton, QToolButton

from flowpilot_desktop.collaboration.accounts import AccountStore
from flowpilot_desktop.connections import SignInDialog
from flowpilot_desktop.create_workspace_dialog import CreateWorkspaceDialog
from flowpilot_desktop.core.transfer import read_workspace_export
from flowpilot_desktop.desktop_workspaces import DesktopWorkspaces
from flowpilot_desktop.editor import ItemDialog
from flowpilot_desktop.notifications import NotificationService, NotificationSettingsPane
from flowpilot_desktop.workspace_library import WorkspaceLibrary, account_file
from tests.test_core import seed_data


class DesktopWorkspaceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        self.home = root / "desktop.json"
        self.seed = root / "seed.json"
        self.library = WorkspaceLibrary(self.home, self.seed)
        self.seed.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.home.write_bytes(self.seed.read_bytes())
        AccountStore(account_file(self.home)).bootstrap("owner", "original password")
        self.settings = root / "prefs.ini"
        # Avoid starting a long-lived background email worker in unit tests.
        start = patch.object(NotificationService, "start")
        start.start()
        self.addCleanup(start.stop)
        self.desktop = self.controller()
        self.addCleanup(self.close_window)

    def controller(self, **options):
        return DesktopWorkspaces(
            self.library, self.seed, settings_factory=lambda: QSettings(str(self.settings), QSettings.Format.IniFormat),
            **options,
        )

    def close_window(self):
        if self.desktop.window is not None:
            self.desktop.window.close()
        self.desktop._resources.close()
        self.app.processEvents()

    def modal(self, trigger, fill):
        failures = []

        def interact():
            dialog = self.app.activeModalWidget()
            try:
                fill(dialog)
            except Exception as error:
                failures.append(error)
            finally:
                if dialog is not None and dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(0, interact)
        with patch.object(QMessageBox, "warning") as warning:
            trigger()
        if failures:
            raise failures[0]
        warning.assert_not_called()

    def login(self, dialog, password="original password", username="owner"):
        self.assertIsInstance(dialog, SignInDialog)
        dialog.local_user.setText(username)
        dialog.local_password.setText(password)
        dialog.local_open.click()
        self.assertTrue(dialog.result(), dialog.local_feedback.text())

    def file_action(self, title):
        file_menu = self.desktop.window.menuBar().actions()[0].menu()
        self.assertEqual(file_menu.title().replace("&", ""), "File")
        return next(action for action in file_menu.actions() if action.text() == title)

    def make_active_menu(self):
        menu = self.file_action("Make active").menu()
        menu.aboutToShow.emit()
        return {action.text(): action for action in menu.actions()}

    def switch_button(self):
        self.app.processEvents()
        buttons = [button for button in self.desktop.window.findChildren(QPushButton)
                   if button.isVisible() and button.text() == "Switch workspace"]
        self.assertEqual(len(buttons), 1)
        return buttons[0]

    def choose_workspace(self, dialog, path):
        self.assertIsInstance(dialog, SignInDialog)
        picker = dialog.local_picker
        picker.setCurrentIndex(next(i for i in range(picker.count()) if picker.itemData(i) == path))
        self.assertEqual(picker.currentData(), path)

    def test_switch_workspace_from_sidebar_and_back_from_file_menu(self):
        other, _ = self.library.create("Another", "owner", "second password")
        self.modal(lambda: self.desktop.sign_in(self.home), self.login)
        window = self.desktop.window
        switch = self.switch_button()
        settings = window.sidebar.settings_button
        self.assertTrue(window.sidebar.isAncestorOf(switch))
        self.assertGreater(switch.mapToGlobal(switch.rect().topLeft()).y(),
                           settings.mapToGlobal(settings.rect().bottomLeft()).y())
        self.assertTrue(self.file_action("Sign out").isEnabled())

        def select_other(dialog):
            self.assertEqual(dialog.windowTitle(), "Switch workspace")
            self.assertEqual(dialog.local_picker.currentText(), "Example (current)")
            self.choose_workspace(dialog, other)
            self.login(dialog, "second password")

        def select_original(dialog):
            self.choose_workspace(dialog, self.home)
            self.login(dialog)

        self.modal(lambda: QTest.mouseClick(switch, Qt.LeftButton), select_other)
        self.assertEqual(self.desktop.window.workspace_path, other)
        self.assertEqual(self.controller().active_path, other)
        self.modal(self.file_action("Switch workspace…").trigger, select_original)
        self.assertEqual(self.desktop.window.workspace_path, self.home)
        self.assertEqual(self.controller().active_path, self.home)

    def test_switch_with_hidden_sidebar_keeps_current_session_on_failed_sign_in_and_cancel(self):
        other, _ = self.library.create("Another", "owner", "second password")
        self.modal(lambda: self.desktop.sign_in(self.home), self.login)
        window = self.desktop.window
        window.sidebar_toggle.click()
        switch = self.switch_button()
        console = window.tools.console_button
        self.assertLess(switch.mapToGlobal(switch.rect().topRight()).x(),
                        console.mapToGlobal(console.rect().topLeft()).x())

        def cancel(dialog):
            self.choose_workspace(dialog, other)
            dialog.local_user.setText("owner")
            dialog.local_password.setText("original password")
            dialog.local_open.click()
            self.assertTrue(dialog.local_feedback.text())
            self.assertTrue(dialog.isVisible())
            dialog.reject()

        self.modal(lambda: QTest.mouseClick(switch, Qt.LeftButton), cancel)
        self.assertIs(self.desktop.window, window)
        self.assertTrue(window.isVisible())
        self.assertEqual(window.repository.read()["workspace"]["name"], "Example")
        self.assertEqual(self.controller().active_path, self.home)
        window.sidebar_toggle.click()
        self.assertIs(self.switch_button(), switch)
        self.assertTrue(window.sidebar.isAncestorOf(switch))

    def test_switch_with_one_workspace_explains_local_and_lan_options(self):
        self.modal(lambda: self.desktop.sign_in(self.home), self.login)
        window = self.desktop.window

        def inspect(dialog):
            self.assertEqual(dialog.local_picker.currentData(), self.home)
            self.assertFalse(dialog.local_picker.isEnabled())
            self.assertIn("Create workspace", dialog.local_help.text())
            self.assertIn("LAN", dialog.local_help.text())
            dialog.reject()

        self.modal(self.switch_button().click, inspect)
        self.assertIs(self.desktop.window, window)
        self.assertFalse(self.desktop._signing_out)

    def create(self, dialog):
        self.assertIsInstance(dialog, CreateWorkspaceDialog)
        dialog.name.setText("Design & Build")
        if dialog.windowTitle() == "Import workspace":
            self.assertEqual(dialog.username.text(), "owner")
            dialog.password.setText("second password")
            dialog.repeat.setText("second password")
        else:
            self.assertEqual(dialog.findChildren(QLineEdit), [dialog.name])
        dialog.submit.click()
        self.assertTrue(dialog.result(), dialog.feedback.text())

    def shortcut(self, name, label):
        bar = self.desktop.window.findChild(QFrame, "topbar")
        button = bar.findChild(QToolButton, name)
        self.assertIsNotNone(button)
        self.assertTrue(button.isVisible())
        self.assertEqual(button.accessibleName(), label)
        self.assertIn(label, button.toolTip())
        return button

    def test_toolbar_creates_workspace_then_root_project_in_the_new_workspace_only(self):
        self.modal(lambda: self.desktop.sign_in(self.home), self.login)
        self.desktop.window.open_projects()
        before = self.home.read_bytes()
        workspace = self.shortcut("createWorkspaceShortcut", "Create workspace")
        self.modal(lambda: QTest.mouseClick(workspace, Qt.LeftButton), lambda dialog: dialog.reject())
        self.assertFalse(self.library.directory.exists())
        self.modal(lambda: QTest.mouseClick(workspace, Qt.LeftButton), self.create)
        self.assertNotEqual(self.desktop.active_path, self.home)

        def add_project(dialog):
            self.assertIsInstance(dialog, ItemDialog)
            dialog.fields.title.setText("North station")
            dialog.save_button.click()

        project = self.shortcut("createProjectShortcut", "Create project")
        self.modal(lambda: QTest.mouseClick(project, Qt.LeftButton), add_project)
        item, = self.desktop.window.repository.read()["items"]
        self.assertEqual((item["kind"], item["title"], item["parentId"]), ("project", "North station", None))
        self.assertEqual(self.home.read_bytes(), before)

    def test_viewer_cannot_create_projects_from_the_toolbar(self):
        accounts = AccountStore(account_file(self.home))
        owner = accounts.authenticate("owner", "original password")
        accounts.save_account(owner, "reader", "viewer", "viewer password")
        self.modal(lambda: self.desktop.sign_in(self.home),
                   lambda dialog: self.login(dialog, "viewer password", "reader"))
        self.assertFalse(self.shortcut("createProjectShortcut", "Create project").isEnabled())
        self.assertTrue(self.file_action("Export workspace…").isEnabled())
        self.assertFalse(self.file_action("Import workspace…").isEnabled())
        self.assertFalse(self.file_action("Replace active from JSON…").isEnabled())

    def test_file_export_and_import_make_an_independent_copy_of_the_signed_in_workspace(self):
        other, _ = self.library.create("Other", "administrator", "other password")
        self.modal(lambda: self.desktop.sign_in(self.home), self.login)
        window = self.desktop.window
        window.open_project("second")
        window._set_theme("dark")
        attachment = window.attachments.add("peer", "spec.dxf", b"spec bytes")
        protected = [self.home, account_file(self.home), other, account_file(other)]
        before = [path.read_bytes() for path in protected]
        archive = self.home.with_name("delivery.flowpilot")
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(archive), "")) as select:
            self.file_action("Export workspace…").trigger()
        self.assertIn("Example", select.call_args.args[1])
        self.assertIn("Example", select.call_args.args[2])
        self.assertTrue(archive.is_file())

        def import_copy(dialog):
            self.assertIsInstance(dialog, CreateWorkspaceDialog)
            self.assertEqual(dialog.windowTitle(), "Import workspace")
            self.assertEqual(dialog.name.text(), "Example (copy)")
            dialog.username.setText("newowner")
            dialog.password.setText("copy password")
            dialog.repeat.setText("copy password")
            dialog.submit.click()
            self.assertTrue(dialog.result(), dialog.feedback.text())

        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(archive), "")):
            self.modal(self.file_action("Import workspace…").trigger, lambda dialog: dialog.reject())
            self.assertIs(self.desktop.window, window)
            self.assertEqual(len(self.library.choices(self.home)), 2)
            self.modal(self.file_action("Import workspace…").trigger, import_copy)
        imported = self.desktop.window
        self.assertNotIn(imported.workspace_path, protected)
        self.assertEqual(imported.snapshot["workspace"]["name"], "Example (copy)")
        self.assertEqual(imported.project_id, "second")
        self.assertEqual(imported.theme, "dark")
        self.assertEqual([a.username for a in imported.repository.list_accounts()], ["newowner"])
        self.assertEqual(imported.attachments.download("peer", attachment["id"]), (attachment, b"spec bytes"))
        self.assertEqual([path.read_bytes() for path in protected], before)
        self.assertEqual(self.controller().active_path, imported.workspace_path)

    def test_json_export_and_import_support_moving_a_named_workspace_and_protect_storage(self):
        other, _ = self.library.create("North / West", "owner", "other password")
        self.modal(lambda: self.desktop.sign_in(other), lambda dialog: self.login(dialog, "other password"))
        window = self.desktop.window
        original = self.home.read_bytes()
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(self.home), "")), \
                patch.object(window, "_show_message") as warning:
            self.file_action("Export workspace…").trigger()
            warning.assert_called_once()
        self.assertEqual(self.home.read_bytes(), original)
        export = self.home.with_name("workspace-export.json")
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(export), "")) as select:
            self.file_action("Export workspace…").trigger()
            self.assertNotIn("/", select.call_args.args[2])
        self.assertEqual(read_workspace_export(export)[0], window.snapshot)
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(export), "")):
            self.modal(self.file_action("Import workspace…").trigger, self.create)
        self.assertEqual(self.desktop.window.snapshot["workspace"]["name"], "Design & Build")
        self.assertEqual(self.home.read_bytes(), original)

    def test_toolbar_shortcuts_share_file_actions_and_fit_between_location_and_account(self):
        self.modal(lambda: self.desktop.sign_in(self.home), self.login)
        window = self.desktop.window
        workspace = self.shortcut("createWorkspaceShortcut", "Create workspace")
        project = self.shortcut("createProjectShortcut", "Create project")
        self.assertIs(workspace.defaultAction(), self.file_action("Create workspace…"))
        self.assertIs(project.defaultAction(), self.file_action("Create project"))
        for width in (1280, window.minimumWidth()):
            window.resize(width, 650)
            self.app.processEvents()
            widgets = (window.location, workspace, project, window.connection_badge)
            for left, right in zip(widgets, widgets[1:]):
                self.assertLess(left.geometry().right(), right.geometry().left())
        for control in (workspace, project):
            icon = control.icon().pixmap(control.iconSize()).toImage()
            self.assertFalse(icon.isNull())
            self.assertEqual(icon.pixelColor(0, 0).alpha(), 0)

    def test_file_create_activates_then_switches_back_and_restores_per_workspace_state(self):
        self.modal(lambda: self.desktop.sign_in(self.home), self.login)
        first = self.desktop.window
        first.open_project("second")
        original = self.home.read_bytes(), account_file(self.home).read_bytes()
        self.modal(self.file_action("Create workspace…").trigger, self.create)
        window = self.desktop.window
        self.assertFalse(first.isVisible())
        self.assertTrue(window.isVisible())
        self.assertTrue(window.first_project.isVisible())
        self.assertIn("Design & Build", window.windowTitle())
        self.assertEqual(window.repository.account.role, "admin")
        self.assertFalse(window.snapshot["items"])
        self.assertNotEqual(window.notifications.path, first.notifications.path)
        created = window.workspace_path
        self.assertEqual(self.controller().active_path, created)
        self.assertEqual(self.controller(restore=False).active_path, self.home)
        self.assertEqual((self.home.read_bytes(), account_file(self.home).read_bytes()), original)
        window.dispatch({"type": "createItem", "item": {"kind": "project", "title": "New project"}})
        menu = self.make_active_menu()
        self.assertTrue(menu["Design && Build"].isChecked())
        self.assertFalse(menu["Design && Build"].isEnabled())
        with patch.object(SignInDialog, "exec", return_value=0) as prompt:
            menu["Example"].trigger()
            prompt.assert_not_called()
        self.assertEqual(self.desktop.window.workspace_path, self.home)
        self.assertEqual(self.desktop.window.project_id, "second")
        self.assertEqual(self.controller().active_path, self.home)
        with patch.object(SignInDialog, "exec", return_value=0) as prompt:
            self.make_active_menu()["Design && Build"].trigger()
            prompt.assert_not_called()
        self.assertEqual(self.desktop.window.snapshot["items"][0]["title"], "New project")
        self.assertEqual((self.home.read_bytes(), account_file(self.home).read_bytes()), original)

    def test_sidebar_add_switch_and_reopen_under_current_identity(self):
        self.library.create("Other user", "owner", "other password")
        self.modal(lambda: self.desktop.sign_in(self.home), self.login)
        self.desktop.window._set_theme("dark")
        sidebar = self.desktop.window.sidebar
        self.assertEqual(sidebar.workspace_list.count(), 1)
        self.assertTrue(sidebar.create_workspace_button.isVisible())
        self.modal(sidebar.create_workspace_button.click, self.create)
        created = self.desktop.active_path
        self.assertNotEqual(created, self.home)
        self.assertEqual(self.desktop.window.theme, "dark")
        self.assertEqual(self.desktop.window.repository.account.username, "owner")
        self.close_window()
        self.desktop = self.controller()
        self.modal(lambda: self.desktop.sign_in(self.desktop.active_path), self.login)
        self.assertEqual(self.desktop.window.workspace_path, created)
        for path in (self.home, created):
            self.app.processEvents()
            picker = self.desktop.window.sidebar.workspace_list
            self.assertEqual(picker.count(), 2)
            self.assertTrue(picker.isVisible())
            items = [picker.item(row) for row in range(picker.count())]
            self.assertEqual({item.text() for item in items}, {"Design & Build", "Example"})
            target = next(item for item in items if item.data(Qt.UserRole) == path)
            with patch.object(SignInDialog, "exec", return_value=0) as prompt:
                QTest.mouseClick(picker.viewport(), Qt.LeftButton, pos=picker.visualItemRect(target).center())
                prompt.assert_not_called()
            self.assertEqual(self.desktop.window.workspace_path, path)
            self.assertEqual(self.desktop.window.sidebar.workspace_list.currentItem().data(Qt.UserRole), path)
            self.assertEqual(self.desktop.window.repository.account.username, "owner")

        def select_original(dialog):
            self.choose_workspace(dialog, self.home)
            self.assertTrue(dialog.result())
        self.modal(self.switch_button().click, select_original)
        self.assertEqual(self.desktop.window.workspace_path, self.home)

    def test_recovery_settings_in_a_personal_workspace_configure_the_original_sender(self):
        self.modal(lambda: self.desktop.sign_in(self.home), self.login)
        self.modal(self.file_action("Create workspace…").trigger, self.create)

        def edit(dialog):
            pane = dialog.findChild(NotificationSettingsPane)
            pane.host.setText("mail.example.test")
            pane.sender.setText("owner@example.test")
            pane.save_button.click()
            self.assertIn("saved", pane.message.text())

        def settings(dialog):
            pane = dialog.findChild(NotificationSettingsPane)
            self.assertIsNotNone(pane.owner_recovery)
            self.modal(pane.owner_recovery.click, edit)

        self.modal(self.desktop.window.open_settings, settings)
        self.assertEqual(self.desktop._services(self.home).notifications.settings().host, "mail.example.test")
        self.assertFalse(self.desktop.window.notifications.settings().host)

    def test_superuser_menu_requires_password_and_refreshes_the_sidebar_after_transfer(self):
        from flowpilot_desktop.administration.dialog import SuperuserDialog
        from flowpilot_desktop.administration.unlock import UnlockDialog

        self.modal(lambda: self.desktop.sign_in(self.home), self.login)
        window = self.desktop.window
        window.repository.save_account("sam", "editor", "another password")
        home_user = window.repository.account
        personal, _ = self.library.create_for("Second", self.home, home_user)
        self.desktop.make_active(personal)
        self.desktop.make_active(self.home)
        window = self.desktop.window
        self.assertEqual(window.sidebar.workspace_list.count(), 2)
        action = window.workspace_menu.superuser_action
        self.assertIsNotNone(action)
        self.assertTrue(action.isEnabled())

        def unlock(dialog):
            self.assertIsInstance(dialog, UnlockDialog)
            dialog.password.setText("wrong password")
            dialog.submit.click()
            self.assertTrue(dialog.isVisible())
            self.assertFalse(dialog.password.text())
            self.assertTrue(dialog.feedback.text())
            dialog.password.setText("original password")
            dialog.submit.click()
            self.assertTrue(dialog.result())
            self.assertFalse(dialog.password.text())

        def change(dialog):
            target = next(u for u in dialog.data.users if u.key.username == "sam")
            item = next(w for w in dialog.data.workspaces if w.name == "Second")
            dialog.service.transfer_workspace(item, target)
            return 0

        with patch.object(SuperuserDialog, "exec", change):
            self.modal(action.trigger, unlock)
        self.assertEqual(window.sidebar.workspace_list.count(), 1)
        self.assertEqual(self.desktop.active_path, self.home)
        other, _ = self.library.create("Separate", "owner", "original password")
        self.modal(lambda: self.desktop.sign_in(other), self.login)
        self.assertIsNone(self.desktop.window.workspace_menu.superuser_action)

    def test_nonfounder_admin_cannot_replace_superuser_recovery_relay(self):
        self.modal(lambda: self.desktop.sign_in(self.home), self.login)
        self.desktop.window.repository.save_account("second", "admin", "second secret")
        self.modal(lambda: self.desktop.sign_in(self.home),
                   lambda dialog: self.login(dialog, "second secret", "second"))
        self.assertIsNone(self.desktop.window.workspace_menu.superuser_action)

        def settings(dialog):
            pane = dialog.findChild(NotificationSettingsPane)
            pane.host.setText("mail.example.test")
            pane.sender.setText("owner@example.test")
            pane.save_button.click()
            self.assertIn("superuser", pane.message.text().lower())

        self.modal(self.desktop.window.open_settings, settings)
        self.assertFalse(self.desktop.window.notifications.settings().host)

    def test_transfer_of_active_personal_workspace_returns_superuser_to_original(self):
        from flowpilot_desktop.administration.dialog import SuperuserDialog

        self.modal(lambda: self.desktop.sign_in(self.home), self.login)
        window = self.desktop.window
        window.repository.save_account("sam", "viewer", "another password")
        path, _ = self.library.create_for("Current", self.home, window.repository.account)
        self.desktop.make_active(path)

        def transfer(dialog):
            workspace = next(w for w in dialog.data.workspaces if w.name == "Current")
            new = next(u for u in dialog.data.users if u.key.username == "sam")
            dialog.service.transfer_workspace(workspace, new)
            return 0

        def unlock(dialog):
            dialog.password.setText("original password")
            dialog.submit.click()

        with patch.object(SuperuserDialog, "exec", transfer):
            self.modal(self.desktop.window.workspace_menu.superuser_action.trigger, unlock)
        self.assertEqual(self.desktop.window.workspace_path, self.home)
        self.assertEqual(self.desktop.window.sidebar.workspace_list.count(), 1)
        self.assertEqual(self.library.accounts(path).authenticate("sam", "another password").role, "admin")

    def test_superuser_password_reset_ends_session(self):
        from flowpilot_desktop.administration.dialog import SuperuserDialog

        self.modal(lambda: self.desktop.sign_in(self.home), self.login)

        def unlock(dialog):
            dialog.password.setText("original password")
            dialog.submit.click()

        def reset(dialog):
            dialog.service.reset_password(next(u for u in dialog.data.users if u.is_superuser), "replacement secret")
            dialog.sign_in_required = True
            return 1

        with patch.object(SuperuserDialog, "exec", reset):
            self.modal(self.desktop.window.workspace_menu.superuser_action.trigger, unlock)
        self.assertTrue(self.desktop._signing_out)
        self.assertFalse(self.desktop.window.isVisible())
        self.library.accounts(self.home).authenticate("owner", "replacement secret")

    def test_cancel_bad_password_and_activation_error_preserve_active_workspace(self):
        self.modal(lambda: self.desktop.sign_in(self.home), self.login)
        first = self.desktop.window
        self.modal(self.file_action("Create workspace…").trigger, lambda dialog: dialog.reject())
        self.assertFalse(self.library.directory.exists())
        other, _ = self.library.create("Another", "owner", "second password")

        def failed_login(dialog):
            self.assertEqual(dialog.local_picker.currentData(), other)
            dialog.local_user.setText("owner")
            dialog.local_password.setText("original password")
            dialog.local_open.click()
            self.assertTrue(dialog.isVisible())
            self.assertTrue(dialog.local_feedback.text())
            dialog.reject()

        self.modal(self.make_active_menu()["Another"].trigger, failed_login)
        self.assertIs(self.desktop.window, first)
        other.write_text("invalid JSON", encoding="utf-8")
        with patch.object(QMessageBox, "warning") as warning:
            QTimer.singleShot(0, lambda: self.login(self.app.activeModalWidget(), "second password"))
            self.desktop.make_active(other)
        warning.assert_called_once()
        self.assertIs(self.desktop.window, first)
        self.assertTrue(first.isVisible())
        self.assertEqual(self.controller().active_path, self.home)

    def test_new_launch_selects_last_active_and_allows_choosing_original_before_sign_in(self):
        path, _ = self.library.create("Another", "owner", "second password")
        self.modal(lambda: self.desktop.sign_in(path), lambda dialog: self.login(dialog, "second password"))
        self.close_window()
        self.desktop = self.controller()

        def choose_original(dialog):
            self.assertEqual(dialog.local_picker.currentData(), path)
            dialog.local_picker.setCurrentIndex(1)
            self.assertEqual(dialog.local_picker.currentData(), self.home)
            self.login(dialog)

        self.modal(lambda: self.desktop.sign_in(self.desktop.active_path), choose_original)
        self.assertEqual(self.desktop.window.workspace_path, self.home)
        self.assertEqual(self.controller().active_path, self.home)

    def test_explicit_launch_does_not_forget_selection_and_unreadable_account_store_can_be_skipped(self):
        path, _ = self.library.create("Another", "owner", "second password")
        self.modal(lambda: self.desktop.sign_in(path), lambda dialog: self.login(dialog, "second password"))
        self.close_window()
        self.desktop = self.controller(restore=False)
        self.modal(lambda: self.desktop.sign_in(self.desktop.active_path), self.login)
        self.assertEqual(self.desktop.window.workspace_path, self.home)
        self.assertEqual(self.controller().active_path, path)
        self.close_window()
        account_file(path).write_text("broken account store", encoding="utf-8")
        self.desktop = self.controller()

        def fallback(dialog):
            self.assertIn("unavailable", dialog.local_feedback.text())
            self.assertEqual(dialog.local_picker.currentData(), self.home)
            self.login(dialog)

        self.modal(lambda: self.desktop.sign_in(self.desktop.active_path), fallback)
        self.assertEqual(self.desktop.window.workspace_path, self.home)
        self.assertEqual(account_file(path).read_text(encoding="utf-8"), "broken account store")
