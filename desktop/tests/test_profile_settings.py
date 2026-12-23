"""Exercise the native account controls with isolated accounts and preferences."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox

from flowpilot_desktop.core import WorkspaceError
from flowpilot_desktop.desktop_workspaces import DesktopWorkspaces, LocalServices
from flowpilot_desktop.dialogs import WorkspaceSettingsDialog
from flowpilot_desktop.notifications import NotificationService
from flowpilot_desktop.profile_controls import profile_png
from flowpilot_desktop.profile_dialog import ProfileDialog
from flowpilot_desktop.workspace_library import WorkspaceLibrary
from tests.test_core import seed_data


class _Vault:
    available = True

    def __init__(self):
        self.entries = {}

    def load(self, scope):
        return self.entries.get(scope)

    def save(self, scope, username, password):
        self.entries[scope] = username, password


class ProfileSettingsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.home = self.root / "desktop.json"
        self.seed = self.root / "seed.json"
        self.seed.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.local = LocalServices(self.home, self.seed)
        self.accounts = self.local.accounts
        self.owner = self.accounts.bootstrap("owner", "original password")
        self.vault = _Vault()
        self.desktop = DesktopWorkspaces(
            WorkspaceLibrary(self.home, self.seed), self.seed, remember=self.vault,
            settings_factory=lambda: QSettings(str(self.root / "prefs.ini"), QSettings.Format.IniFormat),
        )
        self.addCleanup(self.close_window)

    def activate(self, account, *, remembered=None):
        with patch.object(NotificationService, "start"):
            self.desktop._activate(self.local.session(account), self.local, remembered=remembered)
        self.app.processEvents()
        return self.desktop.window

    def test_private_password_prompt_verifies_login_without_exposing_any_profile(self):
        self.accounts.save_profile(self.owner, display_name="Private name", email="me@example.org",
                                   current_password="original password")
        dialog = ProfileDialog.for_login(self.accounts, "owner", "Workspace A")
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        self.assertIn("Workspace A", dialog.password_scope.text())
        self.assertFalse(dialog.change_password.isVisible())
        self.assertEqual({f.accessibleName() for f in dialog.findChildren(QLineEdit) if f.isVisible()},
                         {"Current password", "New password", "Confirm new password"})
        dialog.current.setText("incorrect password")
        dialog.password.setText("workspace password")
        dialog.confirm.setText("workspace password")
        self.submit(dialog, success=False)
        dialog.current.setText("original password")
        self.submit(dialog)
        self.assertFalse(dialog.current.text() or dialog.password.text() or dialog.confirm.text())
        updated = self.accounts.authenticate("owner", "workspace password")
        self.assertEqual((updated.display_name, updated.email), ("Private name", "me@example.org"))

    def close_window(self):
        if self.desktop.window:
            # The refresh after password rotation may still hold the temporary
            # account file on Windows. Drain both readers before removing it.
            window = self.desktop.window
            window._choices_timer.stop()
            window._sync_timer.stop()
            for _ in range(500):
                if not window._choices_job.running and not window._sync_job.running:
                    break
                QTest.qWait(10)
            self.assertFalse(window._choices_job.running or window._sync_job.running)
            window.close()
        self.desktop._resources.close()
        self.app.processEvents()

    def open_settings(self, control, interact, *, expected=ProfileDialog):
        failures = []

        def check():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, expected)
                interact(dialog)
            except Exception as error:
                failures.append(error)
            finally:
                if dialog is not None and dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(0, check)
        with patch.object(QMessageBox, "warning") as warning:
            QTest.mouseClick(control, Qt.LeftButton)
        warning.assert_not_called()
        if failures:
            raise failures[0]

    def submit(self, dialog, *, success=True):
        self.app.processEvents()
        self.assertTrue(dialog.save.isEnabled())
        QTest.mouseClick(dialog.save, Qt.LeftButton)
        for _ in range(500):
            # Qt queues the dialog's completion slot separately from the job's flag.
            if dialog.isEnabled():
                break
            QTest.qWait(10)
        self.assertFalse(dialog.job.running)
        self.assertEqual(bool(dialog.result()), success, dialog.feedback.text())

    def test_viewer_photo_preview_cancel_reopen_remove_and_collapsed_gear(self):
        self.accounts.save_account(self.owner, "reader", "viewer", "viewer password")
        window = self.activate(self.accounts.authenticate("reader", "viewer password"))
        original = self.home.read_bytes()
        gear, avatar = window.profile_button, window.avatar_button
        self.assertTrue(window.sidebar.isAncestorOf(gear))
        self.assertTrue(gear.isVisible() and avatar.isVisible())
        self.assertFalse(window.sidebar.settings_button.isVisible())
        self.assertLess(gear.geometry().right(), window.switch_button.geometry().left())
        self.assertGreater(avatar.geometry().left(), window.connection_badge.geometry().right())
        self.assertFalse(gear.icon().isNull())
        image = QImage(600, 340, QImage.Format.Format_RGB32)
        image.fill(QColor("#bb3322"))
        photo = self.root / "portrait.png"
        self.assertTrue(image.save(str(photo)))

        def edit(dialog):
            dialog.name.setText("Rita Patel")
            with patch("flowpilot_desktop.profile_dialog.QFileDialog.getOpenFileName", return_value=(str(photo), "")):
                dialog.choose.click()
            self.assertTrue(dialog.remove.isEnabled())

        self.open_settings(gear, edit)
        self.assertFalse(window.repository.account.avatar_png)
        self.open_settings(avatar, lambda dialog: (edit(dialog), self.submit(dialog)))
        photo.unlink()
        viewer = self.accounts.authenticate("reader", "viewer password")
        self.assertEqual(viewer.display_name, "Rita Patel")
        self.assertIn("Rita Patel", window.connection_badge.text())
        self.assertFalse(self.accounts.resolve(self.owner).avatar_png)
        saved = QImage.fromData(viewer.avatar_png)
        self.assertEqual((saved.width(), saved.height()), (256, 256))
        window = self.activate(viewer)
        avatar = window.avatar_button
        icon = avatar.icon().pixmap(32, 32).toImage()
        self.assertEqual(icon.pixelColor(16, 16).name(), "#bb3322")
        self.assertEqual(icon.pixelColor(0, 0).alpha(), 0)
        window.sidebar_toggle.click()
        self.app.processEvents()
        self.assertTrue(window.tools.isAncestorOf(window.profile_button))
        self.open_settings(window.profile_button, lambda dialog: (dialog.remove.click(), self.submit(dialog)))
        self.assertFalse(window.repository.account.avatar_png)
        self.assertEqual(original, self.home.read_bytes())

    def test_camera_preview_can_be_discarded_or_saved_with_the_same_crop_as_a_file(self):
        window = self.activate(self.owner)
        frame = QImage(640, 320, QImage.Format.Format_RGB32)
        frame.fill(QColor("blue"))
        with QPainter(frame) as painter:
            painter.fillRect(160, 0, 320, 320, QColor("#dd4411"))
        frame.setText("Author", "Private camera metadata")
        photo = self.root / "same-frame.png"
        self.assertTrue(frame.save(str(photo)))
        expected = QImage.fromData(profile_png(photo), "PNG")
        photo.unlink()

        def preview(dialog):
            self.assertTrue(dialog.camera.isVisible() and dialog.choose.isVisible())
            self.assertFalse(dialog.save.isEnabled())
            QTest.mouseClick(dialog.camera, Qt.LeftButton)
            self.assertTrue(dialog.remove.isEnabled() and dialog.save.isEnabled())
            image = dialog.preview.pixmap().toImage()
            self.assertEqual(image.pixelColor(image.rect().center()).name(), "#dd4411")
            self.assertFalse(window.repository.account.avatar_png)

        def save(dialog):
            preview(dialog)
            self.submit(dialog)

        with patch("flowpilot_desktop.profile_dialog.capture_photo", return_value=frame):
            self.open_settings(window.profile_button, preview)  # Close the profile without saving.
            self.assertFalse(window.repository.account.avatar_png)
            self.open_settings(window.avatar_button, save)
        fresh = self.accounts.authenticate("owner", "original password")
        saved = QImage.fromData(fresh.avatar_png, "PNG")
        self.assertEqual((saved.width(), saved.height()), (256, 256))
        self.assertEqual(saved.pixelColor(1, 128).name(), "#dd4411")
        self.assertEqual(saved.pixelColor(254, 128).name(), "#dd4411")
        self.assertEqual(saved.textKeys(), [])
        self.assertEqual(saved, expected)
        avatar = window.avatar_button.icon().pixmap(32, 32).toImage()
        self.assertEqual(avatar.pixelColor(avatar.rect().center()).name(), "#dd4411")

    def test_cancelled_or_unavailable_camera_keeps_the_pending_file_photo(self):
        window = self.activate(self.owner)
        photo = self.root / "file-photo.png"
        frame = QImage(80, 80, QImage.Format.Format_RGB32)
        frame.fill(QColor("#118833"))
        self.assertTrue(frame.save(str(photo)))

        def edit(dialog):
            with patch("flowpilot_desktop.profile_dialog.QFileDialog.getOpenFileName", return_value=(str(photo), "")):
                dialog.choose.click()
            preview = dialog.preview.pixmap().toImage()
            dialog.camera.click()
            self.assertFalse(dialog.feedback.isVisible())
            self.assertEqual(dialog.preview.pixmap().toImage(), preview)
            for _ in range(2):
                dialog.camera.click()
                self.assertTrue(dialog.feedback.isVisible() and dialog.feedback.text())
                self.assertEqual(dialog.preview.pixmap().toImage(), preview)
                self.assertTrue(dialog.choose.isEnabled())
            self.submit(dialog)

        with patch("flowpilot_desktop.profile_dialog.capture_photo",
                   side_effect=[None, RuntimeError("No camera"), QImage()]):
            self.open_settings(window.profile_button, edit)
        saved = QImage.fromData(window.repository.account.avatar_png, "PNG")
        self.assertEqual(saved.pixelColor(saved.rect().center()).name(), "#118833")

    def test_jpeg_is_centered_and_carries_no_source_metadata(self):
        photo = self.root / "portrait.jpg"
        image = QImage(90, 30, QImage.Format.Format_RGB32)
        image.fill(QColor("blue"))
        image.setText("Author", "Private photo owner")
        for x in range(30, 60):
            for y in range(30):
                image.setPixelColor(x, y, QColor("red"))
        self.assertTrue(image.save(str(photo), "JPEG", 100))
        picture = QImage.fromData(profile_png(photo), "PNG")
        self.assertEqual((picture.width(), picture.height()), (30, 30))
        self.assertEqual(picture.textKeys(), [])
        self.assertGreater(picture.pixelColor(2, 15).red(), 240)
        self.assertGreater(picture.pixelColor(27, 15).red(), 240)

    def test_current_password_confirmation_and_remembered_account(self):
        self.vault.save(self.local.scope, "owner", "original password")
        self.vault.save("unrelated", "owner", "other password")
        window = self.activate(self.owner, remembered=True)

        def change(dialog):
            self.assertTrue(dialog.current.isHidden())
            dialog.email.setText("owner@example.com")
            self.assertTrue(dialog.current.isVisible())
            dialog.change_password.click()
            self.assertTrue(dialog.password_scope.isVisible())
            self.assertIn("Example", dialog.password_scope.text())
            self.assertIn("only", dialog.password_scope.text().lower())
            self.assertEqual(dialog.password.echoMode(), QLineEdit.EchoMode.Password)
            dialog.password.setText("replacement password")
            dialog.current.setText("wrong password")
            dialog.confirm.setText("does not match")
            self.submit(dialog, success=False)
            self.assertIn("match", dialog.feedback.text())
            dialog.confirm.setText(dialog.password.text())
            self.submit(dialog, success=False)
            self.assertTrue(dialog.feedback.text())
            self.assertFalse(self.accounts.authenticate("owner", "original password").email)
            dialog.current.setText("original password")
            self.submit(dialog)
            self.assertFalse(dialog.password.text() or dialog.current.text() or dialog.confirm.text())

        self.open_settings(window.profile_button, change)
        self.assertEqual(window.repository.account.email, "owner@example.com")
        with self.assertRaises(WorkspaceError):
            self.accounts.authenticate("owner", "original password")
        self.accounts.authenticate("owner", "replacement password")
        self.assertEqual(self.vault.load(self.local.scope), ("owner", "replacement password"))
        self.assertEqual(self.vault.load("unrelated"), ("owner", "other password"))

    def test_bad_photo_and_different_remembered_username(self):
        window = self.activate(self.owner)
        self.vault.save(self.local.scope, "another", "different password")

        def change(dialog):
            with patch("flowpilot_desktop.profile_dialog.QFileDialog.getOpenFileName", return_value=(str(self.seed), "")):
                dialog.choose.click()
            self.assertTrue(dialog.feedback.text())
            self.assertFalse(dialog.remove.isEnabled())
            dialog.change_password.click()
            dialog.current.setText("original password")
            dialog.password.setText("changed password")
            dialog.confirm.setText("changed password")
            self.submit(dialog)

        self.open_settings(window.avatar_button, change)
        self.assertEqual(self.vault.load(self.local.scope), ("another", "different password"))

    def test_workspace_settings_opens_password_fields_for_the_saved_workspace(self):
        window = self.activate(self.owner)

        def inspect(profile):
            self.assertTrue(profile.change_password.isChecked())
            self.assertTrue(profile.current.isVisible())
            self.assertIs(profile.focusWidget(), profile.current)
            self.assertIn("Example", profile.password_scope.text())
            self.assertNotIn("Pending rename", profile.password_scope.text())

        def change(profile):
            inspect(profile)
            profile.current.setText("original password")
            profile.password.setText("replacement password")
            profile.confirm.setText(profile.password.text())
            self.submit(profile)

        def settings(dialog):
            self.assertTrue(dialog.change_password.isVisible())
            self.assertEqual(dialog.change_password.text(), "Change password…")
            dialog.name.setText("Pending rename")
            self.open_settings(dialog.change_password, inspect)
            self.assertTrue(dialog.isVisible())
            self.assertEqual(dialog.name.text(), "Pending rename")
            dialog.name.setText("Example")
            self.open_settings(dialog.change_password, change)
            self.assertFalse(dialog.isVisible())

        self.open_settings(window.sidebar.settings_button, settings, expected=WorkspaceSettingsDialog)
        self.assertEqual(window.snapshot["workspace"]["name"], "Example")
        self.accounts.authenticate("owner", "replacement password")

    def test_changing_a_linked_password_hides_other_workspaces_and_drops_library_access(self):
        self.local.repository.read()
        path, account = self.desktop.library.create_for("Private", self.home, self.owner)
        other, _ = self.desktop.library.create("Other", "owner", "different password")
        self.vault.save(self.local.scope, "owner", "original password")
        independent = self.desktop._services(other)
        self.vault.save(independent.scope, "owner", "different password")
        local = self.desktop._services(path)
        with patch.object(NotificationService, "start"):
            self.desktop._activate(local.session(account), local)
        window = self.desktop.window
        picker = window.sidebar.workspace_list
        self.assertEqual(picker.count(), 2)
        self.assertTrue(window.workspace_menu.superuser_action.isEnabled())

        # Simulate a slow poll that read the grants just before the password changed.
        old_choices = self.desktop.workspace_choices()
        release, finished = Event(), Event()
        self.addCleanup(release.set)

        def delayed_choices():
            release.wait(5)
            finished.set()
            return old_choices

        window._choices_job.start(delayed_choices)

        def change(dialog):
            dialog.change_password.click()
            self.assertIn("Private", dialog.password_scope.text())
            dialog.current.setText("original password")
            dialog.password.setText("changed password")
            dialog.confirm.setText("changed password")
            self.submit(dialog)

        self.open_settings(window.profile_button, change)
        self.assertEqual(picker.count(), 1)
        self.assertEqual(picker.currentItem().text(), "Private")
        self.assertIsNone(window.workspace_menu.superuser_action)
        self.assertIsNone(window._superuser)
        self.assertIsNone(window._owner_mail_settings)
        release.set()
        self.assertTrue(finished.wait(2))
        QTest.qWait(50)
        self.assertEqual(picker.count(), 1)
        self.assertFalse(window._session_invalid)
        menu = window.workspace_menu._active_menu
        menu.aboutToShow.emit()
        self.assertEqual([item.text() for item in menu.actions()], ["Private"])
        self.assertEqual(self.vault.load(self.local.scope), ("owner", "original password"))
        self.assertIsNone(self.vault.load(local.scope))
        self.assertEqual(self.vault.load(independent.scope), ("owner", "different password"))

    def test_changing_the_original_password_keeps_its_superuser_and_the_child_login(self):
        self.local.repository.read()
        path, _ = self.desktop.library.create_for("Private", self.home, self.owner)
        child = self.desktop._services(path)
        local = self.desktop._services(self.home)
        self.vault.save(child.scope, "owner", "original password")
        self.vault.save(local.scope, "owner", "original password")
        with patch.object(NotificationService, "start"):
            self.desktop._activate(local.session(self.owner), local, remembered=True)
        window = self.desktop.window

        def change(dialog):
            dialog.change_password.click()
            dialog.current.setText("original password")
            dialog.password.setText("replacement password")
            dialog.confirm.setText("replacement password")
            self.submit(dialog)

        self.open_settings(window.avatar_button, change)
        picker = window.sidebar.workspace_list
        self.assertEqual(picker.count(), 1)
        self.assertEqual(picker.currentItem().text(), "Example")
        self.assertTrue(window.workspace_menu.superuser_action.isEnabled())
        self.assertEqual(self.vault.load(local.scope), ("owner", "replacement password"))
        self.assertEqual(self.vault.load(child.scope), ("owner", "original password"))
        child.accounts.authenticate("owner", "original password")
