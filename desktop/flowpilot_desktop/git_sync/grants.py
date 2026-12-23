"""! Publish and validate scoped sign-in grants for private project sync.

The publisher can work from its local salted scrypt results without asking for
passwords. The directory contains offline password verifiers and must remain in
the trusted private data repository, separate from exports and source control.
"""

import hashlib
import hmac
import json
import re
from dataclasses import dataclass

from ..collaboration.accounts import (
    ROLES, _password, _password_hash, _username, credentials_required, permits,
)
from ..core import WorkspaceError
from .remote import MAX_SIGNIN_BYTES, validate_target


@dataclass(frozen=True, slots=True)
class Grant:
    """! Portable authorization for one login, with no reusable local session stamp."""

    username: str
    role: str
    revision: str


def _invalid():
    return WorkspaceError("The synced sign-in directory is invalid.", code="invalid_signins")


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")


def _digest(label, *fields):
    return hashlib.sha256(_encode(("FlowPilot sign-in v1", label, *fields))).hexdigest()


def _scope(repository, key):
    try:
        validate_target(repository, key)
    except ValueError:
        raise _invalid() from None
    return _digest("workspace", repository.casefold(), key)


def _proof(verifier, scope, name, row):
    # Include the role and grant generation in the authenticated message so a
    # verifier cannot be copied between accounts, roles, or project keys.
    message = _encode(("FlowPilot sign-in proof v1", scope, name, row["role"], row["salt"], row["generation"]))
    return hmac.digest(bytes.fromhex(verifier), message, "sha256").hex()


def _directory(scope, entries):
    payload = _encode({"version": 1, "scope": scope, "entries": entries})
    if len(payload) > MAX_SIGNIN_BYTES:
        raise WorkspaceError("The workspace has too many synced sign-ins.", code="invalid_signins")
    return payload


def empty_directory(repository, key):
    """! Revoke all published sign-ins without removing the existing project package."""
    return _directory(_scope(repository, key), {})


def build_directory(store, repository, key):
    """! Snapshot effective export-capable logins from the publishing workspace.

    @param store Authoritative AccountStore with library owner and group resolvers.
    @param repository Private GitHub repository in owner/name form.
    @param key Case-sensitive project key.
    @return Deterministic directory bytes, excluding profiles and recovery data.
    """
    scope = _scope(repository, key)
    data = store._read()
    if data.replica:
        raise WorkspaceError("Only the original workspace can publish sign-ins.", status=403)
    entries = {}
    for name, grant in store._grants(data).items():
        if not grant.get("enabled", True) or not permits(grant["role"], "export"):
            continue
        try:
            record = store._login_record(name, grant)
        except WorkspaceError as error:
            if error.status == 401:
                continue  # A stale owner link must not keep its previous grant.
            raise
        row = {
            "role": grant["role"],
            "salt": record["salt"],
            "generation": _digest("generation", scope, name, record["stamp"], grant.get("accessStamp", "")),
        }
        row["proof"] = _proof(record["hash"], scope, name, row)
        entries[_digest("login", scope, name)] = row
    return _directory(scope, entries)


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise _invalid()
    return result


def _hex(value, length=64):
    return isinstance(value, str) and len(value) == length and re.fullmatch("[0-9a-f]+", value) is not None


def _lookup(payload, scope, name):
    if not isinstance(payload, bytes) or len(payload) > MAX_SIGNIN_BYTES:
        raise _invalid()
    try:
        document = json.loads(payload.decode("ascii"), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise _invalid() from None
    if (not isinstance(document, dict) or set(document) != {"version", "scope", "entries"}
            or type(document["version"]) is not int or document["version"] != 1
            or document["scope"] != scope or not isinstance(document["entries"], dict)):
        raise _invalid()
    for login, row in document["entries"].items():
        if (not _hex(login) or not isinstance(row, dict)
                or set(row) != {"salt", "role", "generation", "proof"}
                or row["role"] not in ROLES or not _hex(row["salt"], 32)
                or not _hex(row["generation"]) or not _hex(row["proof"])):
            raise _invalid()
    return document["entries"].get(_digest("login", scope, name))


def _grant(scope, name, row):
    return Grant(name, row["role"], _digest("revision", scope, name, row))


def current_grant(payload, repository, key, username):
    """! Compare an already verified session with the latest directory.

    @return Current grant metadata or None after removal. Never authorize a new
        session from this lookup alone. Compare the complete previously verified grant.
    """
    scope = _scope(repository, key)
    name = _username(username)
    row = _lookup(payload, scope, name)
    return _grant(scope, name, row) if row else None


def verify_login(payload, repository, key, username, password):
    """! Check a private directory locally without sending credentials to GitHub.

    @return A grant bound to this repository, project, login and authorization generation.
    @throws WorkspaceError For invalid directories or rejected credentials.
    """
    scope = _scope(repository, key)
    try:
        name, secret = _username(username), _password(password)
    except WorkspaceError:
        raise credentials_required() from None
    row = _lookup(payload, scope, name)
    # Perform the usual password work even when the user has no active login.
    verifier = _password_hash(secret, row["salt"] if row else "0" * 32)
    if row is None or not hmac.compare_digest(_proof(verifier, scope, name, row), row["proof"]):
        raise credentials_required()
    return _grant(scope, name, row)
