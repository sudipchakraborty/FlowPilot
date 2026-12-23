"""! Local library administration. No network endpoint or password disclosure."""

from collections import Counter
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import replace
from hashlib import sha256
from secrets import token_hex

from ..collaboration.accounts import (
    ROLES, OwnerLink, _identity, _invalidate_code, _password, _recovery_email, _username,
    _verify_current_password,
)
from ..collaboration.profile import display_name_text
from ..core import JsonWorkspaceRepository, WorkspaceError
from ..core.repository import _read_json
from .models import Directory, Permission, Project, User, Workspace
from .groups import GroupAdministration
from .project_move import check_project, move_project


def _stale():
    return WorkspaceError("The selection has changed. Refresh Superuser and try again.", status=409)


def _original_admin(library, current, actor):
    """! Require a real home account even when the active window uses a linked login."""
    link = library.accounts(current).identity(actor, library.identifier(current))
    if link.workspace:
        raise WorkspaceError("Only the original library administrator can use Superuser.", status=403)
    return replace(actor, username=link.username)


def _grant(records, owner: OwnerLink):
    """! Pick a unique local login without replacing an unrelated same-name account."""
    login = owner.username
    grant = {"role": "admin", "ownerWorkspace": owner.workspace, "identity": owner.identity,
             "accessStamp": token_hex(16)}
    number = 1
    while login in records:
        number += 1
        suffix = f".{number}"
        login = owner.username[:80 - len(suffix)] + suffix
        grant["ownerUsername"] = owner.username
    records[login] = grant
    return login


def _permissions(workspace, data):
    """! Bind each checkbox to this workspace and its current permission generation."""
    if data.owner(workspace.key) != workspace.owner:
        raise _stale()
    rows = []
    for login, record in sorted(data.records.items()):
        protected = login in (data.local_owner, data.library_admin) or "ownerWorkspace" in record
        key = "\0".join((workspace.key, login, _identity(record), record.get("accessStamp", "")))
        rows.append(Permission(login, record["role"], record.get("enabled", True), protected,
                               sha256(key.encode()).hexdigest()))
    return tuple(rows)


def _user_record(data, key):
    record = data.records.get(key.username)
    if not record or "ownerWorkspace" in record or _identity(record) != key.identity:
        raise _stale()
    return record


def _profile(role, display_name, email):
    if role not in ROLES:
        raise WorkspaceError("Choose Admin, Editor or Viewer.")
    return {"role": role, "displayName": display_name_text(display_name), "email": _recovery_email(email)}


def _projects(items):
    """! Count all descendant rows once, including nested projects in their parents."""
    parents = {item["id"]: item["parentId"] for item in items}
    children = Counter(parents.values())
    counts = dict.fromkeys(parents, 1)
    leaves = [key for key in parents if not children[key]]
    while leaves:
        key = leaves.pop()
        parent = parents[key]
        if parent is not None:
            counts[parent] += counts[key]
            children[parent] -= 1
            if children[parent] == 0:
                leaves.append(parent)
    return tuple(Project(item["id"], item["key"], item["title"], counts[item["id"]])
                 for item in items if item["kind"] == "project")


