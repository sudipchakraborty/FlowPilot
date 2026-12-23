"""! Restore the last authenticated desktop session without creating a sign-in dialog."""

import json
import os
from dataclasses import replace
from functools import partial
from hashlib import sha256

from .collaboration.lan_resume import lan_target, resume_lan
from .core import WorkspaceError


def local_scope(path):
    """! Match the per-workspace vault key used by previous FlowPilot releases."""
    return "local:" + os.path.normcase(str(path))


def account_key(library, path, account):
    """! A new account reusing a deleted username must not inherit automatic access."""
    owner = library.accounts(path).identity(account, library.identifier(path))
    return sha256(f"{owner.workspace}\0{owner.username}\0{owner.identity}".encode()).hexdigest()


class StartupSession:
    """! Bind a last destination to a credential held by the operating system.

    @param library Allowed workspace locations and owner identity resolver.
    @param settings Per-user preferences. Never contains a password or session token.
    @param key Library-specific settings key.
    @param vault Optional remembered sign-in adapter.
    @param synced Optional online verifier for a previously restored private project.
    """

    def __init__(self, library, settings, key, vault, *, synced=None):
        self.library = library
        self.settings = settings
        self.key = key
        self.vault = vault
        self.synced = synced
        self._active = None
        self.autofill = True

    def _read(self):
        if not self.settings.contains(self.key):
            return None  # Before automatic startup, only the selected workspace and vault existed.
        try:
            route = json.loads(self.settings.value(self.key, "", type=str))
        except (ValueError, TypeError, RecursionError):
            return {}
        return route if isinstance(route, dict) else {}

    def _save(self, route):
        self._active = route
        self.settings.setValue(self.key, json.dumps(route or {"kind": "manual"}))
        self.settings.sync()

    def sign_out(self):
        """! Persist the decision before closing, even if vault cleanup is unavailable."""
        self.autofill = False
        self._save(None)

    def activated(self, workspace, remembered):
        """! Carry an opt-in across linked workspaces, never to a different user.

        @param remembered True for a fresh vault save, False for opt-out, None for
            a restored session or an authorized workspace change without a new login.
        """
        route = None
        if remembered or (remembered is None and self._active):
            if getattr(workspace, "is_remote", False):
                target = lan_target(workspace)
                if target:
                    route = {"kind": "lan", "target": target, "username": workspace.account.username}
                    # A group login can move to a different person when membership changes.
                    scope = getattr(workspace, "document_scope", None)
                    if scope is not None:
                        route["documentScope"] = scope
            else:
                key = self.library.identifier(workspace.data_path)
                try:
                    identity = account_key(self.library, workspace.data_path, workspace.account)
                except (OSError, WorkspaceError):
                    identity = None
                if identity and remembered:
                    route = {"kind": "local", "workspace": key, "credential": key, "account": identity}
                elif identity and self._active and self._active.get("account") == identity:
                    route = {**self._active, "workspace": key}
        self._save(route)
        self.autofill = bool(route)

    def password_changed(self, workspace, username, password):
        """! Refresh the opted-in login at the password change destination only.

        A linked workspace may have opened with another workspace's credentials.
        When its password becomes independent, keep the opt-in by moving the
        startup route to this workspace's own vault entry. Leave the source intact.

        @param workspace Session that successfully changed its password.
        @param username Login at this destination, including any local alias.
        @param password New password, sent only to the vault.
        """
        route = self._active
        if not route or self.vault is None or not self.vault.available:
            return
        switched = False
        if getattr(workspace, "is_remote", False):
            if (route.get("target") != lan_target(workspace) or route.get("username") != username
                    or route.get("documentScope") != getattr(workspace, "document_scope", None)):
                return
            scope = f"lan:{workspace.fingerprint}"
        else:
            if route.get("workspace") != self.library.identifier(workspace.data_path):
                return
            try:
                actor = workspace.account
                identity = account_key(self.library, workspace.data_path, actor)
                if actor.username != username or identity != route["account"]:
                    return
            except WorkspaceError as error:
                raise OSError("Could not verify the saved sign-in.") from error
            scope = local_scope(workspace.data_path)
            switched = route["credential"] != route["workspace"]

        try:
            saved = self.vault.load(scope)
            # Only a remembered switch can create an entry in an empty slot.
            if ((saved is None and not switched)
                    or (saved is not None and saved[0].casefold() != username.casefold())):
                self.sign_out()
                return
            self.vault.save(scope, username, password)
        except OSError:
            self.sign_out()
            raise
        if switched:
            self._save({**route, "credential": route["workspace"]})

    def resume(self, path, services, *, explicit=False, wait_for=None):
        """! Return a freshly authenticated (workspace, local services) pair or None.

        A missing or inaccessible destination never selects a different account. A
        linked workspace uses the exact vault entry chosen at sign-in, even after
        multiple switches. Never copy the password to another workspace.
        """
        self.autofill = False
        if self.vault is None or not self.vault.available:
            return None
        # Read QSettings on its owner thread before dispatching file or network work.
        authenticate = partial(self._authenticate, path, services, self._read(), explicit)
        return wait_for(authenticate) if wait_for else authenticate()

    def _authenticate(self, path, services, route, explicit):
        key = self.library.identifier(path)
        if route is not None:
            if route.get("kind") == "lan" and not explicit:
                session = resume_lan(route.get("target"), self.vault, route.get("username"),
                                     document_scope=route.get("documentScope"))
                if session:
                    self._active = route
                    return session, None
                return None
            if route.get("kind") != "local" or route.get("workspace") != key:
                return None
        source = self.library.source_path(key if route is None else route.get("credential"))
        saved = self.vault.load(local_scope(source))
        if saved is None and route is None:
            # Older versions remembered the login where it was entered, before
            # switching to a new personal workspace. Never guess on a shared one.
            owner = self.library.accounts(path).sole_linked_owner()
            if owner is not None:
                source = self.library.source_path(owner.workspace)
                saved = self.vault.load(local_scope(source))
                if saved and saved[0] != owner.username:
                    return None
        if not isinstance(saved, tuple) or len(saved) != 2:
            return None
        store = self.library.accounts(source)
        if store._read().replica:
            if not self.synced or source != path:
                return None
            account = self.synced.resume(path, *saved)
        else:
            account = store.authenticate(*saved)
        identity = account_key(self.library, source, account)
        if route is not None and identity != route.get("account"):
            return None
        local = services(path)
        if source != path:
            login = self.library.login_for(source, account, path)
            if login is None:
                return None
            account = local.accounts.resolve(replace(account, username=login))
        self._active = {"kind": "local", "credential": self.library.identifier(source), "account": identity}
        return local.session(account), local
