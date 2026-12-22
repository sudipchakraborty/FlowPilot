"""! Isolate credentials for linked workspaces while keeping authorization on the original identity."""

import re
from secrets import token_hex

from .profile import MAX_AVATAR_TEXT, display_name_text

_FIELDS = frozenset({"salt", "hash", "stamp", "email", "displayName", "avatarPng"})


def valid_scope(key):
    """! Accept the library root or a stable child identifier. Display names may change."""
    return isinstance(key, str) and (not key or re.fullmatch(r"[0-9a-f]{32}", key) is not None)


def validate_logins(record, source_key, validate_email):
    """! Reject malformed local overrides before legacy sign-in could accidentally apply."""
    logins = record.get("workspaceLogins", {})
    if not isinstance(logins, dict):
        raise ValueError("Invalid workspace credentials")
    for key, row in logins.items():
        if (not valid_scope(key) or key == source_key or not isinstance(row, dict)
                or set(row) - _FIELDS or not all(isinstance(value, str) for value in row.values())
                or not re.fullmatch(r"[0-9a-f]{32}", row.get("salt", ""))
                or not re.fullmatch(r"[0-9a-f]{64}", row.get("hash", ""))
                or not re.fullmatch(r"[0-9a-f]{32}", row.get("stamp", ""))
                or validate_email(row.get("email", "")) != row.get("email", "")
                or display_name_text(row.get("displayName", "")) != row.get("displayName", "")
                or len(row.get("avatarPng", "")) > MAX_AVATAR_TEXT):
            raise ValueError("Invalid workspace login")


def login_at(record, key):
    """! Return just the credential/profile fields for a destination, never its role or owner."""
    return record.get("workspaceLogins", {}).get(key, record)


def save_login(record, key, profile):
    """! Store one credential in a new mapping, preserving the account and all other destinations."""
    if not valid_scope(key):
        raise ValueError("Workspace identifier required")
    login = {field: profile[field] for field in _FIELDS if field in profile}
    return {**record, "workspaceLogins": {**record.get("workspaceLogins", {}), key: login}}


def preserve_logins(record, keys):
    """! Freeze inherited sign-ins before rotating the source password, in the same atomic write.

    @param record Original account, with any previously separated sign-ins.
    @param keys Existing linked workspace identifiers. Never infer links from matching names.
    """
    saved = dict(record.get("workspaceLogins", {}))
    for key in keys:
        if key not in saved:
            saved[key] = {field: record[field] for field in _FIELDS if field in record}
    return {**record, "workspaceLogins": saved} if saved else record


def separate_login(record, key):
    """! Preserve a linked workspace's current password without retaining a shared session."""
    if key in record.get("workspaceLogins", {}):
        return record
    return save_login(record, key, {**record, "stamp": token_hex(16)})
