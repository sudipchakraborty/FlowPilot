"""Scheduled notifications and a durable outbox scoped to one workspace."""

import json
import logging
import smtplib
import sqlite3
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import date
from functools import partial
from pathlib import Path
from uuid import uuid4

from .credentials import SmtpCredentials
from .settings import SmtpSettings, mailbox
from .smtp import Notice, send_email


_COMPLETED_NAMES = {"done", "complete", "completed", "closed", "resolved", "cancelled", "canceled"}
_ISSUE_NAMES = {"blocked", "issue", "issues", "at risk"}
_CLAIM_SECONDS = 300
_MAX_BATCH = 25
_LOGGER = logging.getLogger(__name__)
_SCHEMA = """
    CREATE TABLE IF NOT EXISTS settings (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        data TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS issues (
        item_id TEXT PRIMARY KEY,
        episode INTEGER NOT NULL,
        active INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS outbox (
        key TEXT PRIMARY KEY,
        recipient TEXT NOT NULL,
        subject TEXT NOT NULL,
        body TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0,
        next_attempt REAL NOT NULL DEFAULT 0,
        claim TEXT,
        claim_until REAL NOT NULL DEFAULT 0,
        sent_at REAL,
        last_error TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX IF NOT EXISTS outbox_delivery ON outbox (sent_at, next_attempt, claim_until);
"""


@dataclass(frozen=True, slots=True)
class DeliveryStatus:
    """! Queue status for the workspace settings panel."""

    pending: int
    sent: int
    last_error: str
    running: bool


def _safe_subject(text: str) -> str:
    return _safe_text(" ".join(text.split())[:250])


def _safe_text(text: str) -> str:
    return text.encode("utf-8", errors="replace").decode("utf-8")


def _completed(item: dict, settings: SmtpSettings, names: dict) -> bool:
    status = item["statusId"]
    return status == settings.completed_status_id or names.get(status, "") in _COMPLETED_NAMES


def _issue(item: dict, settings: SmtpSettings, names: dict) -> bool:
    if item.get("isIssue") is True:
        return True
    status = item["statusId"]
    if settings.issue_status_id:
        return status == settings.issue_status_id
    return names.get(status, "") in _ISSUE_NAMES


def _message_body(snapshot: dict, item: dict, status_name: str, detail: str) -> str:
    body = (
        f"Workspace: {snapshot['workspace']['name']}\n"
        f"Work item: {item['key']} {item['title']}\n"
        f"Status: {status_name}\n"
        f"{detail}\n"
    )
    description = item.get("description", "").strip()
    return _safe_text(f"{body}\n{description}\n" if description else body)


def _error_message(error: Exception) -> str:
    if isinstance(error, smtplib.SMTPResponseException):
        return f"The SMTP relay returned {error.smtp_code} ({type(error).__name__})."
    if isinstance(error, smtplib.SMTPException):
        return f"The SMTP transaction failed ({type(error).__name__})."
    return f"The SMTP connection failed ({type(error).__name__})."


