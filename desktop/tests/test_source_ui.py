"""Source shortcuts check Git before opening the workspace and after the main window closes."""

import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from flowpilot_desktop import source_ui
from flowpilot_desktop.operation_progress import OperationProgress
from flowpilot_desktop.source_git import SourceSyncError


class SourceSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.session = source_ui.SourceSession(self.root, pull_only=False)
        self.progress = OperationProgress("Opening FlowPilot")
        self.addCleanup(self.progress.hide)
        self.sync = self.enterContext(patch.object(source_ui, "synchronize", return_value=False))

    def test_clean_start_and_final_check_after_qt_main_loop(self):
        def check(root, *, pull, notify):
            self.assertEqual(root, self.root)
            notify("Fetching source" if pull else "Checking final push")
            return False

        self.sync.side_effect = check
        self.assertTrue(self.session.open(self.progress))
        self.assertEqual(self.progress.stage.text(), "Fetching source")
        self.progress.hide()
        QTimer.singleShot(1, self.app.quit)
        self.app.exec()
        self.session.close()
        self.assertEqual([call.kwargs["pull"] for call in self.sync.call_args_list], [True, False])
        self.assertFalse(any(isinstance(widget, OperationProgress) and widget.isVisible()
                             for widget in self.app.topLevelWidgets()))

    def test_changed_checkout_relaunches_once_with_original_library_before_loading(self):
        self.sync.return_value = True
        arguments = ["--library", str(self.root / "home files" / "workspace.json")]
        with patch.object(sys, "argv", ["__main__.py", *arguments]), \
                patch.object(source_ui.subprocess, "Popen") as launch:
            self.assertFalse(self.session.open(self.progress))
            self.assertEqual(launch.call_args.args[0], [sys.executable, "-m", "flowpilot_desktop", *arguments])
            self.assertEqual(launch.call_args.kwargs["cwd"], self.root / "desktop")
            with patch.dict(os.environ, launch.call_args.kwargs["env"]):
                self.assertTrue(source_ui.SourceSession(self.root, pull_only=False).open(self.progress))
                self.sync.assert_called_once()

    def test_failed_checks_require_a_decision_and_support_retry(self):
        self.sync.side_effect = [SourceSyncError("Offline"), SourceSyncError("Offline"), False,
                                 SourceSyncError("Push failed")]
        with patch.object(self.session, "_decision", side_effect=["cancel", "retry", "continue"]) as choose:
            self.assertFalse(self.session.open(self.progress))
            self.assertTrue(self.session.open(self.progress))
            self.progress.hide()
            self.session.close()
        self.assertEqual(choose.call_count, 3)
        self.assertFalse(choose.call_args.kwargs["opening"])

    def test_default_startup_is_pull_only_even_on_close_and_offline(self):
        (self.root / ".git").mkdir()
        session = source_ui.SourceSession(self.root)
        with patch.object(source_ui, "check_at_startup", return_value=False) as check:
            self.assertTrue(session.open(self.progress))
            self.progress.hide()
            session.close()
        check.assert_called_once()
        self.sync.assert_not_called()

    def test_restart_failure_never_opens_the_workspace_with_mixed_modules(self):
        session = source_ui.SourceSession(self.root, pull_only=True)
        with patch.object(source_ui, "check_at_startup", return_value=True), \
                patch.object(source_ui.subprocess, "Popen", side_effect=OSError), \
                patch.object(source_ui.QMessageBox, "critical") as message:
            self.assertFalse(session.open(self.progress))
            message.assert_called_once()
        self.sync.assert_not_called()

    def test_concurrent_startup_stops_before_entering_the_workspace(self):
        session = source_ui.SourceSession(self.root)
        busy = source_ui.StartupConflict("Another launch is in progress.")
        with patch.object(source_ui, "check_at_startup", side_effect=busy), \
                patch.object(source_ui.QMessageBox, "warning") as warning:
            self.assertFalse(session.open(self.progress))
            self.assertIn("Another launch", warning.call_args.args[-1])
        self.sync.assert_not_called()
