"""! Authorized access to a workspace repository and attachment storage."""

from threading import Lock

from ..attachments.store import MAX_ATTACHMENT_BYTES
from ..core.errors import WorkspaceError
from ..core.workspace import apply_action
from .accounts import Account, AccountStore, authorize, credentials_required


class LocalWorkspace:
    """! Protect the shared workspace command path for both local and remote actors.

    @param repository Underlying revision-aware workspace repository.
    @param accounts Workspace account store.
    @param account Authenticated identity, optional until the first admin is created.
    @param attachment_service Optional item attachment storage with list/add/download/rename/remove methods.
    """

    def __init__(self, repository, accounts: AccountStore, account: Account | None = None, attachment_service=None):
        self._repository = repository
        self.data_path = getattr(repository, "data_path", None)
        self.seed_path = getattr(repository, "seed_path", None)
        self._accounts = accounts
        self._actor = account
        self._actor_lock = Lock()
        self.attachments = None if attachment_service is None else _AuthorizedAttachments(attachment_service, self)

    @property
    def account_store(self):
        """! Supply the host account resolver to local sync workers only."""
        return self._accounts

    @property
    def account(self) -> Account:
        """! Return the live identity, or the unconfigured workspace's local owner."""
        # Background refreshes must never observe a partially rotated session.
        with self._actor_lock:
            return self._accounts.resolve(self._actor)

    def read_profile(self) -> Account:
        """! Fetch the authenticated account's latest private profile."""
        if self._actor is None:
            raise credentials_required()
        return self.account

    def save_profile(self, *, display_name: str | None = None, email: str | None = None,
                     avatar_png: bytes | None = None, current_password: str = "",
                     new_password: str | None = None) -> Account:
        """! Save personal settings and keep this session valid after a password change.

        @see AccountStore.save_profile for optional fields and password requirements.
        """
        with self._actor_lock:
            self._actor = self._accounts.save_profile(
                self._actor, display_name=display_name, email=email, avatar_png=avatar_png,
                current_password=current_password, new_password=new_password,
            )
            return self._actor

    def read(self):
        """! Load the current workspace snapshot after checking the session."""
        return self._read(self._repository.read)

    def read_if_changed(self, revision: int):
        """! Check the session on every poll. Return None if the revision is still current."""
        return self._read(self._repository.read_if_changed, revision)

    def _read(self, load, *args):
        role = self.account.role
        authorize(role, "read")
        snapshot = load(*args)
        if snapshot is not None and role == "view":
            # Never send host filesystem paths to a screen-only local or LAN session.
            items = [{key: value for key, value in item.items() if key != "documentLinks"}
                     if "documentLinks" in item else item for item in snapshot["items"]]
            return {**snapshot, "items": items}
        return snapshot

    def apply_action(self, action: dict, expected_revision: int):
        """! Authorize and execute an operation against one committed revision."""
        command = action.get("type") if isinstance(action, dict) else None

        def transform(snapshot):
            actor = self.account
            authorize(actor.role, command)
            if command == "deleteItem":
                target = next((item for item in snapshot["items"] if item["id"] == action.get("id")), None)
                if target is not None and action.get("confirmation") != target["key"]:
                    raise WorkspaceError(f"Type {target['key']} to confirm deletion.", code="confirmation_required")
            result = apply_action(snapshot, action)
            # A duplicate shortcut selection can leave the history unchanged.
            if self._actor is not None and len(result["activity"]) > len(snapshot["activity"]):
                result["activity"][0]["actor"] = actor.username
            return result

        authorize(self.account.role, command)
        return self._repository.transact(expected_revision, transform)

    def transact(self, expected_revision: int, transform):
        """! Allow the local administrator to replace the workspace during import."""
        authorize(self.account.role, "replaceWorkspace")

        def authorized_transform(snapshot):
            authorize(self.account.role, "replaceWorkspace")
            return transform(snapshot)

        return self._repository.transact(expected_revision, authorized_transform)

    def list_accounts(self):
        """! List the workspace's named accounts for an administrator."""
        return self._accounts.list_accounts(self._actor)

    def authorize_mail_settings(self):
        """! Recheck the identity allowed to edit this account store's mail route."""
        self._accounts.authorize_mail_settings(self._actor)

    def save_account(self, username: str, role: str, password: str | None = None, *, email: str | None = None):
        """! Add or edit a workspace account for an administrator."""
        return self._accounts.save_account(self._actor, username, role, password, email=email)

    def remove_account(self, username: str):
        """! Remove a workspace account for an administrator."""
        return self._accounts.remove_account(self._actor, username)


class _AuthorizedAttachments:
    """! Apply the workspace session policy before accessing attachment storage."""

    def __init__(self, service, workspace: LocalWorkspace):
        self._service = service
        self._workspace = workspace
        self.root = getattr(service, "root", None)
        self.max_bytes = getattr(service, "max_bytes", MAX_ATTACHMENT_BYTES)

    def list(self, item_id):
        authorize(self._workspace.account.role, "attachmentList")
        return self._service.list(item_id)

    def add(self, item_id, name, content):
        authorize(self._workspace.account.role, "attachmentAdd")
        return self._service.add(item_id, name, content)

    def download(self, item_id, attachment_id):
        authorize(self._workspace.account.role, "attachmentDownload")
        return self._service.download(item_id, attachment_id)

    def rename(self, item_id, attachment_id, name):
        """! Require write access for both local and network display name changes."""
        authorize(self._workspace.account.role, "attachmentRename")
        return self._service.rename(item_id, attachment_id, name)

    def remove(self, item_id, attachment_id):
        authorize(self._workspace.account.role, "attachmentRemove")
        return self._service.remove(item_id, attachment_id)
