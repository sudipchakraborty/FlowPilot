"""Regression tests for workspace account recovery and session revocation."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from flowpilot_desktop.collaboration.accounts import AccountStore
from flowpilot_desktop.collaboration.recovery import (
    ACCOUNT_REQUEST_LIMIT, CODE_ATTEMPT_LIMIT, CODE_LIFETIME_SECONDS, PasswordRecovery,
    REQUEST_COOLDOWN_SECONDS, REQUEST_WINDOW_SECONDS,
)
from flowpilot_desktop.core.errors import WorkspaceError


_OLD_PASSWORD = "old example password"
_NEW_PASSWORD = "new example password"
_RECIPIENT = "Owner@example.test"
_WRONG_CODE = "code from another workspace"


class PasswordRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "accounts.json"
        self.accounts = AccountStore(self.path)
        self.owner = self.accounts.bootstrap("owner", _OLD_PASSWORD)
        self.deliveries = []
        self.now = 3600
        self.recovery = self._recovery()

    def _recovery(self):
        return PasswordRecovery(AccountStore(self.path), self._send_code, clock=lambda: self.now)

    def _send_code(self, address, code):
        self.deliveries.append((address, code))

    def _enroll(self):
        return self.accounts.save_account(self.owner, "owner", "admin", email=_RECIPIENT)

    def _request(self):
        self.recovery.request("OWNER", _RECIPIENT.lower())
        recipient, code = self.deliveries[-1]
        self.assertEqual(recipient, _RECIPIENT)
        return code

    def _assert_invalid(self, code, *, username="owner", email=_RECIPIENT):
        with self.assertRaises(WorkspaceError) as error:
            self.recovery.reset(username, email, code, _NEW_PASSWORD)
        self.assertEqual(error.exception.code, "invalid_reset_code")

    def test_legacy_accounts_and_mismatched_email_return_generic_request_result(self):
        self.assertEqual(self.owner.email, "")
        self.assertEqual(self.accounts.authenticate("owner", _OLD_PASSWORD), self.owner)
        self.assertIsNone(self.recovery.request("owner", _RECIPIENT))
        self._enroll()
        self.assertIsNone(self.recovery.request("owner", "wrong@example.test"))
        self.assertIsNone(self.recovery.request("unknown", _RECIPIENT))
        self.assertFalse(self.deliveries)
        code = self._request()
        self._assert_invalid(code, username="unknown")
        self._assert_invalid(code, email="wrong@example.test")

    def test_successful_reset_consumes_code_and_revokes_sessions(self):
        self.assertEqual(self._enroll().email, _RECIPIENT)
        self.assertEqual(self.accounts.list_accounts(self.owner)[0].email, _RECIPIENT)
        code = self._request()
        self.assertNotIn(code, self.path.read_text(encoding="utf-8"))
        self.assertNotIn(code.replace("-", ""), self.path.read_text(encoding="utf-8"))
        self._recovery().reset("owner", _RECIPIENT, code.lower(), _NEW_PASSWORD)
        self._assert_invalid(code)
        with self.assertRaises(WorkspaceError):
            self.accounts.resolve(self.owner)
        with self.assertRaises(WorkspaceError):
            self.accounts.authenticate("owner", _OLD_PASSWORD)
        self.assertEqual(self.accounts.authenticate("owner", _NEW_PASSWORD).email, _RECIPIENT)

    def test_expired_or_attempt_limited_code_leaves_password_usable(self):
        self._enroll()
        expired = self._request()
        self.now += CODE_LIFETIME_SECONDS
        self._assert_invalid(expired)
        limited = self._request()
        for _ in range(CODE_ATTEMPT_LIMIT):
            self._assert_invalid(_WRONG_CODE)
        self._assert_invalid(limited)
        self.assertEqual(self.accounts.authenticate("owner", _OLD_PASSWORD), self.owner)

    def test_password_validation_preserves_active_code(self):
        self._enroll()
        code = self._request()
        with self.assertRaisesRegex(WorkspaceError, "Use a password"):
            self.recovery.reset("owner", _RECIPIENT, code, "short")
        self.recovery.reset("owner", _RECIPIENT, code, _NEW_PASSWORD)

    def test_email_changed_or_cleared_invalidates_previously_sent_codes(self):
        self._enroll()
        old_code = self._request()
        self.accounts.save_account(self.owner, "owner", "admin", email="replacement@example.test")
        self._assert_invalid(old_code, email="replacement@example.test")
        self._assert_invalid(old_code)
        self.assertEqual(self._enroll().email, _RECIPIENT)
        self._assert_invalid(old_code)
        self.assertEqual(self.accounts.save_account(self.owner, "owner", "admin", email="").email, "")
        self.assertEqual(self.accounts.authenticate("owner", _OLD_PASSWORD).email, "")

    def test_only_administrators_can_manage_recovery_mailboxes(self):
        self.accounts.save_account(self.owner, "editor", "editor", _OLD_PASSWORD)
        editor = self.accounts.authenticate("editor", _OLD_PASSWORD)
        with self.assertRaises(WorkspaceError) as error:
            self.accounts.save_account(editor, "editor", "editor", email=_RECIPIENT)
        self.assertEqual(error.exception.code, "forbidden")
        with self.assertRaises(WorkspaceError):
            self.accounts.save_account(self.owner, "editor", "editor", email="one@example.test, two@example.test")

    def test_cooldown_and_account_cap_survive_new_service_instances(self):
        self._enroll()
        self._request()
        self._recovery().request("owner", _RECIPIENT)
        self.assertEqual(len(self.deliveries), 1)
        for _ in range(ACCOUNT_REQUEST_LIMIT - 1):
            self.now += REQUEST_COOLDOWN_SECONDS
            self._recovery().request("owner", _RECIPIENT)
        self.now += REQUEST_COOLDOWN_SECONDS
        self._recovery().request("owner", _RECIPIENT)
        self.assertEqual(len(self.deliveries), ACCOUNT_REQUEST_LIMIT)
        self.now += REQUEST_WINDOW_SECONDS
        self._recovery().request("owner", _RECIPIENT)
        self.assertEqual(len(self.deliveries), ACCOUNT_REQUEST_LIMIT + 1)

    def test_workspace_cap_applies_to_registered_accounts_together(self):
        self._enroll()
        other_address = "another@example.test"
        self.accounts.save_account(self.owner, "editor", "editor", _OLD_PASSWORD, email=other_address)
        with patch("flowpilot_desktop.collaboration.accounts.WORKSPACE_REQUEST_LIMIT", 1):
            self._request()
            self._recovery().request("editor", other_address)
            self.assertEqual(len(self.deliveries), 1)
            self.now += REQUEST_WINDOW_SECONDS
            self._recovery().request("editor", other_address)
            self.assertEqual(self.deliveries[-1][0], other_address)

    def test_concurrent_reset_commits_only_once(self):
        self._enroll()
        code = self._request()

        def reset():
            try:
                self._recovery().reset("owner", _RECIPIENT, code, _NEW_PASSWORD)
                return "ok"
            except WorkspaceError as error:
                return error.code

        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = [executor.submit(reset) for _ in range(2)]
            self.assertCountEqual([future.result() for future in outcomes], ["ok", "invalid_reset_code"])

    def test_delivery_configuration_is_checked_before_lookup_but_not_on_reset(self):
        self._enroll()
        code = self._request()

        def unavailable():
            raise WorkspaceError("Email delivery is unavailable.")

        recovery = PasswordRecovery(self.accounts, self._send_code, require_delivery=unavailable, clock=lambda: self.now)
        for username in ("owner", "unknown"):
            with self.assertRaisesRegex(WorkspaceError, "Email delivery is unavailable"):
                recovery.request(username, _RECIPIENT)
        recovery.reset("owner", _RECIPIENT, code, _NEW_PASSWORD)

    def test_delivery_failure_does_not_expose_account_or_secret(self):
        self._enroll()

        def fail(address, code):
            raise OSError(address, code)

        recovery = PasswordRecovery(self.accounts, fail, clock=lambda: self.now)
        with self.assertLogs("flowpilot_desktop.collaboration.recovery", level="WARNING") as logs:
            self.assertIsNone(recovery.request("owner", _RECIPIENT))
        self.assertNotIn(_RECIPIENT, logs.output[0])


if __name__ == "__main__":
    unittest.main()
