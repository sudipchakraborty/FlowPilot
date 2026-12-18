import os
import smtplib
import socketserver
import tempfile
import threading
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from flowpilot_desktop.notifications import NotificationService, SmtpSettings
from flowpilot_desktop.notifications.pane import NotificationSettingsPane


class NotificationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "workspace.json"
        self.snapshot = {
            "workspace": {"name": "Engineering"},
            "statuses": [
                {"id": "todo", "name": "To do"},
                {"id": "working", "name": "In progress"},
                {"id": "blocked", "name": "Waiting on supplier"},
                {"id": "done", "name": "Done"},
            ],
            "members": [{"id": "employee", "email": "assignee@example.test"}],
            "items": [],
        }
        self.sent = []
        self.time = 10000.0
        self.today = date(2026, 12, 4)
        self.settings = SmtpSettings(
            host="relay.example.test", sender="flowpilot@example.test",
            overdue_enabled=True, reminder_recipient="planner@example.test",
            auto_issue_enabled=True, issue_recipient="support@example.test", issue_status_id="blocked",
        )
        self.service = self.create_service()
        self.service.save_settings(self.settings)

    def create_service(self, transport=None, path=None):
        return NotificationService(
            path or self.path, lambda: self.snapshot, transport=transport or self.record_message,
            clock=lambda: self.time, today=lambda: self.today,
        )

    def record_message(self, settings, notice):
        self.sent.append((settings, notice))

    def add_item(self, item_id, status="todo", due="2026-12-01", assignee=None, **fields):
        item = {
            "id": item_id, "statusId": status, "dueDate": due,
            "assigneeId": assignee, "key": f"FP-{item_id}", "title": f"Item {item_id}", **fields,
        }
        self.snapshot["items"].append(item)
        return item

    def test_due_dates_and_recipients_and_restart_deduplication(self):
        self.add_item("1", assignee="employee")
        self.add_item("2")
        self.add_item("3", status="done")
        self.add_item("4", due="2026-12-04")
        self.service.run_once()
        self.create_service().run_once()
        self.assertEqual([notice.recipient for _, notice in self.sent],
                         ["assignee@example.test", "planner@example.test"])
        self.assertTrue(all("Engineering" in notice.body for _, notice in self.sent))
        self.snapshot["items"][0]["dueDate"] = "2026-12-02"
        self.service.run_once()
        self.assertEqual(len(self.sent), 3)
        self.assertEqual(self.service.status().sent, 3)

    def test_issue_switch_and_issue_episode_deduplication(self):
        flagged = self.add_item("1", due=None, isIssue=True)
        blocked = self.add_item("2", status="blocked", due=None)
        self.service.save_settings(replace(self.settings, auto_issue_enabled=False))
        self.service.run_once()
        self.assertEqual(self.sent, [])
        self.service.save_settings(self.settings)
        self.service.run_once()
        self.create_service().run_once()
        self.assertEqual([notice.recipient for _, notice in self.sent], ["support@example.test"] * 2)
        flagged["isIssue"] = False
        blocked["statusId"] = "done"
        self.service.run_once()
        flagged["isIssue"] = True
        self.service.run_once()
        self.assertEqual(len(self.sent), 3)

    def test_invalid_assignee_email_uses_fallback_and_does_not_stop_scheduler(self):
        self.snapshot["members"][0]["email"] = "malformed@"
        self.add_item("1", assignee="employee")
        self.service.run_once()
        self.assertEqual([notice.recipient for _, notice in self.sent], ["planner@example.test"])

    def test_pending_reminder_retries_and_fixed_items_leave_queue(self):
        one = self.add_item("1")
        self.add_item("2")
        failures = []

        def unavailable(settings, notice):
            failures.append(notice)
            raise smtplib.SMTPConnectError(421, b"relay temporarily unavailable")

        self.create_service(unavailable).run_once()
        self.assertEqual(len(failures), 2)
        self.assertEqual(self.service.status().pending, 2)
        self.assertIn("421", self.service.status().last_error)
        one["statusId"] = "done"
        self.service.run_once()
        self.assertEqual(self.sent, [])
        self.assertEqual(self.service.status().pending, 1)
        self.time += 60
        self.service.run_once()
        self.assertEqual([notice.subject for _, notice in self.sent],
                         ["Overdue delivery: FP-2 Item 2"])
        self.assertEqual(self.service.status().pending, 0)

    def test_two_instances_cannot_send_the_same_pending_notice_concurrently(self):
        self.add_item("1")
        entered = threading.Event()
        release = threading.Event()
        results = []

        def blocked_send(settings, notice):
            entered.set()
            if release.wait(3):
                results.append(notice)

        worker = threading.Thread(target=self.create_service(blocked_send).run_once)
        worker.start()
        try:
            self.assertTrue(entered.wait(3))
            self.service.run_once()
        finally:
            release.set()
            worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(results), 1)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.service.status().sent, 1)

    def test_background_worker_checks_after_start_and_committed_change(self):
        checked = threading.Event()
        delivered = threading.Event()

        def read():
            snapshot = {**self.snapshot, "items": list(self.snapshot["items"])}
            checked.set()
            return snapshot

        def deliver(settings, notice):
            self.record_message(settings, notice)
            delivered.set()

        service = NotificationService(
            self.path, read, transport=deliver, today=lambda: self.today, interval_seconds=3600,
        )
        service.start()
        try:
            self.assertTrue(checked.wait(3))
            self.add_item("1")
            service.wake()
            self.assertTrue(delivered.wait(3))
        finally:
            service.stop()
            service._thread.join(3)
        self.assertFalse(service.status().running)
        self.assertEqual(service.status().sent, 1)

    def test_disabling_notifications_stops_more_messages_in_current_batch(self):
        self.add_item("1")
        self.add_item("2")

        def disable_after_delivery(settings, notice):
            self.record_message(settings, notice)
            self.service.save_settings(replace(self.settings, overdue_enabled=False))

        self.create_service(disable_after_delivery).run_once()
        self.assertEqual(len(self.sent), 1)
        self.service.run_once()
        self.assertEqual(self.service.status().pending, 0)

    def test_settings_are_scoped_to_workspace_and_validate_recipients(self):
        sibling = self.create_service(path=self.path.with_name("other-workspace.json"))
        self.assertFalse(sibling.settings().overdue_enabled)
        self.assertFalse(sibling.settings().auto_issue_enabled)
        self.assertEqual(self.service.settings(), self.settings)
        with self.assertRaises(ValueError):
            self.service.save_settings(replace(self.settings, issue_recipient="a@example.test\nCc: b@example.test"))
        with self.assertRaises(ValueError):
            self.service.save_settings(replace(self.settings, username="mailuser", security="plain"))
        with self.assertRaises(ValueError):
            self.service.save_settings(replace(self.settings, issue_recipient=""))

    def test_settings_pane_persists_checkbox_and_assigned_status(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication([])
        pane = NotificationSettingsPane(self.service, self.snapshot)
        self.addCleanup(pane.close)
        pane.send_issues.setChecked(False)
        pane.completed_status.setCurrentIndex(pane.completed_status.findData("done"))
        pane.save_button.click()
        app.processEvents()
        saved = self.service.settings()
        self.assertFalse(saved.auto_issue_enabled)
        self.assertEqual(saved.completed_status_id, "done")
        self.assertIn("0 pending", pane.queue_status.text())

    def test_plain_smtp_transfers_real_message_to_local_relay(self):
        received = []

        class Relay(socketserver.StreamRequestHandler):
            def handle(self):
                self.wfile.write(b"220 localhost test relay\r\n")
                for line in self.rfile:
                    verb = line.split(None, 1)[0].upper()
                    if verb == b"DATA":
                        self.wfile.write(b"354 Continue\r\n")
                        payload = []
                        for part in self.rfile:
                            if part == b".\r\n":
                                break
                            payload.append(part)
                        received.append(b"".join(payload))
                        self.wfile.write(b"250 Accepted\r\n")
                    elif verb == b"QUIT":
                        self.wfile.write(b"221 Closing\r\n")
                        return
                    else:
                        self.wfile.write(b"250 OK\r\n")

        with socketserver.TCPServer(("127.0.0.1", 0), Relay) as relay:
            worker = threading.Thread(target=relay.serve_forever)
            worker.start()
            try:
                self.add_item("1")
                settings = replace(self.settings, host="127.0.0.1", port=relay.server_address[1], security="plain")
                service = NotificationService(self.path, lambda: self.snapshot, today=lambda: self.today)
                service.save_settings(settings)
                service.run_once()
            finally:
                relay.shutdown()
                worker.join()
        self.assertEqual(len(received), 1)
        self.assertIn(b"To: planner@example.test", received[0])
        self.assertIn(b"Subject: Overdue delivery: FP-1 Item 1", received[0])
        self.assertIn(b"Message-ID: <flowpilot.", received[0])
        self.assertEqual(self.service.status().sent, 1)

    def test_starttls_reads_password_from_environment_without_persisting_it(self):
        self.add_item("1")
        service = NotificationService(self.path, lambda: self.snapshot, today=lambda: self.today)
        service.save_settings(replace(self.settings, username="mailuser"))
        with patch.dict(os.environ, {"FLOWPILOT_SMTP_PASSWORD": "smtp-local-password"}):
            with patch("flowpilot_desktop.notifications.smtp.smtplib.SMTP") as smtp:
                service.run_once()
        client = smtp.return_value
        client.starttls.assert_called_once()
        client.login.assert_called_once_with("mailuser", "smtp-local-password")
        client.send_message.assert_called_once()
        self.assertNotIn(b"smtp-local-password", service.path.read_bytes())


if __name__ == "__main__":
    unittest.main()
