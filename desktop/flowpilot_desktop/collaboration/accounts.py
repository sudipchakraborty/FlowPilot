"""! Workspace roles, password storage and named session authorization."""

import hashlib
import hmac
import json
import re
import secrets
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from ..core.errors import WorkspaceError
from ..core.json_file import write_json_atomically
from ..core.mailbox import mailbox
from ..core.repository import _acquire_lock, _release_lock
from .profile import MAX_AVATAR_TEXT, decode_avatar, display_name_text, encode_avatar, normalized_avatar
from .recovery import (
    ACCOUNT_REQUEST_LIMIT, CODE_ATTEMPT_LIMIT, CODE_LIFETIME_SECONDS, REQUEST_COOLDOWN_SECONDS,
    WORKSPACE_REQUEST_LIMIT, _code_digest, _invalid_code, _new_code, _recent_requests,
    _valid_requests, _valid_reset,
)


ROLES = ("admin", "editor", "viewer")
_WRITES = frozenset({"createItem", "updateItem", "moveItem", "deleteItem", "addComment", "attachmentAdd", "attachmentRemove"})
_ADMIN = frozenset({"updateWorkspace", "saveStatus", "saveMember", "manageAccounts", "manageNotifications", "replaceWorkspace"})
_USERNAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@-]{0,79}")
_HASH = re.compile(r"[0-9a-f]{64}")
_SALT = re.compile(r"[0-9a-f]{32}")


@dataclass(frozen=True, slots=True)
class Account:
    """! Named workspace identity. Session stamps stay on the authenticating host."""

    username: str
    role: str
    _stamp: str = field(default="", repr=False, compare=False)
    email: str = field(default="", repr=False, compare=False)
    display_name: str = field(default="", repr=False, compare=False)
    avatar_png: bytes = field(default=b"", repr=False, compare=False)


@dataclass(slots=True)
class _AccountData:
    records: dict[str, dict] = field(default_factory=dict)
    recovery_requests: list[int] = field(default_factory=list)


def permits(role: str, operation: str) -> bool:
    """! Return whether a role may perform a known workspace operation."""
    if not isinstance(operation, str) or role not in ROLES:
        return False
    return (operation in {"read", "attachmentList", "attachmentDownload"}
            or (role in {"admin", "editor"} and operation in _WRITES)
            or (role == "admin" and operation in _ADMIN))


def authorize(role: str, operation: str) -> None:
    """! Raise an actionable access error unless the role permits this operation."""
    if not permits(role, operation):
        raise WorkspaceError("Your role does not have permission for this operation.", code="forbidden", status=403)


def credentials_required() -> WorkspaceError:
    """! Return the same sign-in error for missing, invalid and revoked credentials."""
    return WorkspaceError("Sign in with a valid FlowPilot account.", code="authentication_required", status=401)


def _username(value: object) -> str:
    if not isinstance(value, str) or not _USERNAME.fullmatch(value.strip()):
        raise WorkspaceError("Enter a username of up to 80 letters, numbers, dots, underscores, @ or hyphens.")
    return value.strip().lower()


def _password(value: object) -> bytes:
    if isinstance(value, str) and 10 <= len(value) <= 256:
        try:
            return value.encode("utf-8")
        except UnicodeError:
            pass
    raise WorkspaceError("Use a password with 10–256 characters.")


def _password_hash(password: bytes, salt: str) -> str:
    return hashlib.scrypt(password, salt=bytes.fromhex(salt), n=2**14, r=8, p=1, dklen=32).hex()


def _recovery_email(value: object) -> str:
    if isinstance(value, str) and not value.strip(" "):
        return ""
    email = mailbox(value)
    if not email or len(email) > 254:
        raise WorkspaceError("Enter a valid recovery email address.")
    return email


def _account(username: str, record: dict) -> Account:
    return Account(username, record["role"], record["stamp"], record.get("email", ""),
                   record.get("displayName", ""), decode_avatar(record.get("avatarPng", "")))


def _verify_current_password(record: dict, value: str) -> bytes:
    try:
        secret = _password(value)
    except WorkspaceError:
        secret = None
    if secret is None or not hmac.compare_digest(record["hash"], _password_hash(secret, record["salt"])):
        raise WorkspaceError("Enter the correct current password.", code="invalid_current_password", status=403)
    return secret


def _recovery_account(records: dict, username: str, email: str) -> tuple[str, dict] | None:
    try:
        name = _username(username)
        address = _recovery_email(email)
    except WorkspaceError:
        return None
    record = records.get(name)
    if record is not None and address:
        configured = record.get("email", "")
        if hmac.compare_digest(configured.casefold().encode("utf-8"), address.casefold().encode("utf-8")):
            return name, record
    return None


def _invalidate_code(record: dict) -> None:
    if "recovery" in record:
        record["recovery"] = {"requests": record["recovery"]["requests"]}


