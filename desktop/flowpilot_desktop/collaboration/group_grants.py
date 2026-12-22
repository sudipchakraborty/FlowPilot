"""! Encode library membership separately from workspace documents and resolve scoped group logins."""

import re

from ..group_access import AccessGroup, GroupPolicy, LEVELS, Principal, group_name, membership_grants


_ROLES = {"view": "view", "read": "viewer", "write": "editor"}


def _id(value, size=32):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{%d}" % size, value):
        raise ValueError("Invalid access identifier")
    return value


def _scope(value):
    return "" if value == "" else _id(value)


def parse_access(raw, workspace_key, username):
    """! Validate the complete versioned policy before any sign-in or account edit.

    @param raw Decoded groupAccess field.
    @param workspace_key Expected library-relative identifier, if available.
    @param username The account store's canonical username validator.
    """
    if not isinstance(raw, dict) or set(raw) != {"groups", "revision", "grants", "workspace"}:
        raise ValueError("Missing workspace access policy")
    scope = _scope(raw["workspace"])
    if workspace_key is not None and scope != workspace_key:
        raise ValueError("Open this workspace through its original library")
    rows, grants = raw["groups"], raw["grants"]
    if not isinstance(rows, dict) or not isinstance(grants, dict) or (scope and rows):
        raise ValueError("Invalid group directory")
    groups = {}
    names = set()
    for key, row in rows.items():
        if (not isinstance(row, dict) or set(row) != {"name", "revision", "members"}
                or not isinstance(row["members"], list)):
            raise ValueError("Invalid access group")
        name = group_name(row["name"])
        if name != row["name"] or name.casefold() in names:
            raise ValueError("Invalid group name")
        names.add(name.casefold())
        members = {}
        for item in row["members"]:
            if (not isinstance(item, dict) or set(item) != {"username", "workspace", "identity", "stamp"}
                    or username(item["username"]) != item["username"]):
                raise ValueError("Invalid group member")
            member = Principal(_scope(item["workspace"]), item["username"], _id(item["identity"], 64))
            if member in members:
                raise ValueError("Repeated group member")
            members[member] = _id(item["stamp"])
        groups[key] = AccessGroup(_id(key), name, frozenset(members), _id(row["revision"]),
                                  tuple(sorted(members.items())))
    revision = raw["revision"]
    if grants or revision != "":
        _id(revision)
    for key, level in grants.items():
        if level not in LEVELS or (_id(key) not in groups and not scope):
            raise ValueError("Invalid workspace grant")
    return scope, groups, GroupPolicy(tuple(sorted(grants.items())), revision)


def encode_access(scope, groups, policy):
    """! Only the library home stores group definitions. Each workspace owns its access policy."""
    rows = {
        group.id: {
            "name": group.name, "revision": group.revision,
            "members": [{"workspace": key.workspace, "username": key.username,
                         "identity": key.identity, "stamp": epoch} for key, epoch in group.epochs],
        }
        for group in groups.values()
    }
    return {"workspace": scope, "groups": rows, "revision": policy.revision, "grants": dict(policy.grants)}


def _available_login(name, reserved):
    """! Leave local and owner usernames intact when external identities share a name."""
    login = name
    number = 1
    while login in reserved:
        number += 1
        suffix = f".{number}"
        login = name[:80 - len(suffix)] + suffix
    return login


def effective_logins(data, scope, groups, identity):
    """! Build transient grants while leaving original roles, passwords and account records intact.

    @param data Locked or immutable workspace account snapshot.
    @param scope The target workspace's stable library key.
    @param groups Groups from the authenticated library home.
    @param identity Function giving the stable identifier for a stored local credential.
    @return Login names mapped to local or linked grants. Only owners bypass group restrictions.
    """
    result = {}
    policy = data.policy
    members = membership_grants(groups, dict(policy.grants))
    for login, record in data.records.items():
        if login in (data.local_owner, data.library_admin) or "ownerWorkspace" in record:
            result[login] = record
            continue
        if not record.get("enabled", True):
            continue
        grant = members.get(Principal(scope, login, identity(record)))
        if policy.grants and not grant:
            continue
        # An old direct session must not revive after enabling and then disabling group-only mode.
        if not policy.revision:
            result[login] = record
            continue
        stamp = record.get("accessStamp", "") + policy.revision
        role = record["role"]
        if grant:
            level, epoch = grant
            role, stamp = _ROLES[level], stamp + epoch
        result[login] = {**record, "role": role, "accessStamp": stamp}

    reserved = set(data.records)
    owner = data.owner(scope)
    for member, (level, epoch) in sorted(members.items()):
        if member.workspace == scope or member == owner:
            continue
        login = _available_login(member.username, reserved)
        reserved.add(login)
        result[login] = {"role": _ROLES[level], "ownerWorkspace": member.workspace,
                         "ownerUsername": member.username, "identity": member.identity,
                         "accessStamp": policy.revision + epoch}
    return result
