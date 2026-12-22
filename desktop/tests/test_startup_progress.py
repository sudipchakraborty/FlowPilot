"""Exercise startup progress against a disposable desktop workspace."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from PySide6.QtCore import QSettings, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QProgressBar

from flowpilot_desktop import __main__
from flowpilot_desktop.collaboration.workspace import LocalWorkspace
from flowpilot_desktop.connections import SignInDialog
from flowpilot_desktop.desktop_workspaces import DesktopWorkspaces
from flowpilot_desktop.notifications import NotificationService
from flowpilot_desktop.operation_progress import OperationProgress
from flowpilot_desktop.startup_session import local_scope
from flowpilot_desktop.workspace_library import WorkspaceLibrary
from tests.test_core import seed_data
from tests.test_sign_in_options import _MemoryStore


class StartupProgressTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.home = root / "home.json"
        self.home.write_text(json.dumps(seed_data()), encoding="utf-8")
        library = WorkspaceLibrary(self.home, self.home)
        library.accounts(self.home).bootstrap("owner", "example password")
        self.vault = _MemoryStore()
        self.desktop = DesktopWorkspaces(
            library, self.home, remember=self.vault,
            settings_factory=lambda: QSettings(str(root / "prefs.ini"), QSettings.Format.IniFormat),
        )
        self.addCleanup(self.close_workspace)

    def close_workspace(self):
        if self.desktop.window is not None:
            self.desktop.window.close()
        self.desktop._resources.close()
        self.app.processEvents()

    def test_progress_appears_before_library_lookup_and_hides_on_error(self):
        observations = []
        self.addCleanup(self.app.setApplicationName, self.app.applicationName())
        self.addCleanup(self.app.setOrganizationName, self.app.organizationName())
        self.addCleanup(self.app.setWindowIcon, self.app.windowIcon())

        def observe():
            observations.append(any(isinstance(widget, QProgressBar) and widget.isVisible()
                                    for widget in self.app.allWidgets()))

        QTimer.singleShot(0, observe)
        with patch("PySide6.QtWidgets.QApplication", return_value=self.app), \
                patch.object(__main__, "workspace_paths", side_effect=OSError("Cannot open workspace")), \
                patch.object(QMessageBox, "critical", lambda *_: observe()):
            self.assertEqual(__main__.main([]), 1)
        self.assertEqual(observations, [True, False])

    def test_saved_session_and_workspace_read_keep_qt_responsive(self):
        self.vault.save(local_scope(self.home), "owner", "example password")
        opening = OperationProgress("Opening FlowPilot")
        self.addCleanup(opening.hide)
        stages = []
        release = Event()

        def observe():
            if opening.isVisible():
                stages.append(opening.stage.text())
                release.set()

        def wait_for_paint(operation, *args):
            release.clear()
            if not release.wait(2):
                raise AssertionError("The progress window cannot process events during startup.")
            return operation(*args)

        load, read = self.vault.load, LocalWorkspace.read
        timer = QTimer()
        timer.timeout.connect(observe)
        timer.start(5)
        self.addCleanup(timer.stop)
        with patch.object(self.vault, "load", lambda scope: wait_for_paint(load, scope)), \
                patch.object(LocalWorkspace, "read", lambda ws: wait_for_paint(read, ws)), \
                patch.object(NotificationService, "start"):
            self.assertTrue(self.desktop.startup(opening))
        self.assertFalse(opening.isVisible())
        self.assertTrue(self.desktop.window.isVisible())
        self.assertEqual(self.desktop.window.snapshot["workspace"]["name"], "Example")
        self.assertIn("sign-in", stages[0].lower())
        self.assertIn("workspace", stages[-1].lower())

    def test_sign_in_fallback_dismisses_progress_before_prompt(self):
        opening = OperationProgress("Opening FlowPilot")
        self.addCleanup(opening.hide)
        opening.set_stage("Starting…")
        visible = []

        def inspect(dialog):
            visible.append(opening.isVisible())
            return 0

        with patch.object(SignInDialog, "exec", inspect):
            self.assertFalse(self.desktop.startup(opening))
        self.assertEqual(visible, [False])
        self.assertFalse(opening.isVisible())

    def test_login_with_multiple_workspaces_keeps_the_form_responsive(self):
        other, _ = self.desktop.library.create("Other", "owner", "other password")
        observed = []
        painted = Event()
        authenticate = self.desktop.library.authenticate

        def delayed(*args, **kwargs):
            observed.append(painted.wait(1))
            return authenticate(*args, **kwargs)

        def submit(dialog):
            dialog.local_user.setText("owner")
            dialog.local_password.setText("other password")
            QTimer.singleShot(10, painted.set)
            dialog.local_open.click()
            return dialog.result()

        with patch.object(SignInDialog, "exec", submit), patch.object(NotificationService, "start"), \
                patch.object(self.desktop.library, "authenticate", delayed):
            self.assertTrue(self.desktop.startup())
        self.assertEqual(observed, [True])
        self.assertEqual(self.desktop.window.workspace_path, other)

    def test_closed_login_discards_late_credentials_and_leaves_the_vault_empty(self):
        self.desktop.library.create("Other", "owner", "other password")
        closed = Event()
        authenticate = self.desktop.library.authenticate

        def delayed(*args, **kwargs):
            if not closed.wait(2):
                raise AssertionError("Sign-in blocked the close event.")
            return authenticate(*args, **kwargs)

        def submit(dialog):
            dialog.show()
            dialog.local_user.setText("owner")
            dialog.local_password.setText("other password")
            dialog.local_memory.choice.setChecked(True)
            QTimer.singleShot(0, dialog.reject)
            QTimer.singleShot(10, closed.set)
            dialog.local_open.click()
            return dialog.result()

        with patch.object(SignInDialog, "exec", submit), patch.object(NotificationService, "start"), \
                patch.object(self.desktop.library, "authenticate", delayed):
            self.assertFalse(self.desktop.startup())
        self.assertIsNone(self.desktop.window)
        self.assertFalse(self.vault.records)

    def test_progress_survives_escape_and_resets_after_hiding(self):
        warning = "Sync is taking longer than usual. Keep this computer on until FlowPilot closes."
        opening = OperationProgress("Closing FlowPilot", slow_message=warning)
        self.addCleanup(opening.hide)
        with patch("flowpilot_desktop.operation_progress.monotonic", return_value=0) as clock:
            opening.set_stage("Comparing project versions…")
            self.app.processEvents()
            bar = opening.findChild(QProgressBar)
            self.assertTrue(bar.isVisible())
            self.assertEqual((bar.minimum(), bar.maximum()), (0, 0))
            QTest.keyClick(opening, Qt.Key.Key_Escape)
            self.assertTrue(opening.isVisible())
            clock.return_value = 6
            opening.findChild(QTimer).timeout.emit()
            self.app.processEvents()
            label = next(widget for widget in opening.findChildren(QLabel) if widget.text() == warning)
            self.assertTrue(label.isVisible())
            self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
            opening.set_stage("Uploading project…")
            self.assertTrue(label.isVisible())
            self.assertEqual(opening.stage.text(), "Uploading project…")
            opening.hide()
            opening.set_stage("Resuming…")
            self.assertFalse(label.isVisible())