class NotificationService:
    """! Check one authoritative workspace and deliver its email queue.

    @param workspace_path Workspace JSON path. Settings and the outbox reside beside it.
    @param read_snapshot Callable returning the latest committed workspace snapshot.
    @param transport Optional delivery adapter taking SMTP settings and a notice.
    @param vault Optional local credential adapter for the host's SMTP password.
    @param clock UTC epoch clock used for retry and claim times.
    @param today Host calendar date used to evaluate delivery deadlines.
    @param interval_seconds Background scan interval when no changes wake the worker.
    """

    def __init__(self, workspace_path: str | Path, read_snapshot: Callable[[], dict], *,
                 transport=None, vault=None, clock=time.time, today=date.today, interval_seconds=60):
        workspace_path = Path(workspace_path).resolve()
        self.path = workspace_path.with_name(f"{workspace_path.name}.notifications.sqlite3")
        self._read_snapshot = read_snapshot
        self.credentials = SmtpCredentials(workspace_path, vault=vault)
        self._transport = transport or partial(send_email, credentials=self.credentials)
        self._clock = clock
        self._today = today
        self._interval_seconds = interval_seconds
        self._lifecycle = threading.Lock()
        self._thread = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._scan_error = ""

    @contextmanager
    def _connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        try:
            connection.executescript(_SCHEMA)
            with connection:
                yield connection
        finally:
            connection.close()

    def settings(self) -> SmtpSettings:
        """! Read this workspace's SMTP setup and delivery options."""
        with self._connect() as connection:
            return self._read_settings(connection)

    @staticmethod
    def _read_settings(connection) -> SmtpSettings:
        row = connection.execute("SELECT data FROM settings WHERE id = 1").fetchone()
        if row is None:
            return SmtpSettings()
        try:
            return SmtpSettings(**json.loads(row["data"])).validated()
        except TypeError as error:
            raise ValueError("The saved notification configuration has an invalid format.") from error

    def save_settings(self, settings: SmtpSettings, *, password="", forget_password=False) -> None:
        """! Save nonsecret settings in SQLite and a separate optional relay login in the vault."""
        settings = settings.validated()
        document = json.dumps(asdict(settings))
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO settings VALUES (1, ?) ON CONFLICT(id) DO UPDATE SET data = excluded.data",
                (document,),
            )
            # Make a changed relay or recipient take effect on the next attempt.
            connection.execute("UPDATE outbox SET next_attempt = 0 WHERE sent_at IS NULL")
            # Hold the workspace write lock during vault changes. Roll both back on failure.
            with self.credentials.updating(settings, password, forget_password):
                connection.commit()
        self.wake()

    def status(self) -> DeliveryStatus:
        """! Read historical sent count, pending count, and recent delivery error."""
        with self._connect() as connection:
            counts = connection.execute(
                "SELECT COUNT(*) - COUNT(sent_at) AS pending, COUNT(sent_at) AS sent FROM outbox"
            ).fetchone()
            recent = connection.execute(
                "SELECT last_error FROM outbox WHERE sent_at IS NULL AND last_error <> '' "
                "ORDER BY next_attempt DESC LIMIT 1"
            ).fetchone()
        running = self._thread is not None and self._thread.is_alive() and not self._stop.is_set()
        return DeliveryStatus(counts["pending"], counts["sent"],
                              self._scan_error or (recent["last_error"] if recent else ""), running)

    def start(self) -> None:
        """! Start checking and sending in a daemon thread without blocking the UI."""
        with self._lifecycle:
            if self._thread is not None and self._thread.is_alive() and not self._stop.is_set():
                return
            self._stop = threading.Event()
            self._wake = threading.Event()
            self._thread = threading.Thread(
                target=self._run, args=(self._stop, self._wake), name="FlowPilot email", daemon=True,
            )
            self._thread.start()

    def stop(self) -> None:
        """! Stop scheduling new deliveries and wake the idle background worker."""
        with self._lifecycle:
            self._stop.set()
            self._wake.set()

    def wake(self) -> None:
        """! Request a prompt scan after an authoritative workspace or settings change."""
        self._wake.set()

    def _run(self, stop, wake):
        while not stop.is_set():
            wake.clear()
            try:
                self.run_once(stop=stop)
                self._scan_error = ""
            except Exception as error:
                self._scan_error = f"The notification queue could not be checked ({type(error).__name__})."
                _LOGGER.exception("Notification scan failed")
            if not stop.is_set():
                wake.wait(self._interval_seconds)

    def run_once(self, *, stop=None) -> None:
        """! Refresh the queue from committed items and process a bounded delivery batch."""
        snapshot = self._read_snapshot()
        settings = self._refresh_queue(snapshot)
        if not settings.configured or (settings.username and not self.credentials.password(settings)):
            return
        for _ in range(_MAX_BATCH):
            if stop is not None and stop.is_set():
                return
            delivery = self._claim(settings)
            if delivery is None:
                return
            notice, claim, attempts = delivery
            error = ""
            try:
                self._transport(settings, notice)
            except (OSError, smtplib.SMTPException) as caught:
                error = _error_message(caught)
            self._complete(notice.key, claim, attempts, error)

    def _refresh_queue(self, snapshot: dict) -> SmtpSettings:
        names = {status["id"]: status["name"].strip().casefold() for status in snapshot["statuses"]}
        labels = {status["id"]: status["name"] for status in snapshot["statuses"]}
        recipients = {member["id"]: mailbox(member.get("email", "")) for member in snapshot["members"]}
        today = self._today().isoformat()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            settings = self._read_settings(connection)
            overdue = []
            issues = []
            for item in snapshot["items"]:
                if _completed(item, settings, names):
                    continue
                if _issue(item, settings, names):
                    issues.append(item)
                due = item.get("dueDate")
                recipient = recipients.get(item.get("assigneeId")) or settings.reminder_recipient
                if settings.overdue_enabled and due and due < today and recipient:
                    overdue.append((item, due, recipient))
            episodes = self._issue_episodes(connection, issues)
            notices = []
            for item, due, recipient in overdue:
                key = json.dumps(["overdue", item["id"], due])
                subject = _safe_subject(f"Overdue delivery: {item['key']} {item['title']}")
                body = _message_body(snapshot, item, labels[item["statusId"]], f"Delivery due date: {due}")
                notices.append(Notice(key, recipient, subject, body))
            if settings.auto_issue_enabled:
                for item in issues:
                    key = json.dumps(["issue", item["id"], episodes[item["id"]]])
                    subject = _safe_subject(f"Issue reported: {item['key']} {item['title']}")
                    body = _message_body(snapshot, item, labels[item["statusId"]], "This work item requires attention.")
                    notices.append(Notice(key, settings.issue_recipient, subject, body))
            self._update_pending(connection, notices)
        return settings

    @staticmethod
    def _issue_episodes(connection, issues: list[dict]) -> dict[str, int]:
        previous = {row["item_id"]: row for row in connection.execute("SELECT * FROM issues")}
        current = {}
        current_keys = set()
        for item in issues:
            item_id = item["id"]
            item_key = json.dumps(item_id)
            current_keys.add(item_key)
            row = previous.get(item_key)
            episode = row["episode"] + (not row["active"]) if row else 1
            current[item_id] = episode
            if row is None or not row["active"]:
                connection.execute(
                    "INSERT INTO issues VALUES (?, ?, 1) ON CONFLICT(item_id) "
                    "DO UPDATE SET episode = excluded.episode, active = 1",
                    (item_key, episode),
                )
        connection.executemany(
            "UPDATE issues SET active = 0 WHERE item_id = ?",
            ((item_key,) for item_key, row in previous.items() if row["active"] and item_key not in current_keys),
        )
        return current

    def _update_pending(self, connection, notices: list[Notice]) -> None:
        active_keys = {notice.key for notice in notices}
        now = self._clock()
        stale = [(row["key"],) for row in connection.execute(
            "SELECT key FROM outbox WHERE sent_at IS NULL AND claim_until <= ?", (now,),
        ) if row["key"] not in active_keys]
        connection.executemany("DELETE FROM outbox WHERE key = ?", stale)
        connection.executemany(
            "INSERT INTO outbox (key, recipient, subject, body) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET recipient = excluded.recipient, subject = excluded.subject, "
            "body = excluded.body WHERE sent_at IS NULL AND claim_until <= ?",
            ((notice.key, notice.recipient, notice.subject, notice.body, now) for notice in notices),
        )

    def _claim(self, settings: SmtpSettings) -> tuple[Notice, str, int] | None:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if settings != self._read_settings(connection):
                return None
            now = self._clock()
            record = connection.execute(
                "SELECT * FROM outbox WHERE sent_at IS NULL AND next_attempt <= ? AND claim_until <= ? "
                "ORDER BY next_attempt, rowid LIMIT 1", (now, now),
            ).fetchone()
            if record is None:
                return None
            claim = uuid4().hex
            connection.execute(
                "UPDATE outbox SET claim = ?, claim_until = ? WHERE key = ?",
                (claim, now + _CLAIM_SECONDS, record["key"]),
            )
            notice = Notice(record["key"], record["recipient"], record["subject"], record["body"])
            return notice, claim, record["attempts"]

    def _complete(self, key: str, claim: str, attempts: int, error: str) -> None:
        with self._connect() as connection:
            now = self._clock()
            if error:
                delay = min(3600, 60 * 2 ** min(attempts, 6))
                connection.execute(
                    "UPDATE outbox SET attempts = attempts + 1, next_attempt = ?, last_error = ?, "
                    "claim = NULL, claim_until = 0 WHERE key = ? AND claim = ?",
                    (now + delay, error, key, claim),
                )
            else:
                connection.execute(
                    "UPDATE outbox SET sent_at = ?, last_error = '', claim = NULL, claim_until = 0, "
                    "recipient = '', subject = '', body = '' "
                    "WHERE key = ? AND claim = ?", (now, key, claim),
                )
