"""! Reauthenticated management of shared groups and workspace-specific access rules."""

from dataclasses import replace
from secrets import token_hex

from ..collaboration.accounts import OwnerLink, _identity
from ..collaboration.group_grants import effective_logins
from ..core import WorkspaceError
from ..group_access import AccessGroup, GroupPolicy, LEVELS, group_name, updated_group


def _stale():
    return WorkspaceError("Access settings changed. Refresh the directory and try again.", status=409)


def _policy(workspace, data, home):
    """! Bind an edit to the selected owner, group membership and local grants."""
    if data.owner(workspace.key) != workspace.owner:
        raise _stale()
    groups = tuple(sorted((g.id, g.revision) for g in home.groups.values()))
    accounts = tuple(sorted((name, _identity(r), r.get("accessStamp", "")) for name, r in data.records.items()))
    context = (workspace.key, workspace.owner, groups, accounts)
    return replace(data.policy, context=context)


def _validate_grants(grants, home):
    if (not isinstance(grants, dict) or not grants.keys() <= home.groups.keys()
            or any(level not in LEVELS for level in grants.values())):
        raise WorkspaceError("Choose an existing group and grant View, Read or Write access.")
    return tuple(sorted(grants.items()))


class GroupAdministration:
    """! Group operations supplied with the host service's live administrator lock and library.

    The library home owns one directory. All writers lock it first. Each target
    stores only its own policy, so a membership edit requires one atomic write.
    """

    @staticmethod
    def _ordered_groups(home):
        return tuple(sorted(home.groups.values(), key=lambda group: group.name.casefold()))

    def groups(self) -> tuple[AccessGroup, ...]:
        """! Return a password-free directory for authorized administration."""
        with self._locked() as stores:
            return self._ordered_groups(stores[""][1])

    def save_group(self, original, name, members) -> AccessGroup:
        """! Create or edit a group after verifying every selected identity.

        @param original Immutable row from the last load, or None to create a group.
        @param name Unique library-wide name.
        @param members Complete set of original account identities, never just usernames.
        """
        try:
            name = group_name(name)
        except ValueError as error:
            raise WorkspaceError(str(error)) from None
        if (not isinstance(members, (set, frozenset))
                or any(not isinstance(member, OwnerLink) for member in members)):
            raise WorkspaceError("Select users from this library.")
        with self._locked(*(member.workspace for member in members)) as stores:
            store, home = stores[""]
            if original is not None and (not isinstance(original, AccessGroup)
                                         or home.groups.get(original.id) != original):
                raise _stale()
            if any(g != original and g.name.casefold() == name.casefold() for g in home.groups.values()):
                raise WorkspaceError("This group name is already in use.")
            for member in members:
                record = stores[member.workspace][1].records.get(member.username)
                if not record or "ownerWorkspace" in record or _identity(record) != member.identity:
                    raise _stale()
            if original and (original.name, original.members) == (name, members):
                return original
            group = updated_group(original, name, members)
            home.groups[group.id] = group
            store._write(home)
            return group

    def delete_group(self, group: AccessGroup):
        """! Require explicit removal of every workspace assignment before deleting a group."""
        with self._locked() as stores:
            store, home = stores[""]
            if not isinstance(group, AccessGroup) or home.groups.get(group.id) != group:
                raise _stale()
            for path in self.library._paths():
                data = home if path == self.library.home else self.library.accounts(path)._read()
                if group.id in dict(data.policy.grants):
                    raise WorkspaceError("Remove this group from workspace access rules before deleting it.")
            del home.groups[group.id]
            store._write(home)

    def group_policy(self, workspace) -> GroupPolicy:
        """! Read the selected workspace's group policy and conflict detection context."""
        with self._locked(workspace.key) as stores:
            return _policy(workspace, stores[workspace.key][1], stores[""][1])

    def group_logins(self, workspace, grants) -> dict[OwnerLink, str]:
        """! Preview actual sign-in aliases with the same resolver used by the LAN and desktop."""
        with self._locked(workspace.key) as stores:
            home, data = stores[""][1], stores[workspace.key][1]
            _policy(workspace, data, home)
            candidate = replace(data, policy=GroupPolicy(_validate_grants(grants, home)))
            rows = effective_logins(candidate, workspace.key, home.groups.values(), _identity)
            return {OwnerLink(record.get("ownerWorkspace", workspace.key), record.get("ownerUsername", login),
                              _identity(record)): login for login, record in rows.items()}

    def set_group_policy(self, workspace, original: GroupPolicy, grants: dict[str, str]):
        """! Save one group-only policy. Empty grants restore saved individual roles.

        @param workspace Selected workspace from the authenticated directory.
        @param original Snapshot returned by group_policy before editing.
        @param grants Map from selected group IDs to permissions. Group roles never grant administration.
        """
        with self._locked(workspace.key) as stores:
            store, data = stores[workspace.key]
            home = stores[""][1]
            current = _policy(workspace, data, home)
            if current != original:
                raise _stale()
            selection = _validate_grants(grants, home)
            if current.grants == selection:
                return
            if not workspace.owner:
                raise WorkspaceError("Assign an owner before restricting this workspace.")
            data.policy = GroupPolicy(selection, token_hex(16))
            store._write(data)
