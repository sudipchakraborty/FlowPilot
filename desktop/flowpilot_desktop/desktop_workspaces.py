"""! Bind authenticated workspaces to the native desktop window and its services."""

import os
from contextlib import ExitStack
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtWidgets import QDialog, QMessageBox

from .administration.dialog import SuperuserDialog
from .administration.service import SuperuserService
from .administration.unlock import UnlockDialog
from .app import WorkspaceWindow
from .attachments.store import attachment_root
from .collaboration.accounts import AccountStore, permits
from .collaboration.recovery import LinkedRecovery, PasswordRecovery
from .collaboration.service import LanWorkspaceHost
from .collaboration.workspace import LocalWorkspace
from .connections import CollaborationPane, SignInDialog
from .core import JsonWorkspaceRepository, WorkspaceError
from .create_workspace_dialog import CreateWorkspaceDialog
from .git_sync.controller import SyncController
from .git_sync.sign_in import SyncedSignIn
from .git_sync.snapshot import LocalAttachments
from .library_recovery import LibraryRecovery
from .notifications import NotificationService
from .notifications.recovery import RecoveryEmail
from .operation_progress import OperationProgress
from .startup_session import StartupSession, account_key, local_scope
from .workspace_library import WorkspaceLibrary, account_file


def _settings_key(location):
    return sha256(location.encode("utf-8")).hexdigest()


def _recovery(accounts, notifications, identity=None):
    email = RecoveryEmail(notifications.settings, credentials=notifications.credentials)
    return PasswordRecovery(accounts, email.send_code, require_delivery=email.require_available, identity=identity)


class LocalServices:
    """! Keep all file-backed services and the credential scope tied to one path.

    @param path Local workspace JSON file.
    @param initial_source Optional source for the launcher's first-time import.
    @param library Optional library for resolving an owner's original sign-in.
    """

    def __init__(self, path: Path, initial_source=None, *, library=None):
        self.key = os.path.normcase(str(path))
        self.scope = local_scope(path)
        self.repository = JsonWorkspaceRepository(path, initial_source)
        self.accounts = library.accounts(path) if library else AccountStore(account_file(path))
        self.attachments = LocalAttachments(self.repository)
        self.notifications = NotificationService(path, self.repository.read)
        self.recovery = _recovery(self.accounts, self.notifications)
        self.owner_login, self.owner = self.accounts.linked_owner() if library else (None, None)
        if self.owner:
            try:
                source = library.source_path(self.owner.workspace)
            except WorkspaceError:
                # Independent team accounts can still sign in if the original is offline.
                self.owner_login = self.owner = None
                return
            self._original = JsonWorkspaceRepository(source, None)
            self._original_accounts = library.accounts(source)
            self._original_notifications = NotificationService(source, self._original.read)
            self.recovery = LinkedRecovery(
                self.owner_login,
                _recovery(self.accounts, self._original_notifications, self.owner.identity),
                self.recovery, validate_owner=self._validate_owner,
            )

    def _validate_owner(self):
        """! Invalidate an old mail route after ownership is transferred."""
        if not self.owner or self.accounts.linked_owner() != (self.owner_login, self.owner):
            raise WorkspaceError("Workspace ownership changed. Reopen this workspace to use the current settings.")

    def owner_mail_settings(self, workspace):
        """! Open and save the owner's mail settings only with admin rights in both workspaces."""
        def authorize():
            self._validate_owner()
            actor = workspace.account
            if (actor.username != self.owner_login or actor.role != "admin"
                    or self._original_accounts.resolve(replace(actor, username=self.owner.username)).role != "admin"):
                raise WorkspaceError("Ask an administrator of your original workspace to configure recovery email.")
            self._original_accounts.authorize_mail_settings(replace(actor, username=self.owner.username))

        authorize()
        return self._original_notifications, self._original.read(), authorize

    def session(self, account):
        """! Bind an authenticated identity to this workspace alone."""
        return LocalWorkspace(self.repository, self.accounts, account, self.attachments)

    def host(self):
        """! Build the optional LAN host without starting network sharing."""
        return LanWorkspaceHost(
            self.repository, self.accounts, self.accounts.path.parent, self.attachments,
            on_workspace_change=self.notifications.wake, password_recovery=self.recovery,
        )


