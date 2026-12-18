"""Exercise the native account controls with isolated accounts and preferences."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox

from flowpilot_desktop.core import WorkspaceError
from flowpilot_desktop.desktop_workspaces import DesktopWorkspaces, LocalServices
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

    def activate(self, account):
        with patch.object(NotificationService, "start"):
            self.desktop._activate(self.local.session(account), self.local)
        self.app.processEvents()
        return self.desktop.window

    def close_window(self):
        if self.desktop.window:
            self.desktop.window.close()
        self.desktop._resources.close()
        self.app.processEvents()

    def open_settings(self, control, interact):
        failures = []

        def check():
            dialog = self.app.activeModalWidget()
            try:
                self.assertIsInstance(dialog, ProfileDialog)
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
        window = self.activate(self.owner)
        self.vault.save(self.local.scope, "owner", "original password")
        self.vault.save("unrelated", "owner", "other password")

        def change(dialog):
            self.assertTrue(dialog.current.isHidden())
            dialog.email.setText("owner@example.com")
            self.assertTrue(dialog.current.isVisible())
            dialog.change_password.click()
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

    def test_password_rotated_from_child_refreshes_only_existing_linked_sign_ins(self):
        self.local.repository.read()
        path, account = self.desktop.library.create_for("Private", self.home, self.owner)
        other, _ = self.desktop.library.create("Other", "owner", "different password")
        self.vault.save(self.local.scope, "owner", "original password")
        independent = self.desktop._services(other)
        self.vault.save(independent.scope, "owner", "different password")
        local = self.desktop._services(path)
        with patch.object(NotificationService, "start"):
            self.desktop._activate(local.session(account), local)

        def change(dialog):
            dialog.change_password.click()
            dialog.current.setText("original password")
            dialog.password.setText("changed password")
            dialog.confirm.setText("changed password")
            self.submit(dialog)

        self.open_settings(self.desktop.window.profile_button, change)
        self.assertEqual(self.vault.load(self.local.scope), ("owner", "changed password"))
        self.assertIsNone(self.vault.load(local.scope))
        self.assertEqual(self.vault.load(independent.scope), ("owner", "different password"))
