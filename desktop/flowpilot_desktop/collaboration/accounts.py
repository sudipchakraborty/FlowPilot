"""! Workspace roles, password storage and named session authorization."""

import hashlib
import hmac
import json
import re
import secrets
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path

from ..core.document_links import DOCUMENT_LINK_ACTIONS
from ..core.errors import WorkspaceError
from ..core.json_file import write_json_atomically
from ..core.mailbox import mailbox
from ..core.repository import _acquire_lock, _release_lock
from ..group_access import AccessGroup, GroupPolicy, Principal as OwnerLink
from .group_grants import effective_logins, encode_access, parse_access
from .workspace_credentials import login_at, preserve_logins, save_login, valid_scope, validate_logins
from .profile import MAX_AVATAR_TEXT, decode_avatar, display_name_text, encode_avatar, normalized_avatar
from .recovery import (
    ACCOUNT_REQUEST_LIMIT, CODE_ATTEMPT_LIMIT, CODE_LIFETIME_SECONDS, REQUEST_COOLDOWN_SECONDS,
    WORKSPACE_REQUEST_LIMIT, _code_digest, _invalid_code, _new_code, _recent_requests,
    _valid_requests, _valid_reset,
)


ROLES = ("admin", "editor", "viewer")
# View is an effective group permission. A direct account cannot assign it to itself.
SESSION_ROLES = (*ROLES, "view")
_WRITES = frozenset({"createItem", "updateItem", "moveItem", "deleteItem", "addComment", "importComments", "setCommentCheck",
                     *DOCUMENT_LINK_ACTIONS, "editCommentLine", "changeComments",
                     "moveCommentLine", "reorderCommentLine", "attachmentAdd", "attachmentRename", "attachmentRemove"})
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
    _grant: tuple[Path, str] | None = field(default=None, repr=False, compare=False)
    _link: OwnerLink | None = field(default=None, repr=False, compare=False)
    is_group_alias: bool = field(default=False, compare=False)
    separate_login: bool = field(default=False, compare=False)
    synced: bool = field(default=False, compare=False)


def _identity(record: dict) -> str:
    # Old records get a stable identifier without rewriting the original store.
    # Preserve it on rotation, never use it instead of a session stamp to sign in.
    if "identity" in record:
        return record["identity"]
    return hashlib.sha256(b"FlowPilot owner\0" + bytes.fromhex(record["stamp"])).hexdigest()


@dataclass(slots=True)
class _AccountData:
    records: dict[str, dict] = field(default_factory=dict)
    recovery_requests: list[int] = field(default_factory=list)
    library_admin: str | None = None
    local_owner: str | None = None
    groups: dict[str, AccessGroup] = field(default_factory=dict)
    policy: GroupPolicy = field(default_factory=GroupPolicy)
    scope: str | None = None
    replica: tuple[str, str] | None = None

    def owner(self, workspace: str) -> OwnerLink | None:
        """! Resolve a local or linked owner without loading the owner's credentials."""
        if self.local_owner:
            return OwnerLink(workspace, self.local_owner, _identity(self.records[self.local_owner]))
        for name, record in self.records.items():
            if "ownerWorkspace" in record:
                return OwnerLink(record["ownerWorkspace"], record.get("ownerUsername", name), record["identity"])
        return None