class AccountStore:
    """! Persist workspace accounts separately from the exportable workspace document.

    @param path Per-workspace account database path on the authoritative computer.
    """

    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()
        self._lock = self.path.with_name(f"{self.path.name}.lock")

    @contextmanager
    def _locked_data(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._lock.open("a+b") as stream:
                _acquire_lock(stream)
                try:
                    yield self._read()
                finally:
                    _release_lock(stream)
        except OSError as error:
            raise WorkspaceError("Could not access the FlowPilot account store.", code="account_storage", status=500) from error

    def _read(self) -> _AccountData:
        try:
            with self.path.open(encoding="utf-8") as stream:
                data = json.load(stream)
            if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
                raise ValueError("Invalid account store version")
            records = data.get("accounts")
            recovery_requests = data.get("recoveryRequests", [])
            if not isinstance(records, dict) or not _valid_requests(recovery_requests, WORKSPACE_REQUEST_LIMIT):
                raise ValueError("Invalid account store records")
            for key, record in records.items():
                if (_username(key) != key or not isinstance(record, dict) or record.get("role") not in ROLES
                        or not isinstance(record.get("salt"), str) or not _SALT.fullmatch(record["salt"])
                        or not isinstance(record.get("hash"), str) or not _HASH.fullmatch(record["hash"])
                        or not isinstance(record.get("stamp"), str) or not _SALT.fullmatch(record["stamp"])):
                    raise ValueError("Invalid account store record")
                email = record.get("email", "")
                if _recovery_email(email) != email or ("recovery" in record and not _valid_reset(record["recovery"])):
                    raise ValueError("Invalid recovery settings")
                display, photo = record.get("displayName", ""), record.get("avatarPng", "")
                if display_name_text(display) != display or not isinstance(photo, str) or len(photo) > MAX_AVATAR_TEXT:
                    raise ValueError("Invalid profile settings")
            if not any(record["role"] == "admin" for record in records.values()):
                raise ValueError("No account store administrator")
            return _AccountData(records, recovery_requests)
        except FileNotFoundError:
            return _AccountData()
        except (ValueError, WorkspaceError) as error:
            raise WorkspaceError("The FlowPilot account store is invalid.", code="invalid_accounts", status=500) from error

    def _write(self, data: _AccountData) -> None:
        document = {"version": 1, "accounts": data.records}
        if data.recovery_requests:
            document["recoveryRequests"] = data.recovery_requests
        write_json_atomically(self.path, document)

    @staticmethod
    def _validated(records: dict, actor: Account | None) -> Account:
        if actor is None:
            # Existing workspaces remain usable until their owner enables named accounts.
            if not records:
                return Account("local", "admin")
            raise credentials_required()
        record = records.get(actor.username)
        if record is None or not hmac.compare_digest(record["stamp"], actor._stamp):
            raise credentials_required()
        return _account(actor.username, record)

    @staticmethod
    def _administrator_remains(records: dict) -> None:
        if not any(record["role"] == "admin" for record in records.values()):
            raise WorkspaceError("Keep at least one administrator account.")

    @staticmethod
    def _changed_record(role: str, password: bytes | None, previous: dict | None = None) -> dict:
        record = {**(previous or {}), "role": role, "stamp": secrets.token_hex(16)}
        _invalidate_code(record)
        if password is not None:
            salt = secrets.token_hex(16)
            record.update(salt=salt, hash=_password_hash(password, salt))
        return record

    def has_accounts(self) -> bool:
        """! Report whether named access has been enabled for this workspace."""
        with self._locked_data() as data:
            return bool(data.records)

    def bootstrap(self, username: str, password: str, email: str | None = None) -> Account:
        """! Install the first administrator locally. This is unavailable on the network.

        @param email Optional recovery mailbox for the new administrator.
        """
        name = _username(username)
        secret = _password(password)
        address = "" if email is None else _recovery_email(email)
        with self._locked_data() as data:
            if data.records:
                raise WorkspaceError("The workspace already has an administrator.", status=409, code="already_configured")
            record = self._changed_record("admin", secret)
            if address:
                record["email"] = address
            data.records[name] = record
            self._write(data)
            return _account(name, record)

    def authenticate(self, username: str, password: str) -> Account:
        """! Verify a named workspace login using salted scrypt password hashes."""
        try:
            name, secret = _username(username), _password(password)
        except WorkspaceError:
            raise credentials_required() from None
        with self._locked_data() as data:
            record = data.records.get(name)
        # Include password work for an unknown user as well.
        salt = record["salt"] if record is not None else "0" * 32
        target = record["hash"] if record is not None else "0" * 64
        if not hmac.compare_digest(target, _password_hash(secret, salt)) or record is None:
            raise credentials_required()
        return self.resolve(_account(name, record))

    def resolve(self, actor: Account | None) -> Account:
        """! Resolve the live account and invalidate sessions after account changes."""
        with self._locked_data() as data:
            return self._validated(data.records, actor)

    def save_profile(self, actor: Account, *, display_name: str | None = None, email: str | None = None,
                     avatar_png: bytes | None = None, current_password: str = "",
                     new_password: str | None = None) -> Account:
        """! Update only the authenticated user's profile in a single locked commit.

        @param actor Authenticated identity. Its username and role cannot be edited here.
        @param display_name Optional new display name. An empty string restores the username.
        @param email Optional recovery mailbox. An empty string disables email recovery.
        @param avatar_png Optional small PNG. Empty bytes remove the picture.
        @param current_password Required for changes to the password or recovery mailbox.
        @param new_password Optional replacement password.
        @return A refreshed identity for the initiating session only.
        """
        if actor is None:
            raise credentials_required()
        updates = {}
        if display_name is not None:
            updates["displayName"] = display_name_text(display_name)
        if avatar_png is not None:
            updates["avatarPng"] = encode_avatar(normalized_avatar(avatar_png))
        if email is not None:
            updates["email"] = _recovery_email(email)
        secret = None if new_password is None else _password(new_password)
        with self._locked_data() as data:
            live = self._validated(data.records, actor)
            previous = data.records[live.username]
            record = dict(previous)
            if secret is not None or updates.get("email", live.email) != live.email:
                current = _verify_current_password(previous, current_password)
                if secret is not None:
                    if hmac.compare_digest(current, secret):
                        raise WorkspaceError("Choose a new password different from the current one.")
                    record = self._changed_record(live.role, secret, previous)
                else:
                    _invalidate_code(record)
            for key, value in updates.items():
                if value:
                    record[key] = value
                else:
                    record.pop(key, None)
            if record != previous:
                data.records[live.username] = record
                self._write(data)
            return _account(live.username, record)

    def list_accounts(self, actor: Account) -> list[Account]:
        """! List account names and roles for an authenticated administrator."""
        with self._locked_data() as data:
            authorize(self._validated(data.records, actor).role, "manageAccounts")
            return [Account(name, record["role"], email=record.get("email", ""))
                    for name, record in sorted(data.records.items())]

    def save_account(self, actor: Account, username: str, role: str, password: str | None = None, *,
                     email: str | None = None) -> Account:
        """! Add an account or update its role, password and recovery email.

        @param email New recovery mailbox, an empty string to clear it, or None to keep it.

        Changing a role or password revokes existing sessions. Changes to any of
        these fields invalidate pending recovery codes.
        """
        name = _username(username)
        if role not in ROLES:
            raise WorkspaceError("Choose Admin, Editor or Viewer.")
        secret = None if password is None else _password(password)
        address = None if email is None else _recovery_email(email)
        with self._locked_data() as data:
            records = data.records
            authorize(self._validated(records, actor).role, "manageAccounts")
            previous = records.get(name)
            if previous is None and secret is None:
                raise WorkspaceError("Enter a password for the new account.")
            if previous is not None and previous["role"] == role and secret is None:
                old_address = previous.get("email", "")
                if address is None or address == old_address:
                    return Account(name, role, email=old_address)
                record = dict(previous)
                _invalidate_code(record)
            else:
                record = self._changed_record(role, secret, previous)
            if address:
                record["email"] = address
            elif address is not None:
                record.pop("email", None)
            records[name] = record
            self._administrator_remains(records)
            self._write(data)
            return Account(name, role, email=record.get("email", ""))

    def remove_account(self, actor: Account, username: str) -> None:
        """! Revoke and delete an account while keeping at least one administrator."""
        name = _username(username)
        with self._locked_data() as data:
            records = data.records
            authorize(self._validated(records, actor).role, "manageAccounts")
            if records.pop(name, None) is None:
                raise WorkspaceError("Account was not found.", code="not_found", status=404)
            self._administrator_remains(records)
            self._write(data)

    def _issue_recovery_code(self, username: str, email: str, now: int) -> tuple[str, str] | None:
        with self._locked_data() as data:
            target = _recovery_account(data.records, username, email)
            if target is None:
                return None
            _, record = target
            account_requests = _recent_requests(record.get("recovery", {}).get("requests", []), now)
            workspace_requests = _recent_requests(data.recovery_requests, now)
            if (len(account_requests) >= ACCOUNT_REQUEST_LIMIT
                    or len(workspace_requests) >= WORKSPACE_REQUEST_LIMIT
                    or (account_requests and now - account_requests[-1] < REQUEST_COOLDOWN_SECONDS)):
                return None
            code, digest = _new_code()
            record["recovery"] = {"requests": [*account_requests, now], "digest": digest, "attempts": 0}
            data.recovery_requests = [*workspace_requests, now]
            self._write(data)
            return record["email"], code

    def _recover_password(self, username: str, email: str, code: str, password: str, now: int) -> None:
        secret = _password(password)
        with self._locked_data() as data:
            target = _recovery_account(data.records, username, email)
            if target is None:
                raise _invalid_code()
            name, record = target
            reset = record.get("recovery", {})
            if "digest" not in reset or not 0 <= now - reset["requests"][-1] < CODE_LIFETIME_SECONDS:
                raise _invalid_code()
            if not hmac.compare_digest(reset["digest"], _code_digest(code)):
                reset["attempts"] += 1
                if reset["attempts"] == CODE_ATTEMPT_LIMIT:
                    _invalidate_code(record)
                self._write(data)
                raise _invalid_code()
            data.records[name] = self._changed_record(record["role"], secret, record)
            self._write(data)