class DesktopWorkspaces:
    """! Coordinate sign-in, activation and cleanup across native desktop windows.

    @param library Directory of local workspaces for this launch.
    @param initial_source Snapshot used only if the original file needs initialization.
    @param settings_factory Provide independent QSettings objects for workspace preferences.
    @param remember Optional saved sign-in adapter.
    @param restore Whether to select the last active workspace on startup.
    @param protected_paths Other application files that user exports may not overwrite.
    @param launch_arguments Relaunch flags for the interactive app. Omit for offline embedding.
    @param synced Optional per-library discovery and remote sign-in service.
    """

    def __init__(self, library: WorkspaceLibrary, initial_source: Path, *, settings_factory=QSettings,
                 remember=None, restore=True, protected_paths=(), icon=None, launch_arguments=None, synced=None):
        self.library = library
        self.initial_source = initial_source
        self._settings_factory = settings_factory
        self._preferences = settings_factory()
        library_key = _settings_key(os.path.normcase(str(library.home)))
        self._selection_key = "activeWorkspace/" + library_key
        self.synced = synced or SyncedSignIn(library)
        self._startup = StartupSession(library, self._preferences, "startupSession/" + library_key, remember,
                                       synced=self.synced)
        selected = self._preferences.value(self._selection_key, "", type=str) if restore else ""
        self.active_path = library.restore(selected)
        self._selection_missing = selected != library.identifier(self.active_path)
        self._explicit_launch = not restore
        self._remember = remember
        self._icon = icon
        self._protected = (
            *protected_paths, library.seed, initial_source, library.home, library.directory,
            account_file(library.home).parent, attachment_root(library.home),
            library.home.with_name(f"{library.home.name}.lock"),
            library.home.with_name(f"{library.home.name}.notifications.sqlite3"),
        )
        self.window = None
        self._host = None
        self._resources = ExitStack()
        self._signing_out = False
        self._updates = None
        if launch_arguments is not None:
            from .updater.ui import UpdateController
            self._updates = UpdateController(launch_arguments, self._can_leave)

    def _services(self, path):
        if path != self.library.home and self.library.restore(self.library.identifier(path)) != path:
            raise WorkspaceError("This workspace is no longer available. Choose another workspace.")
        return LocalServices(path, self.initial_source if path == self.library.home else None, library=self.library)

    def _resume(self, local):
        """! Revalidate both sides against the same live user. Never infer access by username."""
        if self.window is None or self.window.workspace_path is None:
            return None
        actor = self.window.repository.account
        login = self.library.login_for(self.window.workspace_path, actor, local.repository.data_path)
        if login is None:
            return None
        return local.session(local.accounts.resolve(replace(actor, username=login)))

    def startup(self, opening=None):
        """! Try the last saved sign-in before constructing any login controls."""
        try:
            if not self._selection_missing and not self._signing_out:
                if opening:
                    opening.set_stage("Checking your saved sign-in…")
                session = self._startup.resume(
                    self.active_path, self._services, explicit=self._explicit_launch,
                    wait_for=opening.wait_for if opening else None,
                )
                if session is not None:
                    self._activate(*session, opening=opening)
                    return True
        except (OSError, ValueError, WorkspaceError):
            # An unavailable host, changed account or invalid password requires
            # interaction. Do not retry a different saved identity automatically.
            pass
        self._startup.autofill = False
        return self.sign_in(self.active_path, opening=opening)

    def sign_in(self, path, *, opening=None):
        """! Keep any current window active until a new sign-in and read succeed."""
        switching = self.window is not None
        if opening:
            opening.set_stage("Preparing sign-in…")
        # A targeted launch stays bound to its named file. On an ordinary launch,
        # users can also restore a private project before creating a local account.
        current = (self.window.workspace_path or self.library.home) if switching else self.active_path
        searchable = not self._explicit_launch and path == current
        automatic = searchable and self.library.has_children()
        local = None if automatic else self._services(path)
        if searchable and not automatic and local.accounts.has_accounts() and self.synced.configured():
            automatic = True

        def authenticate_local(username, password, *remote):
            nonlocal local
            target, actor = self._check_login(dialog, path, username, password, *remote)
            local = self._services(target)
            return local.session(local.accounts.resolve(actor)), local.scope

        dialog = SignInDialog(
            local.accounts if local else None, local.session if local else None, self.window,
            remembered_sign_in=self._remember, local_scope=local.scope if local else None,
            local_recovery=local.recovery if local else LibraryRecovery(self.library, self._services),
            switching=switching, autofill=False,
            authenticate_local=authenticate_local if automatic else None,
            authenticate_synced=authenticate_local if searchable else None,
        )
        try:
            if opening:
                opening.hide()
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return False
            workspace = dialog.session
            self._activate(workspace, local if isinstance(workspace, LocalWorkspace) else None,
                           remembered=dialog.remembered, opening=opening)
            return True
        finally:
            dialog.deleteLater()

    def _check_login(self, dialog, preferred, username, password, *remote):
        """! Local credentials take priority. Explicit remote requests skip that search."""
        def authenticate():
            if not remote:
                try:
                    return self.library.authenticate(username, password, preferred=preferred)
                except WorkspaceError as error:
                    if error.status != 401 or not self.synced.configured():
                        raise
            return self.synced.open(username, password, *remote)

        progress = OperationProgress("Signing in", dialog)
        delay = QTimer(progress)
        delay.setSingleShot(True)
        delay.timeout.connect(lambda: progress.set_stage("Checking access to your workspaces…"))
        visible = dialog.isVisible()
        dialog.setEnabled(False)
        delay.start(350)
        try:
            result = progress.wait_for(authenticate)
        finally:
            delay.stop()
            progress.hide()
            progress.deleteLater()
            dialog.setEnabled(True)
        if visible and not dialog.isVisible():
            raise WorkspaceError("Sign-in canceled.")
        return result

    def workspace_choices(self):
        """! List only live grants for the account on this computer, including aliases."""
        window = self.window
        if window is None or window.workspace_path is None or window._session_invalid:
            return []
        try:
            return self.library.personal_choices(window.workspace_path, window.repository.account)
        except (OSError, WorkspaceError):
            return []

    def _can_leave(self):
        if self._host is None or self._host.port is None:
            return True
        buttons = QMessageBox.StandardButton
        return QMessageBox.question(
            self.window, "Stop sharing on LAN?",
            "Switching workspaces will disconnect other users from this host. Continue?",
            buttons.Yes | buttons.No, buttons.No,
        ) == buttons.Yes

    def create_workspace(self):
        """! Name a workspace under this local user and switch to it immediately."""
        if not self._can_leave():
            return
        try:
            current = self.window.workspace_path
            if current is None:
                raise WorkspaceError("Sign in on this computer to create a personal workspace.")
            account = self.window.repository.account

            def independent(name, username, password, email):
                # The source session may have expired while the dialog was open.
                self.library.accounts(current).resolve(account)
                return self.library.create(name, username, password, email)

            dialog = CreateWorkspaceDialog(
                lambda name: self.library.create_for(name, current, account), self.window, username=account.username,
                independent=independent, separate=account.separate_login or account.synced,
            )
            try:
                if dialog.exec() != QDialog.DialogCode.Accepted:
                    return
                path, account = dialog.created
            finally:
                dialog.deleteLater()
            local = self._services(path)
            self._activate(local.session(account), local, initial_theme=self.window.theme)
        except (OSError, ValueError, WorkspaceError) as error:
            QMessageBox.warning(self.window, "Unable to activate workspace", str(error))

    def activate_import(self, path, account, preferences):
        """! Activate a newly imported local workspace and apply its own display preferences."""
        local = self._services(path)
        self._activate(local.session(account), local)
        self.window._restore_preferences(preferences)
        self.window.statusBar().showMessage(f"Imported {self.window.snapshot['workspace']['name']} as a new workspace.", 8000)

    def make_active(self, path):
        """! Preselect a different local workspace from the Make active menu."""
        if path != self.window.workspace_path:
            self.switch_workspace(path=path)

    def switch_workspace(self, *, path=None):
        """! Choose a local or LAN workspace without ending the current session on cancel."""
        if not self._can_leave():
            return
        try:
            if path is not None:
                if not any(candidate == path for candidate, _, _ in self.workspace_choices()):
                    raise WorkspaceError("This workspace is unavailable for the current account.", status=403)
                local = self._services(path)
                session = self._resume(local)
                if session is None:
                    raise WorkspaceError("Workspace access has changed. Sign in again.", status=403)
                self._activate(session, local)
                return
            self.sign_in(self.window.workspace_path or self.library.home)
        except (OSError, ValueError, WorkspaceError) as error:
            QMessageBox.warning(self.window, "Unable to activate workspace", str(error))

    def _sign_out(self):
        if self._can_leave():
            self._end_session()

    def _end_session(self):
        """! A normal window close keeps the opt-in. Explicit logout clears it."""
        self._startup.sign_out()
        self._signing_out = True
        if self._remember is not None and self._remember.available:
            try:
                workspace = self.window.repository
                for scope, login in self._login_scopes(workspace, workspace.account.username):
                    saved = self._remember.load(scope)
                    if saved and saved[0].casefold() == login.casefold():
                        self._remember.forget(scope)
            except OSError:
                QMessageBox.warning(self.window, "Sign out",
                                    "Automatic sign-in is off. Windows could not remove a saved login.")
            except WorkspaceError:
                # Revoked accounts, including a superuser who just reset their own
                # password, can no longer enumerate their linked workspaces.
                pass
        self.window.close()

    def _login_scopes(self, workspace, username):
        """! Enumerate the current login and aliases for this same authenticated user."""
        if getattr(workspace, "is_remote", False):
            yield f"lan:{workspace.fingerprint}", username
            return
        yield local_scope(workspace.data_path), username
        actor = workspace.account
        for path, _, active in self.library.personal_choices(workspace.data_path, actor):
            if not active:
                login = self.library.login_for(workspace.data_path, actor, path)
                if login is not None:
                    yield local_scope(path), login

    def _forget_login(self, path, username):
        """! Retire only a saved login for the account that was removed or reset."""
        if self._remember is not None and self._remember.available:
            scope = local_scope(path)
            saved = self._remember.load(scope)
            if saved and saved[0].casefold() == username.casefold():
                self._remember.forget(scope)

    def open_superuser(self, *, workspaces=False):
        """! Reauthenticate locally before opening administration, then refresh affected views."""
        window = self.window
        path = window.workspace_path
        if path is None or window._session_invalid:
            return

        def unlock(password):
            return SuperuserService(self.library, path, window.repository.account, password, forget=self._forget_login)

        prompt = UnlockDialog(unlock, window)
        try:
            if prompt.exec() != QDialog.DialogCode.Accepted:
                return
            service = prompt.service
        finally:
            prompt.deleteLater()
        dialog = SuperuserDialog(service, window, workspaces=workspaces)
        try:
            dialog.exec()
            if service.forget_failed:
                QMessageBox.warning(window, "Remember sign-in",
                                    "Windows could not remove a saved sign-in. Enter the new credentials next time.")
            if dialog.sign_in_required:
                self._end_session()
                return
        finally:
            dialog.deleteLater()
        try:
            # A transferred personal workspace can revoke the current grant. Return
            # to the original account without reopening a revoked workspace.
            if path != self.library.home and self.library.identifier(path) in service.changed_owners:
                home = self._services(self.library.home)
                self._activate(home.session(home.accounts.resolve(service.admin)), home)
                return
            actor = window.repository.account
            window._set_profile(actor)
            window.show_workspace_choices(self.library.personal_choices(path, actor))
            window.reload()
        except (OSError, ValueError, WorkspaceError) as error:
            QMessageBox.warning(window, "Unable to refresh library", str(error))

    def _activate(self, workspace, local, *, initial_theme="system", remembered=None, opening=None):
        host = local.host() if local else None
        # A View login must not trigger workspace transfers or send scheduled emails.
        allow_transfers = local is not None and permits(workspace.account.role, "export")
        notifications = local.notifications if allow_transfers else None

        def update_remembered_password(username, password):
            """! Keep the saved sign-in and startup destination together."""
            self._startup.password_changed(workspace, username, password)

        def connection_label():
            if host is None:
                return f"LAN · {workspace.host}:{workspace.port}"
            return f"Hosting · {host.port}" if host.port is not None else "On this computer"

        with ExitStack() as resources:
            if local:
                resources.callback(host.stop)
                resources.callback(local.notifications.stop)
            else:
                resources.callback(workspace.close)
            settings = self._settings_factory()
            settings.beginGroup("workspaces/" + _settings_key(local.key if local else workspace.fingerprint))
            # The first read can create the home file that personal_choices needs.
            if opening:
                opening.set_stage("Reading workspace data…" if local else "Loading workspace data from the LAN host…")
                snapshot = opening.wait_for(workspace.read)
                if local:
                    opening.set_stage("Loading your workspace list…")
                    choices = opening.wait_for(self.library.personal_choices, workspace.data_path, workspace.account)
                opening.set_stage("Preparing the workspace window…")
                opening.repaint()
            else:
                snapshot = workspace.read()
                if local:
                    choices = self.library.personal_choices(workspace.data_path, workspace.account)
            window = WorkspaceWindow(
                workspace, icon=self._icon, settings=settings, protected_paths=self._protected,
                document_account=(account_key(self.library, workspace.data_path, workspace.account)
                                  if local else getattr(workspace, "document_scope", None)),
                notifications=notifications, connection_settings=lambda: CollaborationPane(workspace, host),
                connection_label=connection_label, switch_workspace=self.switch_workspace, sign_out=self._sign_out,
                workspace_actions=self, sync_ms=950, on_password_changed=update_remembered_password,
                initial_theme=initial_theme, initial_snapshot=snapshot,
                superuser=self.open_superuser if local and SuperuserService.available(
                    self.library, workspace.data_path, workspace.account) else None,
                owner_mail_settings=(lambda: local.owner_mail_settings(workspace))
                if local and local.owner and workspace.account.username == local.owner_login
                and not workspace.account.separate_login else None,
            )
            if local:
                window.watch_workspace_choices(
                    choices, lambda: self.library.personal_choices(workspace.data_path, workspace.account),
                    self.make_active,
                )
            window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            previous = self.window
            if previous is not None:
                window.restoreGeometry(previous.saveGeometry())
            if notifications is not None:
                notifications.start()
            self._resources.close()
            self._resources = resources.pop_all()
            self.window, self._host = window, host
            window.show()
            if opening:
                opening.hide()
            if self._updates is not None:
                if allow_transfers:
                    window.attach_project_sync(SyncController(window, replica_credentials=self.synced.credentials))
                    self._resources.callback(window.project_sync.shutdown)
                self._updates.attach(window, window.workspace_menu.help_menu, activity=window.activity.set_update)
                self._resources.callback(self._updates.detach)
            if previous is not None:
                previous.close()
            if local and not (self._explicit_launch and workspace.data_path == self.library.home):
                self.active_path = workspace.data_path
                self._preferences.setValue(self._selection_key, self.library.identifier(self.active_path))
            self._startup.activated(workspace, remembered)
            if self._preferences.status() != QSettings.Status.NoError:
                window.statusBar().showMessage("Workspace opened. Could not save the selection for next launch.")
            self._selection_missing = False
            self._explicit_launch = False

    def run(self, app, *, opening=None):
        """! Run the desktop event loop until exit, returning to sign-in after sign-out."""
        if not self.startup(opening):
            return 0
        while True:
            self._signing_out = False
            try:
                result = app.exec()
            finally:
                self._resources.close()
                self.window = self._host = None
            if not self._signing_out:
                return result
            if not self.sign_in(self.active_path):
                return 0
