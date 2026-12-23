"""! Discover and provision independent local workspaces without a UI dependency."""

import json
import re
from collections import Counter
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .collaboration.accounts import Account, AccountStore, OwnerLink, credentials_required
from .core import WorkspaceError, validate_snapshot
from .core.json_file import write_json_atomically
from .core.schema import is_bounded_text


def account_file(path: Path) -> Path:
    """! Locate the account store for a local workspace file."""
    return path.with_name(f"{path.name}.collaboration") / "accounts.json"


class WorkspaceLibrary:
    """! Keep an existing workspace and the new workspaces created alongside it.

    @param home Original desktop JSON file, including an explicit launcher destination.
    @param seed Template supplying only the workflow statuses for empty workspaces.
    """

    def __init__(self, home: Path, seed: Path):
        self.home = home.resolve()
        self.seed = seed.resolve()
        self.directory = self.home.with_name(f"{self.home.name}.workspaces")
        self._labels = {}
        self._owners = {}

    def identifier(self, path: Path) -> str:
        """! Return a stable selection independent of the editable display name."""
        return "" if path == self.home else path.parent.name

    def restore(self, identifier: str) -> Path:
        """! Fall back to the original file for a stale or invalid saved choice."""
        if isinstance(identifier, str) and re.fullmatch(r"[0-9a-f]{32}", identifier):
            path = self.directory / identifier / "workspace.json"
            if path.is_file() and account_file(path).is_file() and path.resolve() == path:
                return path
        return self.home

    def source_path(self, identifier: str) -> Path:
        """! Resolve only an existing library member, never a path from an account file."""
        path = self.restore(identifier)
        if self.identifier(path) != identifier or not path.is_file() or not account_file(path).is_file():
            raise WorkspaceError("The original workspace for this account is unavailable.", status=401)
        return path

    def accounts(self, path: Path) -> AccountStore:
        """! Provide credential resolution restricted to this library."""
        if path != self.home and self.source_path(self.identifier(path)) != path:
            raise WorkspaceError("The selected workspace is outside this library.")
        return AccountStore(
            account_file(path), source_store=lambda key: self.accounts(self.source_path(key)),
            library_home=path == self.home, workspace_key=self.identifier(path),
            check_removal=lambda name, identity: self.check_removal(OwnerLink(self.identifier(path), name, identity)),
            linked_keys=self._linked_keys,
        )

    def _linked_keys(self, principal: OwnerLink):
        """! Snapshot currently assigned destinations without acquiring nested account locks."""
        for path in self._paths():
            key = self.identifier(path)
            if key != principal.workspace and self.accounts(path).login_for(principal) is not None:
                yield key

    def authenticate(self, username: str, password: str, *, preferred: Path):
        """! Authenticate a typed ID inside this library before looking up any project names.

        @param preferred Last local selection, used only to order valid local candidates.
        @return The matching workspace path and its own live account.
        """
        def candidates():
            paths = sorted(self._paths(), key=lambda path: (path != preferred, self.identifier(path)))
            for path in paths:
                try:
                    yield path, self.accounts(path)
                except (OSError, WorkspaceError):
                    continue

        return AccountStore.authenticate_local(candidates(), username, password)

    def has_children(self):
        """! Check for other local account stores without reading any project names."""
        return any(path != self.home for path in self._paths())

    def check_removal(self, user: OwnerLink):
        """! Keep both administration paths from stranding personal workspaces or group assignments."""
        if any(user in group.members for group in self.accounts(self.home)._read().groups.values()):
            raise WorkspaceError("Remove this user from access groups before deleting their account.")
        for path in self._paths():
            if self.identifier(path) != user.workspace and self.accounts(path).owner_link() == user:
                raise WorkspaceError("Transfer this user's workspaces in Superuser before deleting the account.")

    def _identity(self, path, account):
        return self.accounts(path).identity(account, self.identifier(path))

    def _listed_access(self, path: Path, principal: OwnerLink) -> bool:
        """! Cache ownership only. Group-only destinations must also check the live library directory."""
        info = account_file(path).stat()
        stamp = info.st_mtime_ns, info.st_size, info.st_ino
        if path not in self._owners or self._owners[path][0] != stamp:
            data = self.accounts(path)._read()
            self._owners[path] = stamp, data.owner(self.identifier(path)), bool(data.policy.grants)
        _, owner, restricted = self._owners[path]
        return owner == principal or (restricted and self.accounts(path).login_for(principal) is not None)

    def login_for(self, current: Path, account: Account, target: Path) -> str | None:
        """! Return a target login only when this active credential can actually open it."""
        owner = self._identity(current, account)
        return self._unlocked_login(target, owner, account)

    def _unlocked_login(self, target, owner, account):
        store = self.accounts(target)
        login = store.login_for(owner)
        if login is not None:
            try:
                store.resolve(replace(account, username=login))
            except WorkspaceError as error:
                if error.status != 401:
                    raise
                return None
        return login

    def can_switch(self, current: Path, account: Account, target: Path) -> bool:
        """! Check membership for a live local account before offering instant activation."""
        return self.login_for(current, account, target) is not None

    def personal_choices(self, current: Path, account: Account):
        """! Keep a stable order as the user switches. Omit unrelated or broken stores."""
        owner = self._identity(current, account)
        if account.synced:
            return [(current, self._names([current])[current], True)]
        source = self.source_path(owner.workspace)
        allowed = []
        for path in self._paths():
            try:
                permitted = (self.accounts(source).local_access(owner) if path == source
                             else self._listed_access(path, owner))
                if permitted and (path == current or self._unlocked_login(path, owner, account) is not None):
                    allowed.append(path)
            except (OSError, WorkspaceError):
                if path == current:
                    raise
        return [(path, name, path == current)
                for path, name in self.choices(self.home, paths=allowed)]

    def _paths(self):
        """! Locate candidate stores without reading their project snapshots."""
        yield self.home
        for folder in self.directory.glob("*"):
            path = self.restore(folder.name)
            if path != self.home:
                yield path

    def _names(self, paths=None):
        # A personal list must not open unrelated projects to discover labels.
        names = {path: ("Original workspace" if path == self.home else self.identifier(path)[:8])
                 for path in (self._paths() if paths is None else paths)}
        for path in names:
            try:
                info = path.stat()
                stamp = info.st_mtime_ns, info.st_size, info.st_ino
                if path in self._labels and self._labels[path][0] == stamp:
                    names[path] = self._labels[path][1]
                    continue
                with path.open(encoding="utf-8-sig") as stream:
                    name = json.load(stream)["workspace"]["name"]
                if isinstance(name, str) and name.strip():
                    names[path] = name.strip()
                    self._labels[path] = stamp, names[path]
            except (OSError, ValueError, KeyError, TypeError, RecursionError):
                # A broken file must not prevent switching to a healthy workspace.
                continue
        return names

    def choices(self, selected: Path, *, paths=None) -> list[tuple[Path, str]]:
        """! Format permitted paths, or the full directory for library administration."""
        names = self._names(paths)
        counts = Counter(name.casefold() for name in names.values())
        choices = []
        for path, name in names.items():
            if counts[name.casefold()] > 1:
                name += f" ({self.identifier(path)[:8] or 'original'})"
            choices.append((path, name))
        return sorted(choices, key=lambda pair: (pair[0] != selected, pair[1].casefold()))

    def named_path(self, name: str) -> Path:
        """! Resolve an exact typed sign-in destination without exposing a directory.

        @param name Workspace label, including the short suffix for duplicate names.
        @return Library path. The caller must still authenticate against its account store.
        """
        matches = [path for path, label in self.choices(self.home)
                   if label.casefold() == name.strip().casefold()]
        if len(matches) != 1:
            raise credentials_required()
        return matches[0]

    def available_name(self, suggestion: str) -> str:
        """! Suggest a distinct, editable import name within the native input limit."""
        names = {name.casefold() for name in self._names().values()}
        suffix = ""
        number = 1
        while True:
            encoded = suggestion.strip().encode("utf-16-le", errors="replace")
            prefix = encoded[:2 * (80 - len(suffix))].decode("utf-16-le", errors="ignore").rstrip()
            if (prefix + suffix).casefold() not in names:
                return prefix + suffix
            suffix = " (copy)" if number == 1 else f" (copy {number})"
            number += 1

    def create(self, name: str, username: str, password: str, email: str = "", *, source=None) -> tuple[Path, Account]:
        """! Publish an empty or imported workspace and its new administrator together.

        @param source Optional open WorkspacePackage supplying a snapshot and live attachments.
        @return Final workspace path and the newly authenticated administrator.
        @throws WorkspaceError Invalid name, credentials, template or imported data.
        """
        def prepare(staged):
            return AccountStore(account_file(staged)).bootstrap(username, password, email)

        return self._publish(name, prepare, source)

    def create_for(self, name: str, current: Path, account: Account) -> tuple[Path, Account]:
        """! Create a personal workspace bound to the authenticated creator.

        @param current Workspace containing the active session.
        @param account Live local user. Only this user receives the new admin grant.
        """
        link = self._identity(current, account)
        if account.synced:
            raise WorkspaceError("Use a separate password to create a local workspace from a synced sign-in.")
        # Serialize publication with account deletion. A removal must see either
        # the published grant or an account that never created a workspace.
        original = self.accounts(self.source_path(link.workspace))
        with original._locked_data() as data:
            original._validated(data, replace(account, username=link.username), credential_only=True)
            return self._publish_owner(name, link, account)

    def _publish_owner(self, name, link: OwnerLink, actor=None):
        """! Publish a linked grant after the caller has authorized the original account."""
        def prepare(staged):
            target = account_file(staged)
            target.parent.mkdir(parents=True)
            record = {"role": "admin", "ownerWorkspace": link.workspace, "identity": link.identity}
            write_json_atomically(target, {"version": 1, "accounts": {link.username: record}})
            if actor is None:
                return None
            store = AccountStore(target, source_store=lambda key: self.accounts(self.source_path(key)))
            return store.resolve(replace(actor, username=link.username))

        return self._publish(name, prepare)

    def _publish(self, name, prepare_accounts, source=None):
        name = name.strip()
        if not name or not is_bounded_text(name, 80):
            raise WorkspaceError("Enter a workspace name of up to 80 characters.")
        if any(name.casefold() == other.casefold() for other in self._names().values()):
            raise WorkspaceError("A workspace with this name already exists. Choose a different name.")
        if source is None:
            with self.seed.open(encoding="utf-8-sig") as stream:
                template = json.load(stream)
            validate_snapshot(template)
            snapshot = {
                "version": 1, "revision": 0, "workspace": {"name": name},
                "statuses": template["statuses"], "members": [], "items": [], "activity": [], "nextItemNumber": 1,
            }
        else:
            original = source.snapshot
            snapshot = {**original, "workspace": {**original["workspace"], "name": name}}
        validate_snapshot(snapshot)
        self.directory.mkdir(parents=True, exist_ok=True)
        destination = self.directory / uuid4().hex
        # The staging area and final folder share a filesystem. A failed write
        # cannot leave a visible workspace without its administrator.
        with TemporaryDirectory(dir=self.directory, prefix=".creating-") as temporary:
            staged = Path(temporary) / "new" / "workspace.json"
            account = prepare_accounts(staged)
            write_json_atomically(staged, snapshot)
            if source is not None:
                source.restore_attachments(staged)
            staged.parent.rename(destination)
        published = destination / staged.name
        # The session was issued inside a temporary folder. Bind revocation to
        # the final store while preserving the exact grant used to create it.
        if account is not None and account._grant:
            account = replace(account, _grant=(account_file(published), account._grant[1]))
        return published, account