class SuperuserService(GroupAdministration):
    """! Administer a single library from a freshly verified local session.

    @param library WorkspaceLibrary that defines the allowed paths and account stores.
    @param current Local workspace of the authenticated actor.
    @param actor Current signed-in account, never a name supplied in a form.
    @param password Current password for this one unlock. It is never retained.
    @param forget Optional callback(path, login) to remove a stale remembered sign-in.
    """

    def __init__(self, library, current, actor, password, *, forget=None):
        self.library = library
        self.admin = _original_admin(library, current, actor)
        self._forget = forget
        self.forget_failed = False
        self.changed_owners = set()
        with self._locked() as stores:
            _verify_current_password(stores[""][1].records[self.admin.username], password)

    @staticmethod
    def available(library, current, actor):
        """! Check menu visibility. Opening and all operations repeat authorization."""
        try:
            original = _original_admin(library, current, actor)
            store = library.accounts(library.home)
            with store._locked_data() as data:
                return store._validated(data, original).username == data.library_admin
        except (OSError, WorkspaceError):
            return False

    @contextmanager
    def _locked(self, *keys):
        """! Lock account stores in a fixed order and check the live administrator stamp."""
        with ExitStack() as guards:
            stores = {}
            for key in sorted({"", *keys}):
                store = self.library.accounts(self.library.source_path(key))
                data = guards.enter_context(store._locked_data())
                stores[key] = store, data
                if key == "":
                    live = store._validated(data, self.admin)
                    if live.username != data.library_admin or live.role != "admin":
                        raise WorkspaceError("Only the original library administrator can use Superuser.", status=403)
            yield stores

    def directory(self) -> Directory:
        """! Read only display values. Skip duplicate grants to the same original user."""
        users, workspaces = [], []
        with self._locked() as stores:
            for path, name in self.library.choices(self.library.home):
                key = self.library.identifier(path)
                data = self.library.accounts(path)._read() if key else stores[""][1]
                if data.replica:
                    continue  # Accounts and ownership belong to the publishing computer.
                # Snapshot files are atomically replaced. Never wait for a repository
                # lock while holding an account lock. The writer verifies revisions.
                snapshot = _read_json(path)
                projects = _projects(snapshot["items"])
                workspaces.append(Workspace(key, name, data.owner(key), snapshot["revision"], projects,
                                            data.policy.grants))
                for login, record in data.records.items():
                    if "ownerWorkspace" not in record:
                        users.append(User(OwnerLink(key, login, _identity(record)), name, record["role"],
                                          record.get("displayName", ""), record.get("email", ""),
                                          not key and login == data.library_admin, 0))
            groups = self._ordered_groups(stores[""][1])
        counts = Counter(workspace.owner for workspace in workspaces)
        return Directory(tuple(replace(user, owned=counts[user.key]) for user in users), tuple(workspaces), groups)

    def create_user(self, workspace: Workspace, username, role, display_name, email, password):
        """! Create a named account without allowing an accidental reset of an existing login."""
        login = _username(username)
        profile = _profile(role, display_name, email)
        with self._locked(workspace.key) as stores:
            store, data = stores[workspace.key]
            if login in data.records:
                raise WorkspaceError("This workspace already has that username.")
            if data.owner(workspace.key) != workspace.owner:
                raise _stale()
            data.records[login] = {**store._changed_record(role, _password(password)), **profile}
            store._write(data)

    def update_user(self, user: User, role, display_name, email):
        """! Update original profile and role without replacing credentials or the photo."""
        profile = _profile(role, display_name, email)
        key = user.key
        with self._locked(key.workspace) as stores:
            store, data = stores[key.workspace]
            old = _user_record(data, key)
            if (old["role"], old.get("displayName", ""), old.get("email", "")) != (
                    user.role, user.display_name, user.email):
                raise _stale()
            if role != "admin" and key.username in (data.library_admin, data.local_owner):
                raise WorkspaceError("The library administrator and local workspace owner need the Admin role.")
            record = store._changed_record(role, None, old) if old["role"] != role else dict(old)
            if profile["email"] != old.get("email", ""):
                _invalidate_code(record)
            record.update(profile)
            data.records[key.username] = record
            store._administrator_remains(data.records)
            store._write(data)

    def _clear_saved(self, path, login):
        if self._forget:
            try:
                self._forget(path, login)
            except OSError:
                self.forget_failed = True

    def reset_password(self, user: User, password):
        """! Rotate just the selected original login, keeping linked workspaces independent."""
        key = user.key
        with self._locked(key.workspace) as stores:
            store, data = stores[key.workspace]
            old = _user_record(data, key)
            old = store._before_password_change(key.username, old)
            data.records[key.username] = store._changed_record(old["role"], _password(password), old)
            store._write(data)
        self._clear_saved(self.library.source_path(key.workspace), key.username)

    def delete_user(self, user: User):
        """! Remove one original account only after verifying it no longer owns workspaces."""
        key = user.key
        with self._locked(key.workspace) as stores:
            store, data = stores[key.workspace]
            _user_record(data, key)
            if key.username == data.library_admin:
                raise WorkspaceError("The signed-in library administrator cannot be deleted.")
            if key.username == data.local_owner:
                raise WorkspaceError("Transfer this workspace to another user before deleting its owner.")
            self.library.check_removal(key)
            del data.records[key.username]
            store._administrator_remains(data.records)
            store._write(data)
        self._clear_saved(self.library.source_path(key.workspace), key.username)

    def permissions(self, workspace: Workspace) -> tuple[Permission, ...]:
        """! List only the selected workspace's logins, including the protected owner."""
        with self._locked(workspace.key) as stores:
            return _permissions(workspace, stores[workspace.key][1])

    def set_permissions(self, workspace: Workspace, original: tuple[Permission, ...], enabled: set[str]):
        """! Save a complete selection atomically, rejecting changed or recycled logins.

        @param original Rows displayed when editing began, including protected users.
        @param enabled All checked usernames, including the owner and library founder.
        """
        revoked = []
        with self._locked(workspace.key) as stores:
            store, data = stores[workspace.key]
            rows = _permissions(workspace, data)
            if rows != original:
                raise _stale()
            if not isinstance(enabled, (set, frozenset)) or not enabled <= {row.login for row in rows}:
                raise WorkspaceError("Select logins from this workspace.")
            if any(row.protected and row.login not in enabled for row in rows):
                raise WorkspaceError("Keep access for the workspace owner and library administrator.")
            changed = False
            for row in rows:
                allowed = row.login in enabled
                if row.enabled != allowed:
                    store._set_local_access(data.records[row.login], allowed)
                    changed = True
                    if not allowed:
                        revoked.append(row.login)
            if changed:
                store._administrator_remains(data.records)
                store._write(data)
        for login in revoked:
            self._clear_saved(self.library.source_path(workspace.key), login)

    def transfer_workspace(self, workspace: Workspace, recipient: User, *, revoke_previous=False):
        """! Replace one owner grant and optionally withdraw the previous local owner's permission.

        @param revoke_previous Disable the outgoing local owner in this workspace only.
            The library administrator always retains access to the home workspace.
        """
        key, target = workspace.key, recipient.key
        with self._locked(key, target.workspace) as stores:
            store, data = stores[key]
            previous = data.owner(key)
            if previous != workspace.owner:
                raise _stale()
            if previous == target:
                raise WorkspaceError("This user already owns the workspace.")
            record = _user_record(stores[target.workspace][1], target)
            old_login = next((n for n, r in data.records.items() if "ownerWorkspace" in r), None)
            if old_login:
                del data.records[old_login]
            elif revoke_previous and data.local_owner and data.local_owner != data.library_admin:
                old_login = data.local_owner
                store._set_local_access(data.records[old_login], False)
            if key == target.workspace:
                data.local_owner = target.username
                store._set_local_access(record, True)
                if record["role"] != "admin":
                    data.records[target.username] = store._changed_record("admin", None, record)
                login = target.username
            else:
                data.local_owner = None
                login = _grant(data.records, target)
            store._write(data)
        self.changed_owners.add(key)
        if old_login:
            self._clear_saved(self.library.source_path(key), old_login)
        return login

    def transfer_project(self, source: Workspace, project: Project, recipient: User,
                         destination: Workspace | None, new_name: str) -> int:
        """! Move into an existing owned workspace or a new one created for the recipient."""
        target = recipient.key
        with self._locked(source.key, target.workspace) as stores:
            _user_record(stores[target.workspace][1], target)
            if stores[source.key][1].owner(source.key) != source.owner or project not in source.projects:
                raise _stale()
            source_path = self.library.source_path(source.key)
            if destination is None:
                check_project(_read_json(source_path), project.id, source.revision)
                path, _ = self.library._publish_owner(new_name, target)
                key, revision = self.library.identifier(path), 0
            else:
                key, revision = destination.key, destination.revision
                path = self.library.source_path(key)
                if destination.owner != target or source.key == key:
                    raise WorkspaceError("Choose a different workspace owned by the selected user.")

        @contextmanager
        def authorize():
            with self._locked(source.key, key, target.workspace) as stores:
                _user_record(stores[target.workspace][1], target)
                if stores[key][1].owner(key) != target or stores[source.key][1].owner(source.key) != source.owner:
                    raise _stale()
                yield

        try:
            return move_project(source_path, path, project.id, source_revision=source.revision,
                                destination_revision=revision, authorize=authorize)
        except (WorkspaceError, OSError, ValueError):
            if destination is None:
                # Withdraw only our unchanged, empty destination. A committed copy or
                # any concurrent edit must survive even if source rollback failed.
                repo = JsonWorkspaceRepository(path, None)
                with suppress(WorkspaceError, OSError), repo._locked(), self._locked(key) as stores:
                    data = stores[key][1]
                    snapshot = repo._load()
                    if (not snapshot["revision"] and not snapshot["items"] and data.owner(key) == target
                            and len(data.records) == 1):
                        path.rename(path.with_name("unpublished.json"))
            raise
