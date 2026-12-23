"""! Discover authorized private projects and materialize a local copy on first sign-in."""

import hashlib
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from ..collaboration.accounts import AccountStore, credentials_required
from ..core import WorkspaceError
from ..core.json_file import write_json_atomically
from ..core.repository import _acquire_lock, _release_lock
from ..workspace_library import account_file
from ..workspace_package import open_workspace_package
from .credentials import GitHubCredentials, git_login
from .engine import SyncConfig, SyncEngine, state_directory
from .grants import verify_login
from .remote import GitHubRemote, validate_target
from .replica import issue_session
from .snapshot import digest_package


def _target(config):
    return config.repository.casefold(), config.key


@contextmanager
def _provision_lock(directory):
    """! Serialize first downloads across concurrent sign-in windows on this PC."""
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".sign-in.lock").open("a+b") as stream:
        _acquire_lock(stream)
        try:
            yield
        finally:
            _release_lock(stream)


class SyncedSignIn:
    """! Authenticate inside a configured private repository without uploading during sign-in.

    @param library The current desktop library. Each downloaded project gets an isolated child.
    @param remote_factory A repository, workspace key and GitHub credential provider create a remote.
    @param credentials_factory Per-workspace credential vault adapter.
    """

    def __init__(self, library, *, remote_factory=GitHubRemote, credentials_factory=GitHubCredentials):
        self.library = library
        self.remote_factory = remote_factory
        self.credentials_factory = credentials_factory

    def _settings(self):
        for path in self.library._paths():
            try:
                config = SyncConfig.load(state_directory(path))
            except (OSError, TypeError, ValueError):
                continue
            if config and config.enabled:
                yield path, config

    def configured(self):
        """! Never contact GitHub automatically on an unconfigured machine."""
        return next(self._settings(), None) is not None

    def credentials(self, path, repository):
        """! Prefer this workspace's vault, then a configured login for the same private repo.

        Never copy tokens into settings or between vault entries.
        """
        def load():
            token = self.credentials_factory(path, repository).saved_token()
            if token:
                return token
            for other, config in self._settings():
                if other != path and config.repository.casefold() == repository.casefold():
                    token = self.credentials_factory(other, repository).saved_token()
                    if token:
                        return token
            return git_login()
        return load

    def resume(self, path, username, password):
        """! Recheck a remembered sign-in against its original key, never search for another."""
        config = SyncConfig.load(state_directory(path))
        if not config or not config.enabled or self.library.accounts(path)._read().replica != _target(config):
            raise credentials_required()
        return self.open(username, password, config.repository, config.key, required_path=path)[1]

    def open(self, username, password, repository="", key="", token="", *, required_path=None):
        """! Verify the typed password locally, then fetch only the matching workspace.

        @return A library path and session bound to that path.
        @throws WorkspaceError No matching active account, unsupported legacy package or unavailable GitHub.
        """
        try:
            return self._find(username, password, repository, key, token, required_path)
        except WorkspaceError:
            raise
        except Exception:
            # OS, vault and network exceptions can contain paths and credentials.
            raise WorkspaceError("Could not open the synced workspace. Check GitHub access and local storage.") from None

    def _find(self, username, password, repository, key, token, required_path):
        settings = list(self._settings())
        if token and not repository:
            raise WorkspaceError("Enter the private repository for this GitHub token.")
        try:
            validate_target(repository or "saved/repository", key or "search")
        except ValueError as error:
            raise WorkspaceError(str(error)) from None
        repositories = {config.repository.casefold(): config.repository for _, config in settings}
        if repository:
            repositories = {repository.casefold(): repository}
        if not repositories:
            raise WorkspaceError("Enter your private GitHub repository in owner/name format.")
        legacy = found = False
        failure = None
        for repo in repositories.values():
            path = next((p for p, c in settings if _target(c) == (repo.casefold(), key)), self.library.home)
            auth = (lambda: token) if token else self.credentials(required_path or path, repo)
            try:
                catalog = self.remote_factory(repo, key or "search", auth).catalog()
            except WorkspaceError as error:
                failure = error
                continue
            keys = [key] if key else sorted(catalog)
            if len(keys) > 32:
                raise WorkspaceError("Enter the workspace key to search this large repository.")
            for candidate in keys:
                if candidate not in catalog:
                    continue
                found = True
                package, directory = catalog[candidate]
                if not directory:
                    legacy = True
                    continue
                config = SyncConfig(repo, candidate)
                remote = self.remote_factory(repo, candidate, auth)
                try:
                    with TemporaryDirectory() as temporary:
                        file = Path(temporary) / "signins.json"
                        remote.signins().fetch(directory, file)
                        grant = verify_login(file.read_bytes(), repo, candidate, username, password)
                except WorkspaceError as error:
                    if error.status != 401:
                        failure = error
                    continue
                # Once authenticated, never fall through to an unrelated repository.
                return self._restore(config, grant, remote, package, directory, token, required_path)
        if failure:
            raise failure
        if key and not found:
            raise WorkspaceError("No project found for this workspace key in the private repository.")
        if legacy:
            raise WorkspaceError("No matching sign-in. For older projects, enable sign-in sharing in "
                                 "Edit → Project sync on the original computer and select Save and sync.")
        raise credentials_required()

    def _restore(self, config, grant, remote, package, directory, token, required_path):
        target = _target(config)
        root = self.library.directory
        with _provision_lock(root):
            matches = []
            for path, saved in self._settings():
                if _target(saved) != target:
                    continue
                if saved.share_signins:
                    raise WorkspaceError("This computer manages this workspace. Use its local sign-in.")
                # A previously configured independent copy may have local-only
                # edits or accounts. Never grant access to it based on a remote login.
                if self.library.accounts(path)._read().replica == target:
                    matches.append(path)
            if len(matches) > 1 or (required_path and matches != [required_path]):
                raise WorkspaceError("Check this computer’s workspace sync settings before signing in.")
            if matches:
                path = matches[0]
                store = self.library.accounts(path)
                if remote.catalog().get(config.key, (None, None))[1] != directory:
                    raise WorkspaceError("Workspace access changed. Sign in again.")
                actor = issue_session(store, config, grant)
                if token:
                    self.credentials_factory(path, config.repository).save(token)
                return path, actor
            # The destination is derived locally. Neither a project label nor an archive entry
            # can choose a filesystem path or overwrite a different workspace.
            identifier = hashlib.sha256("/".join(target).encode("utf-8")).hexdigest()[:32]
            path = root / identifier / "workspace.json"
            if path.parent.exists():
                raise WorkspaceError("The local copy needs its original sync settings. Check this PC’s library.")
            with TemporaryDirectory(dir=root, prefix=".opening-") as temp:
                archive = Path(temp) / "incoming.flowpilot"
                remote.fetch(package, archive)
                digest = digest_package(archive)
                staged = Path(temp) / "staged" / path.name
                staged.parent.mkdir()
                with open_workspace_package(archive) as source:
                    write_json_atomically(staged, source.snapshot)
                    source.restore_attachments(staged)
                if remote.catalog().get(config.key) != (package, directory):
                    raise WorkspaceError("The synced workspace changed while opening. Sign in again.")
                issue_session(AccountStore(account_file(staged)), config, grant, creating=True)
                engine = SyncEngine(path, config, remote)
                config.save(engine.directory)
                engine._commit(digest, package, None, "downloaded")
                if token:
                    self.credentials_factory(path, config.repository).save(token)
                staged.parent.rename(path.parent)
            store = self.library.accounts(path)
            return path, issue_session(store, config, grant)
