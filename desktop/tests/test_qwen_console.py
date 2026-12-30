"""! Exercise real console controls and the repository with an injected inference adapter."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from time import monotonic
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from flowpilot_desktop.app import WorkspaceWindow
from flowpilot_desktop.collaboration.accounts import Account
from flowpilot_desktop.core import JsonWorkspaceRepository, WorkspaceError
from flowpilot_desktop.offline.qwen_runtime import QwenRuntime
from tests.test_core import seed_data


class QwenConsoleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.path = folder / "workspace.json"
        self.path.write_text(json.dumps(seed_data()), encoding="utf-8")
        self.repo = JsonWorkspaceRepository(self.path, None)
        self.runtime = Mock()
        self.runtime.available.return_value = True
        self.runtime.complete.return_value = {"action": "create_project", "target": "", "value": "River Bridge"}
        with patch("flowpilot_desktop.offline.widget.QwenRuntime.configured", return_value=self.runtime):
            self.window = WorkspaceWindow(self.repo)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.close)
        self.window.show()
        self.app.processEvents()
        self.window.tools.console_button.click()
        self.panel = self.window.tools.console
        self.request = "Create a project called River Bridge"

    def submit(self, text, *, wait=True):
        self.panel.entry.setText(text)
        QTest.keyClick(self.panel.entry, Qt.Key.Key_Return)
        if wait:
            self.wait_for_reply()

    def wait_for_reply(self):
        deadline = monotonic() + (55 if isinstance(self.panel.runtime, QwenRuntime) else 3)
        def waiting():
            return self.panel.job.running or (self.panel.entry.isReadOnly() and self.panel.apply.isHidden())
        while waiting() and monotonic() < deadline:
            QTest.qWait(10)
        self.app.processEvents()
        self.assertFalse(waiting())

    def test_preview_saves_once_and_leaves_context_out_of_the_prompt(self):
        self.submit(self.request)
        system, request, schema = self.runtime.complete.call_args.args
        self.assertEqual(request, self.request)
        self.assertNotIn("Avery Park", system)
        self.assertNotIn("Avery Park", json.dumps(schema))
        self.assertTrue(self.panel.apply.isVisible())
        self.assertEqual(self.repo.read()["revision"], 0)
        QTest.keyClick(self.panel.entry, Qt.Key.Key_Return)
        self.runtime.complete.assert_called_once()
        self.panel.apply.click()
        self.panel.apply.click()
        saved = self.repo.read()
        self.assertEqual(saved["revision"], 1)
        self.assertEqual(saved["items"][-1]["title"], "River Bridge")
        self.assertIn(saved["items"][-1]["key"], self.panel.output.toPlainText())

    def test_auto_keeps_typed_commands_and_exact_mode_rejects_prose(self):
        self.submit('create project "Exact"')
        self.submit("rename FP-999 Missing")
        self.assertIn("existing item key", self.panel.output.toPlainText())
        self.panel.mode.setCurrentIndex(self.panel.mode.findData("exact"))
        self.submit(self.request)
        self.assertEqual(self.repo.read()["revision"], 1)
        self.runtime.complete.assert_not_called()

    def test_forced_qwen_requires_review_even_for_exact_syntax(self):
        self.panel.mode.setCurrentIndex(self.panel.mode.findData("qwen"))
        self.submit('create project "River Bridge"')
        self.panel.cancel.click()
        self.assertFalse(self.panel.apply.isVisible())
        self.assertEqual(self.repo.read()["revision"], 0)

    def test_short_window_restores_summary_and_drops_proposal_when_console_collapses(self):
        self.window.resize(820, 560)
        self.window.open_project("second")
        self.submit(self.request)
        self.assertTrue(self.window.summary.isHidden())
        self.window.tools.toggle(0)
        self.assertFalse(self.window.summary.isHidden())
        self.window.tools.toggle(0)
        self.assertTrue(self.panel.apply.isHidden())
        self.assertTrue(self.panel.send.isEnabled())
        self.assertEqual(self.repo.read()["revision"], 0)

    def test_cancel_during_inference_ignores_late_result_and_unlocks_console(self):
        release = Event()
        thread_ids = []

        def delayed(*args):
            thread_ids.append(get_ident())
            release.wait(2)
            return {"action": "open", "target": "FP-2", "value": ""}

        self.runtime.complete.side_effect = delayed
        self.submit("Open project FP-2", wait=False)
        self.assertTrue(self.panel.cancel.isVisible())
        self.panel.cancel.click()
        release.set()
        self.wait_for_reply()
        self.assertNotEqual(thread_ids, [get_ident()])
        self.assertIsNone(self.window.project_id)
        self.assertTrue(self.panel.send.isVisible())

    def test_changed_revision_and_changed_project_prevent_approval(self):
        self.submit(self.request)
        self.window.open_project("second")
        self.panel.apply.click()
        self.assertIn("project changed", self.panel.output.toPlainText())
        self.submit(self.request)
        self.window._run_command('rename FP-1 "New title"')
        self.panel.apply.click()
        self.assertEqual(self.repo.read()["revision"], 1)
        self.assertEqual(len(self.repo.read()["items"]), 5)

    def test_permission_downgrade_expiration_and_delete_confirmation(self):
        self.submit(self.request)
        self.window._signed_account = Account("member", "viewer")
        self.panel.apply.click()
        self.assertIn("Viewer access", self.panel.output.toPlainText())
        self.submit(self.request)
        self.assertFalse(self.panel.apply.isVisible())
        self.window._signed_account = None
        self.runtime.complete.return_value = {"action": "delete", "target": "FP-5", "value": ""}
        self.submit("Please delete FP-5")
        with patch("flowpilot_desktop.app.confirmed_delete", return_value=None) as confirm:
            self.panel.apply.click()
            confirm.assert_called_once_with(self.window, self.window.snapshot, "peer")
        self.submit("Please delete FP-5")
        self.window._end_revoked_session(WorkspaceError("Expired", status=401))
        self.assertTrue(self.panel.apply.isHidden())
        self.assertEqual(self.repo.read()["revision"], 0)

    def test_bad_output_and_runtime_failure_allow_retry(self):
        self.runtime.complete.side_effect = [{"action": "shell"}, ValueError("Model missing")]
        self.submit(self.request)
        self.assertFalse(self.panel.apply.isVisible())
        self.submit(self.request)
        self.assertIn("Model missing", self.panel.output.toPlainText())
        self.assertEqual(self.panel.entry.text(), self.request)
        self.assertEqual(self.repo.read()["revision"], 0)

    @unittest.skipUnless(os.environ.get("FLOWPILOT_TEST_QWEN") == "1", "Opt in to local CPU model inference")
    def test_installed_model_creates_project_and_task_in_temporary_workspace(self):
        self.panel.runtime = QwenRuntime.configured()
        self.assertTrue(self.panel.runtime.available())
        for revision, request in enumerate(("Please create a project called River Bridge",
                                            "Add a task called Review drawings under River Bridge")):
            self.submit(request)
            self.assertTrue(self.panel.apply.isVisible(), self.panel.output.toPlainText())
            self.assertEqual(self.repo.read()["revision"], revision)
            self.panel.apply.click()
        saved = JsonWorkspaceRepository(self.path, None).read()
        project, task = saved["items"][-2:]
        self.assertEqual((project["kind"], project["title"]), ("project", "River Bridge"))
        self.assertEqual((task["kind"], task["title"], task["parentId"]), ("task", "Review drawings", project["id"]))
