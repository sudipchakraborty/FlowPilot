"""! Email password recovery with expiring, single-use verification codes."""

import hashlib
import logging
import re
import secrets
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from ..core.errors import WorkspaceError

if TYPE_CHECKING:
    from .accounts import AccountStore


CODE_LIFETIME_SECONDS = 10 * 60
REQUEST_COOLDOWN_SECONDS = 60
REQUEST_WINDOW_SECONDS = 60 * 60
ACCOUNT_REQUEST_LIMIT = 4
WORKSPACE_REQUEST_LIMIT = 30
CODE_ATTEMPT_LIMIT = 5

_CODE = re.compile(r"[0-9A-F]{24}")
_HASH = re.compile(r"[0-9a-f]{64}")
_LOG = logging.getLogger(__name__)


def _code_digest(code: object) -> str:
    if not isinstance(code, str) or len(code) > 80:
        return ""
    normalized = code.strip().replace("-", "").replace(" ", "").upper()
    if not _CODE.fullmatch(normalized):
        return ""
    return hashlib.sha256(normalized.encode("ascii")).hexdigest()


def _new_code() -> tuple[str, str]:
    raw = secrets.token_hex(12).upper()
    formatted = "-".join(raw[start:start + 4] for start in range(0, len(raw), 4))
    return formatted, _code_digest(raw)


def _recent_requests(requests: list[int], now: int) -> list[int]:
    return [requested for requested in requests if now - requested < REQUEST_WINDOW_SECONDS]


def _valid_requests(requests: object, limit: int) -> bool:
    return (isinstance(requests, list) and len(requests) <= limit
            and all(type(timestamp) is int and timestamp >= 0 for timestamp in requests))


def _valid_reset(reset: object) -> bool:
    if not isinstance(reset, dict) or not _valid_requests(reset.get("requests"), ACCOUNT_REQUEST_LIMIT):
        return False
    if "digest" not in reset:
        return "attempts" not in reset
    return (bool(reset["requests"]) and isinstance(reset["digest"], str)
            and _HASH.fullmatch(reset["digest"]) is not None
            and type(reset.get("attempts")) is int and 0 <= reset["attempts"] < CODE_ATTEMPT_LIMIT)


def _invalid_code() -> WorkspaceError:
    return WorkspaceError("The reset code is invalid or has expired. Request a new code.",
                          code="invalid_reset_code")


class PasswordRecovery:
    """! Coordinate the workspace account store and an injected email transport.

    @param accounts Authoritative account store for a single workspace.
    @param send_code Callback receiving the registered mailbox and one-time code.
    @param require_delivery Optional delivery configuration check independent of the account lookup.
    @param clock Callable returning wall-clock seconds, injectable for tests.
    @param identity Restrict a linked recovery route to the original account, even after username reuse.
    """

    def __init__(self, accounts: "AccountStore", send_code: Callable[[str, str], None], *,
                 require_delivery: Callable[[], None] | None = None,
                 clock: Callable[[], float] = time.time, identity: str | None = None):
        self._accounts = accounts
        self._send_code = send_code
        self._require_delivery = require_delivery
        self._clock = clock
        self._identity = identity

    def ensure_available(self) -> None:
        """! Check whether the workspace has a configured email delivery service."""
        if self._require_delivery is not None:
            self._require_delivery()

    def request(self, username: str, email: str) -> None:
        """! Issue at most one active code, with a uniform result for every account lookup.

        An untrusted transport should dispatch this call independently of its response
        so mailbox delivery timing cannot reveal whether an account matched.
        """
        self.ensure_available()
        delivery = self._accounts._issue_recovery_code(username, email, int(self._clock()), self._identity)
        if delivery is not None:
            try:
                self._send_code(*delivery)
            except (OSError, ValueError, WorkspaceError):
                _LOG.warning("FlowPilot could not deliver a password reset code.")

    def reset(self, username: str, email: str, code: str, password: str) -> None:
        """! Change the password and revoke existing sessions after verifying the code."""
        self._accounts._recover_password(username, email, code, password, int(self._clock()), self._identity)


class LinkedRecovery:
    """! Keep an owner's reset codes on the original relay, separate from member accounts.

    @param username Owner's sign-in name in this workspace, possibly an alias.
    @param owner Recovery bound to this owner's original identity and SMTP service.
    @param members Recovery for accounts managed inside the active workspace.
    @param original_username Owner's login in the original workspace.
    @param validate_owner Optional check that the saved route still names this workspace's owner.
    """

    def __init__(self, username, owner: PasswordRecovery, members: PasswordRecovery, *,
                 original_username=None, validate_owner=None):
        self.username, self.owner, self.members = username, owner, members
        self._original = original_username or username
        self._validate_owner = validate_owner

    def ensure_available(self):
        """! A LAN availability check must not reveal which username is linked."""
        try:
            self.members.ensure_available()
        except WorkspaceError:
            self.owner.ensure_available()

    def _route(self, username):
        if isinstance(username, str) and username.strip().lower() == self.username:
            if self._validate_owner:
                self._validate_owner()
            return self.owner, self._original
        return self.members, username

    def request(self, username, email):
        """! Only the credential authority may send a code."""
        service, login = self._route(username)
        service.request(login, email)

    def reset(self, username, email, code, password):
        """! Commit the change in the store that issued the code."""
        service, login = self._route(username)
        service.reset(login, email, code, password)