def permits(role: str, operation: str) -> bool:
    """! Return whether a role may perform a known workspace operation."""
    if not isinstance(operation, str) or role not in SESSION_ROLES:
        return False
    if role == "view":
        return operation == "read"
    return (operation in {"read", "attachmentList", "attachmentDownload", "export"}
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


def _matches_password(record, secret):
    """! Include the normal password work even when the submitted ID has no active login."""
    if record and "syncedRevision" in record:
        return False  # A synced session is never a reusable local or LAN password.
    salt = record["salt"] if record is not None else "0" * 32
    target = record["hash"] if record is not None else "0" * 64
    return hmac.compare_digest(target, _password_hash(secret, salt)) and record is not None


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
    if "syncedRevision" in record:
        raise WorkspaceError("Manage this login on the original computer.")
    try:
        secret = _password(value)
    except WorkspaceError:
        secret = None
    if secret is None or not hmac.compare_digest(record["hash"], _password_hash(secret, record["salt"])):
        raise WorkspaceError("Enter the correct current password.", code="invalid_current_password", status=403)
    return secret


def _matches_recovery_email(record, email):
    """! Check the effective recovery address without revealing the configured address."""
    try:
        address = _recovery_email(email)
    except WorkspaceError:
        return False
    configured = record.get("email", "")
    return bool(address) and hmac.compare_digest(configured.casefold().encode(), address.casefold().encode())


def _invalidate_code(record: dict) -> None:
    if "recovery" in record:
        record["recovery"] = {"requests": record["recovery"]["requests"]}


class AccountStore:
    """! Persist workspace accounts separately from the exportable workspace document.

    @param path Per-workspace account database path on the authoritative computer.
    @param source_store Resolve a library identifier to its original account store.
    @param library_home Enable original library administrator protection.
    @param workspace_key Optional library identifier used to verify local owner links.
    @param check_removal Check ownership of other workspaces before deleting a login.
    @param linked_keys List existing owner and group destinations for one original identity.
    """

    def __init__(self, path: str | Path, *, source_store=None, library_home=False, workspace_key=None,
                 check_removal=None, linked_keys=None):
        self.path = Path(path).resolve()
        self._lock = self.path.with_name(f"{self.path.name}.lock")
        self._source_store = source_store
        self._library_home = library_home
        self._workspace_key = workspace_key
        self._check_removal = check_removal
        self._linked_keys = linked_keys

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
            if isinstance(data, dict) and data.get("version") == 5:
                return self._read_replica(data)
            if (not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] not in (1, 2, 3, 4)
                    or ("groupAccess" in data) != (data["version"] >= 3)):
                raise ValueError("Invalid account store version")
            records = data.get("accounts")
            recovery_requests = data.get("recoveryRequests", [])
            if not isinstance(records, dict) or not _valid_requests(recovery_requests, WORKSPACE_REQUEST_LIMIT):
                raise ValueError("Invalid account store records")
            owner = None
            for key, record in records.items():
                if (not isinstance(record, dict) or type(record.get("enabled", True)) is not bool
                        or ("enabled" in record and "accessStamp" not in record)
                        or ("accessStamp" in record and data["version"] < 2)
                        or ("accessStamp" in record and (not isinstance(record["accessStamp"], str)
                                                         or not _SALT.fullmatch(record["accessStamp"])))):
                    raise ValueError("Invalid workspace permission")
                if "ownerWorkspace" in record:
                    source = record["ownerWorkspace"]
                    original = record.get("ownerUsername", key)
                    if (owner is not None or _username(key) != key or record.get("role") != "admin"
                            or _username(original) != original
                            or set(record) - {"ownerUsername", "accessStamp"} != {"role", "ownerWorkspace", "identity"}
                            or not isinstance(source, str) or (source and not _SALT.fullmatch(source))
                            or not isinstance(record["identity"], str) or not _HASH.fullmatch(record["identity"])):
                        raise ValueError("Invalid workspace owner")
                    owner = key
                    continue
                if (_username(key) != key or record.get("role") not in ROLES
                        or "ownerUsername" in record
                        or ("accessStamp" in record and "enabled" not in record)
                        or not isinstance(record.get("identity", ""), str)
                        or ("identity" in record and not _HASH.fullmatch(record["identity"]))
                        or not isinstance(record.get("salt"), str) or not _SALT.fullmatch(record["salt"])
                        or not isinstance(record.get("hash"), str) or not _HASH.fullmatch(record["hash"])
                        or not isinstance(record.get("stamp"), str) or not _SALT.fullmatch(record["stamp"])):
                    raise ValueError("Invalid account store record")
                email = record.get("email", "")
                if _recovery_email(email) != email or ("recovery" in record and not _valid_reset(record["recovery"])):
                    raise ValueError("Invalid recovery settings")
                if "workspaceLogins" in record or "workspace" in record.get("recovery", {}):
                    if data["version"] != 4 or not valid_scope(record.get("recovery", {}).get("workspace", "")):
                        raise ValueError("Invalid scoped account format")
                    validate_logins(record, data["groupAccess"].get("workspace")
                                    if isinstance(data["groupAccess"], dict) else None, _recovery_email)
                display, photo = record.get("displayName", ""), record.get("avatarPng", "")
                if display_name_text(display) != display or not isinstance(photo, str) or len(photo) > MAX_AVATAR_TEXT:
                    raise ValueError("Invalid profile settings")
            if not any(record["role"] == "admin" and record.get("enabled", True) for record in records.values()):
                raise ValueError("No account store administrator")
            # Legacy stores retain insertion order. Bind the first original administrator
            # on the next normal write, independently of future ownership transfers.
            first = next((name for name, record in records.items()
                          if record["role"] == "admin" and "ownerWorkspace" not in record), None)
            library_admin = data.get("libraryAdministrator", first if self._library_home else None)
            local_owner = data.get("workspaceOwner", first if owner is None else None)
            for login in (library_admin, local_owner):
                if login is not None and (not isinstance(login, str) or login not in records
                                          or records[login]["role"] != "admin" or "ownerWorkspace" in records[login]
                                          or not records[login].get("enabled", True)):
                    raise ValueError("Invalid administrator reference")
            if local_owner and owner is not None:
                raise ValueError("More than one workspace owner")
            # A legacy child may once have been launched as its own library.
            # Preserve its owner, but only the current home can have a library administrator.
            if self._workspace_key and data["version"] < 3:
                library_admin = None
            result = _AccountData(records, recovery_requests, library_admin, local_owner)
            if data["version"] >= 3:
                result.scope, result.groups, result.policy = parse_access(
                    data["groupAccess"], self._workspace_key, _username,
                )
                if result.scope and result.library_admin:
                    raise ValueError("A child workspace cannot grant library privileges")
            return result
        except FileNotFoundError:
            return _AccountData()
        except (ValueError, RecursionError, WorkspaceError) as error:
            raise WorkspaceError("The FlowPilot account store is invalid.", code="invalid_accounts", status=500) from error

    def _read_replica(self, data):
        """! A downloaded copy holds session generations only, never a local password or superuser."""
        from ..git_sync.remote import validate_target
        repo, key, records = data.get("repository"), data.get("key"), data.get("accounts")
        if (self._library_home or type(data["version"]) is not int or not isinstance(records, dict)
                or set(data) != {"version", "repository", "key", "accounts"}):
            raise ValueError("Invalid synced workspace")
        validate_target(repo, key)
        for name, row in records.items():
            if (_username(name) != name or not isinstance(row, dict)
                    or set(row) != {"role", "stamp", "syncedRevision"} or row["role"] not in ROLES
                    or not all(isinstance(v, str) for v in row.values())
                    or not _SALT.fullmatch(row["stamp"]) or not _HASH.fullmatch(row["syncedRevision"])):
                raise ValueError("Invalid synced session")
        return _AccountData(records=records, replica=(repo.casefold(), key))

    def _write(self, data: _AccountData) -> None:
        if data.replica:
            raise WorkspaceError("Manage synced accounts on the original computer.", status=403)
        # Legacy clients must reject stores carrying restrictions they cannot enforce.
        version = 2 if any("accessStamp" in record for record in data.records.values()) else 1
        document = {"version": version, "accounts": data.records}
        scoped = any("workspaceLogins" in r or "workspace" in r.get("recovery", {}) for r in data.records.values())
        if scoped or data.groups or data.policy.revision or data.scope is not None:
            scope = data.scope if data.scope is not None else self._workspace_key
            document.update(version=4 if scoped else 3, groupAccess=encode_access(scope, data.groups, data.policy))
        if data.library_admin:
            document["libraryAdministrator"] = data.library_admin
        if data.local_owner and data.records.get(data.local_owner, {}).get("role") == "admin":
            document["workspaceOwner"] = data.local_owner
        if data.recovery_requests:
            document["recoveryRequests"] = data.recovery_requests
        write_json_atomically(self.path, document)

    def linked_owner(self) -> tuple[str | None, OwnerLink | None]:
        """! Read the local login and original owner from the same account snapshot.

        The workspace can already have a user with the incoming owner's name.
        Only the linked owner signs in with a workspace-specific alias in that case.
        """
        for login, record in self._read().records.items():
            if "ownerWorkspace" in record:
                return login, OwnerLink(record["ownerWorkspace"], record.get("ownerUsername", login), record["identity"])
        return None, None

    def owner_login(self) -> str | None:
        """! Return the linked owner's sign-in name in this workspace, including an alias."""
        return self.linked_owner()[0]

    def owner_link(self) -> OwnerLink | None:
        """! Return the canonical owner identity regardless of the local login."""
        return self.linked_owner()[1]

    def local_access(self, owner: OwnerLink) -> bool:
        """! Check an original identity's local grant without following an owner alias."""
        if self._workspace_key is not None and owner.workspace != self._workspace_key:
            return False
        record = self._grants(self._read()).get(owner.username)
        return (record is not None and "ownerWorkspace" not in record and record.get("enabled", True)
                and _identity(record) == owner.identity)

    def _group_directory(self, data):
        """! Read membership from the library home only, without taking a second account lock."""
        if self._workspace_key or data.scope:
            return self._source_store("")._read().groups if self._source_store else {}
        return data.groups

    def _grants(self, data):
        """! Compute effective logins for this operation from live snapshots without nested locks."""
        if not data.policy.revision:
            return data.records
        scope = data.scope or ""
        groups = self._group_directory(data) if data.policy.grants else {}
        return effective_logins(data, scope, groups.values(), _identity)

    def login_for(self, principal: OwnerLink) -> str | None:
        """! Find an existing, enabled local or external grant by its full identity."""
        data = self._read()
        scope = self._workspace_key or data.scope or ""
        for login, record in self._grants(data).items():
            if not record.get("enabled", True):
                continue
            if OwnerLink(record.get("ownerWorkspace", scope), record.get("ownerUsername", login),
                         _identity(record)) == principal:
                return login
        return None

    @staticmethod
    def _set_local_access(record: dict, enabled: bool) -> None:
        """! Rotate only this workspace's grant, leaving linked sessions and passwords intact."""
        if "ownerWorkspace" in record:
            raise WorkspaceError("Transfer this workspace before changing its owner's access.")
        if record.get("enabled", True) != enabled:
            record["enabled"] = enabled
            record["accessStamp"] = secrets.token_hex(16)
            _invalidate_code(record)

    def sole_linked_owner(self) -> OwnerLink | None:
        """! Resolve an older personal workspace only when no team sign-in could be meant."""
        data = self._read()
        if len(data.records) == 1 and not data.local_owner:
            return data.owner("")
        return None

    def identity(self, actor: Account, workspace: str) -> OwnerLink:
        """! Resolve a live session to the single workspace that holds its login."""
        with self._locked_data() as data:
            live = self._validated(data, actor)
            if not live._stamp:
                raise credentials_required()
            return live._link or OwnerLink(workspace, live.username, _identity(data.records[live.username]))

    def _login_record(self, name, record):
        if record is None or "ownerWorkspace" not in record:
            return record
        if not self._source_store:
            raise credentials_required()
        # Only follow a direct link. The source is atomically replaced, so reading
        # its snapshot here needs no nested lock or recursive workspace resolution.
        name = record.get("ownerUsername", name)
        source = self._source_store(record["ownerWorkspace"])._read().records.get(name)
        if (source is None or "ownerWorkspace" in source or "syncedRevision" in source
                or _identity(source) != record["identity"]):
            raise credentials_required()
        login = login_at(source, self._workspace_key)
        return {**login, "role": record["role"], "separate": login is not source}

    def _session(self, name, record, grant):
        """! Bind a login to one local permission generation as well as its credential."""
        link = None
        if "ownerWorkspace" in grant:
            link = OwnerLink(grant["ownerWorkspace"], grant.get("ownerUsername", name), grant["identity"])
        return replace(_account(name, record), _grant=(self.path, grant.get("accessStamp", "")), _link=link,
                       synced="syncedRevision" in record,
                       is_group_alias=link is not None and grant["role"] != "admin",
                       separate_login=link is not None and record.get("separate", False))

    def _validated(self, data: _AccountData, actor: Account | None, *, credential_only=False) -> Account:
        """! Check the live grant. Credential-only checks are for already authorized owner links."""
        if actor is None:
            # Existing workspaces remain usable until their owner enables named accounts.
            if not data.records and not data.replica:
                return Account("local", "admin")
            raise credentials_required()
        if actor._grant and actor._grant[0] == self.path:
            credential_only = False
        grant = (data.records if credential_only else self._grants(data)).get(actor.username)
        if grant is None or (credential_only and "ownerWorkspace" in grant):
            raise credentials_required()
        if not credential_only and not grant.get("enabled", True):
            raise credentials_required()
        if actor._grant and actor._grant[0] == self.path and actor._grant[1] != grant.get("accessStamp", ""):
            raise credentials_required()
        record = self._login_record(actor.username, grant)
        if record is None or not hmac.compare_digest(record["stamp"], actor._stamp):
            raise credentials_required()
        if (actor.separate_login or record.get("separate")) and (not actor._grant or actor._grant[0] != self.path):
            raise credentials_required()
        return self._session(actor.username, record, grant)

    def _before_password_change(self, name, record):
        """! Preserve all inherited destinations before replacing the original login."""
        if self._linked_keys is None:
            return record
        principal = OwnerLink(self._workspace_key, name, _identity(record))
        return preserve_logins(record, self._linked_keys(principal))

    def _administrator_remains(self, records: dict) -> None:
        if any(record["role"] == "admin" and record.get("enabled", True)
               and "ownerWorkspace" not in record for record in records.values()):
            return
        for name, record in records.items():
            if "ownerWorkspace" in record:
                try:
                    self._login_record(name, record)
                    return
                except WorkspaceError:
                    break
        raise WorkspaceError("Keep at least one administrator account.")

    @staticmethod
    def _changed_record(role: str, password: bytes | None, previous: dict | None = None) -> dict:
        record = {**(previous or {}), "role": role, "stamp": secrets.token_hex(16)}
        if previous is not None:
            record["identity"] = _identity(previous)
        _invalidate_code(record)
        if password is not None:
            salt = secrets.token_hex(16)
            record.update(salt=salt, hash=_password_hash(password, salt))
        return record

    def has_accounts(self) -> bool:
        """! Report whether named access has been enabled for this workspace."""
        with self._locked_data() as data:
            return bool(data.records or data.replica)

    def authorize_mail_settings(self, actor):
        """! Protect the library administrator's reset route from other workspace admins."""
        with self._locked_data() as data:
            live = self._validated(data, actor)
            authorize(live.role, "manageNotifications")
            if data.library_admin and live.username != data.library_admin:
                raise WorkspaceError("Only the superuser can change the original library's email settings.", status=403)

    def bootstrap(self, username: str, password: str, email: str | None = None) -> Account:
        """! Install the first administrator locally. This is unavailable on the network.

        @param email Optional recovery mailbox for the new administrator.
        """
        name = _username(username)
        secret = _password(password)
        address = "" if email is None else _recovery_email(email)
        with self._locked_data() as data:
            if data.records or data.replica:
                raise WorkspaceError("The workspace already has an administrator.", status=409, code="already_configured")
            record = self._changed_record("admin", secret)
            if address:
                record["email"] = address
            data.records[name] = record
            data.local_owner = name
            if self._library_home:
                data.library_admin = name
            self._write(data)
            return self._session(name, record, record)

    def authenticate(self, username: str, password: str) -> Account:
        """! Verify a named workspace login using salted scrypt password hashes."""
        try:
            name, secret = _username(username), _password(password)
        except WorkspaceError:
            raise credentials_required() from None
        with self._locked_data() as data:
            grant = self._grants(data).get(name)
            record = self._login_record(name, grant)
        if not _matches_password(record, secret):
            raise credentials_required()
        return self.resolve(self._session(name, record, grant))

    @staticmethod
    def authenticate_local(stores, username: str, password: str):
        """! Resolve one interactive login against a local library's effective accounts.

        @param stores Ordered (destination, local AccountStore) pairs from the same library.
        @return One destination and its validated account. No independent identities are merged.

        Only the entered login can match. Shared grants use one password check per
        credential, even for many workspaces. Read atomic snapshots without creating
        files, then recheck the winning grant under its ordinary session lock.
        """
        try:
            name, secret = _username(username), _password(password)
        except WorkspaceError:
            raise credentials_required() from None
        checked = set()
        for destination, store in stores:
            try:
                data = store._read()
                if data.replica:
                    continue
                grant = store._grants(data).get(name)
                if grant is None or not grant.get("enabled", True):
                    continue
                record = store._login_record(name, grant)
                # Frozen workspace logins can share the original stamp until a
                # password rotates. Always distinguish their destination keys.
                key = (record["stamp"], store._workspace_key if record.get("separate") else None)
                if key in checked:
                    continue
                if not _matches_password(record, secret):
                    checked.add(key)
                    continue
                return destination, store.resolve(store._session(name, record, grant))
            except (OSError, WorkspaceError):
                # Stale owner links and unreadable siblings disclose no names.
                continue
        if not checked:
            _matches_password(None, secret)
        raise credentials_required()

    def resolve(self, actor: Account | None) -> Account:
        """! Resolve the live account and invalidate sessions after account changes."""
        with self._locked_data() as data:
            return self._validated(data, actor)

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
        live = self.resolve(actor)
        owner = live._link
        store = self._source_store(owner.workspace) if owner else self
        name = owner.username if owner else live.username
        updates = {}
        if display_name is not None:
            updates["displayName"] = display_name_text(display_name)
        if avatar_png is not None:
            updates["avatarPng"] = encode_avatar(normalized_avatar(avatar_png))
        if email is not None:
            updates["email"] = _recovery_email(email)
        secret = None if new_password is None else _password(new_password)
        # Only the identity store is written. Recheck the target grant while holding
        # that lock without opening a second write transaction.
        with store._locked_data() as data:
            live = self._validated(self._read() if owner else data, live)
            source = data.records.get(name)
            if not source or "ownerWorkspace" in source or (owner and _identity(source) != owner.identity):
                raise credentials_required()
            previous = login_at(source, self._workspace_key) if owner else source
            record = dict(previous)
            if secret is not None or updates.get("email", live.email) != live.email:
                current = _verify_current_password(previous, current_password)
                if secret is not None:
                    if hmac.compare_digest(current, secret):
                        raise WorkspaceError("Choose a new password different from the current one.")
                    if not owner:
                        previous = self._before_password_change(name, previous)
                    record = self._changed_record(source["role"], secret, previous)
                else:
                    _invalidate_code(record)
            for key, value in updates.items():
                if value:
                    record[key] = value
                else:
                    record.pop(key, None)
            if owner and (secret is not None or live.separate_login):
                updated = save_login(source, self._workspace_key, record)
                if secret is not None or "email" in updates:
                    _invalidate_code(updated)
            else:
                updated = record
            if updated != source:
                data.records[name] = updated
                store._write(data)
        return self.resolve(replace(live, _stamp=record["stamp"]))

    def list_accounts(self, actor: Account) -> list[Account]:
        """! List account names and roles for an authenticated administrator."""
        with self._locked_data() as data:
            authorize(self._validated(data, actor).role, "manageAccounts")
            return [Account(name, record["role"], email=record.get("email", ""))
                    for name, record in sorted(data.records.items()) if record.get("enabled", True)]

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
            authorize(self._validated(data, actor).role, "manageAccounts")
            previous = records.get(name)
            if name == data.library_admin:
                raise WorkspaceError("Use Profile settings or Superuser to edit the library administrator.")
            if name == data.local_owner and role != "admin" and self._check_removal:
                raise WorkspaceError("Transfer this workspace before changing its owner's administrator role.")
            if previous and "ownerWorkspace" in previous:
                raise WorkspaceError("This owner uses a linked sign-in. Edit the account in its original workspace.")
            if previous and not previous.get("enabled", True):
                raise WorkspaceError("Use Superuser to manage a login without access to this workspace.")
            if previous and (secret is not None or address is not None and address != previous.get("email", "")):
                # A reset here would also grant access to the user's other group workspaces.
                principal = OwnerLink(self._workspace_key or data.scope or "", name, _identity(previous))
                if any(principal in group.members for group in self._group_directory(data).values()):
                    raise WorkspaceError("Use Profile settings or Superuser to change a group member's "
                                         "password or recovery email.", code="forbidden", status=403)
            if previous is None and secret is None:
                raise WorkspaceError("Enter a password for the new account.")
            if previous is not None and previous["role"] == role and secret is None:
                old_address = previous.get("email", "")
                if address is None or address == old_address:
                    return Account(name, role, email=old_address)
                record = dict(previous)
                _invalidate_code(record)
            else:
                if previous is not None and secret is not None:
                    previous = self._before_password_change(name, previous)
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
            authorize(self._validated(data, actor).role, "manageAccounts")
            if name == data.library_admin:
                raise WorkspaceError("The library administrator cannot be removed.")
            if name == data.local_owner and self._check_removal:
                raise WorkspaceError("Transfer this workspace before removing its administrator.")
            if "ownerWorkspace" in records.get(name, {}):
                raise WorkspaceError("The linked workspace owner cannot be removed here.")
            if not records.get(name, {}).get("enabled", True):
                raise WorkspaceError("Use Superuser to manage a login without access to this workspace.")
            if self._check_removal and name in records:
                self._check_removal(name, _identity(records[name]))
            if records.pop(name, None) is None:
                raise WorkspaceError("Account was not found.", code="not_found", status=404)
            self._administrator_remains(records)
            self._write(data)

    @contextmanager
    def _recovery_target(self, username, email, identity):
        """! Bind a reset to a live workspace grant, its original identity and its own recovery address."""
        try:
            login = _username(username)
        except WorkspaceError:
            yield None
            return
        grant = self._grants(self._read()).get(login)
        if not grant or not grant.get("enabled", True):
            yield None
            return
        linked = "ownerWorkspace" in grant
        if linked and (self._source_store is None or self._workspace_key is None):
            yield None
            return
        store = self._source_store(grant["ownerWorkspace"]) if linked else self
        name = grant.get("ownerUsername", login)
        key = self._workspace_key if linked else None
        with store._locked_data() as data:
            source = data.records.get(name)
            if (not source or "ownerWorkspace" in source
                    or self._grants(self._read() if linked else data).get(login) != grant
                    or (linked and _identity(source) != grant["identity"])
                    or (identity is not None and _identity(source) != identity)):
                yield None
                return
            record = login_at(source, key)
            if not _matches_recovery_email(record, email):
                yield None
                return
            yield store, data, name, source, record, key

    def _issue_recovery_code(self, username: str, email: str, now: int, identity=None) -> tuple[str, str] | None:
        with self._recovery_target(username, email, identity) as target:
            if target is None:
                return None
            store, data, _, source, record, key = target
            account_requests = _recent_requests(source.get("recovery", {}).get("requests", []), now)
            workspace_requests = _recent_requests(data.recovery_requests, now)
            if (len(account_requests) >= ACCOUNT_REQUEST_LIMIT
                    or len(workspace_requests) >= WORKSPACE_REQUEST_LIMIT
                    or (account_requests and now - account_requests[-1] < REQUEST_COOLDOWN_SECONDS)):
                return None
            code, digest = _new_code()
            source["recovery"] = {"requests": [*account_requests, now], "digest": digest, "attempts": 0}
            if key is not None:
                source["recovery"]["workspace"] = key
            data.recovery_requests = [*workspace_requests, now]
            store._write(data)
            return record["email"], code

    def _recover_password(self, username: str, email: str, code: str, password: str, now: int, identity=None) -> None:
        secret = _password(password)
        with self._recovery_target(username, email, identity) as target:
            if target is None:
                raise _invalid_code()
            store, data, name, source, record, key = target
            reset = source.get("recovery", {})
            if ("digest" not in reset or reset.get("workspace") != key
                    or not 0 <= now - reset["requests"][-1] < CODE_LIFETIME_SECONDS):
                raise _invalid_code()
            if not hmac.compare_digest(reset["digest"], _code_digest(code)):
                reset["attempts"] += 1
                if reset["attempts"] == CODE_ATTEMPT_LIMIT:
                    _invalidate_code(source)
                store._write(data)
                raise _invalid_code()
            if key is None:
                record = store._before_password_change(name, source)
                data.records[name] = self._changed_record(source["role"], secret, record)
            else:
                changed = self._changed_record(source["role"], secret, record)
                _invalidate_code(source)
                data.records[name] = save_login(source, key, changed)
            store._write(data)
