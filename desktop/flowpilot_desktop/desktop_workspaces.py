"""! Bind authenticated workspaces to the native desktop window and its services."""

import os
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QDialog, QMessageBox

from .app import WorkspaceWindow
from .attachments.store import AttachmentStore, attachment_root
from .collaboration.accounts import AccountStore
from .collaboration.recovery import PasswordRecovery
from .collaboration.service import LanWorkspaceHost
from .collaboration.workspace import LocalWorkspace
from .connections import CollaborationPane, SignInDialog
from .core import JsonWorkspaceRepository, WorkspaceError
from .create_workspace_dialog import CreateWorkspaceDialog
from .notifications import NotificationService
from .notifications.recovery import RecoveryEmail
from .workspace_library import WorkspaceLibrary, account_file


def _settings_key(location):
    return sha256(location.encode("utf-8")).hexdigest()


class LocalServices:
    """! Keep all file-backed services and the credential scope tied to one path.

    @param path Local workspace JSON file.
    @param initial_source Optional source for the launcher's first-time import.
    """

    def __init__(self, path: Path, initial_source=None):
        self.key = os.path.normcase(str(path))
        self.scope = f"local:{self.key}"
        self.repository = JsonWorkspaceRepository(path, initial_source)
        self.accounts = AccountStore(account_file(path))
        self.attachments = AttachmentStore(attachment_root(path), self.repository.read)
        self.notifications = NotificationService(path, self.repository.read)
        email = RecoveryEmail(self.notifications.settings)
        self.recovery = PasswordRecovery(self.accounts, email.send_code, require_delivery=email.require_available)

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
    """

    def __init__(self, library: WorkspaceLibrary, initial_source: Path, *, settings_factory=QSettings,
                 remember=None, restore=True, protected_paths=(), icon=None):
        self.library = library
        self.initial_source = initial_source
        self._settings_factory = settings_factory
        self._preferences = settings_factory()
        self._selection_key = "activeWorkspace/" + _settings_key(os.path.normcase(str(library.home)))
        selected = self._preferences.value(self._selection_key, "", type=str) if restore else ""
        self.active_path = library.restore(selected)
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

    def _services(self, path):
        if path != self.library.home and self.library.restore(self.library.identifier(path)) != path:
            raise WorkspaceError("This workspace is no longer available. Choose another workspace.")
        return LocalServices(path, self.initial_source if path == self.library.home else None)

    def sign_in(self, path):
        """! Keep any current window active until a new sign-in and read succeed."""
        choices = self.library.choices(path)
        switching = self.window is not None
        if switching:
            current = self.window.workspace_path
            choices = [(key, f"{name} (current)" if key == current else name) for key, name in choices]
        services = {}

        def select(target):
            services[target] = self._services(target)
            return services[target]

        # A missing or damaged remembered account store should not lock the user
        # out of every other workspace. Never silently replace a File menu choice.
        unavailable = choices[0][0] != path
        if unavailable and self.window is not None:
            raise WorkspaceError("The selected workspace is no longer available.")
        while choices:
            try:
                local = select(choices[0][0])
                dialog = SignInDialog(
                    local.accounts, local.session, self.window, remembered_sign_in=self._remember,
                    local_scope=local.scope, local_recovery=local.recovery,
                    local_choices=choices if switching or len(choices) > 1 or unavailable else (),
                    select_local=select, switching=switching,
                )
                break
            except (OSError, ValueError, WorkspaceError):
                if self.window is not None or len(choices) == 1 or self._explicit_launch:
                    raise
                unavailable = True
                choices.pop(0)
        if unavailable:
            dialog.local_feedback.setText("The last workspace is unavailable. Check the selection before signing in.")
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return False
            workspace = dialog.session
            self._activate(workspace, services[workspace.data_path] if isinstance(workspace, LocalWorkspace) else None)
            return True
        finally:
            dialog.deleteLater()

    def workspace_choices(self):
        """! Supply names, stable paths and the active check mark for the File menu."""
        current = self.window.workspace_path
        return [(path, name, path == current) for path, name in self.library.choices(self.active_path)]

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
        """! Provision a new administrator and open the empty workspace immediately."""
        if not self._can_leave():
            return
        try:
            username = self.window.repository.account.username
            dialog = CreateWorkspaceDialog(self.library.create, self.window, username=username)
            try:
                if dialog.exec() != QDialog.DialogCode.Accepted:
                    return
                path, account = dialog.created
            finally:
                dialog.deleteLater()
            local = self._services(path)
            self._activate(local.session(account), local)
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
            self.sign_in(path if path is not None else self.active_path)
        except (OSError, ValueError, WorkspaceError) as error:
            QMessageBox.warning(self.window, "Unable to activate workspace", str(error))

    def _sign_out(self):
        if self._can_leave():
            self._signing_out = True
            self.window.close()

    def _activate(self, workspace, local):
        host = local.host() if local else None
        notifications = local.notifications if local else None

        def update_remembered_password(username, password):
            """! Preserve the user's opt-in without overwriting another account's entry."""
            if self._remember is None or not self._remember.available:
                return
            scope = local.scope if local else f"lan:{workspace.fingerprint}"
            saved = self._remember.load(scope)
            if saved is not None and saved[0].casefold() == username.casefold():
                self._remember.save(scope, username, password)

        def connection_label():
            if host is None:
                return f"LAN · {workspace.host}:{workspace.port}"
            return f"Hosting · {host.port}" if host.port is not None else "On this computer"

        with ExitStack() as resources:
            if local:
                resources.callback(host.stop)
                resources.callback(notifications.stop)
            else:
                resources.callback(workspace.close)
            settings = self._settings_factory()
            settings.beginGroup("workspaces/" + _settings_key(local.key if local else workspace.fingerprint))
            window = WorkspaceWindow(
                workspace, icon=self._icon, settings=settings, protected_paths=self._protected,
                notifications=notifications, connection_settings=lambda: CollaborationPane(workspace, host),
                connection_label=connection_label, switch_workspace=self.switch_workspace, sign_out=self._sign_out,
                workspace_actions=self, sync_ms=950, on_password_changed=update_remembered_password,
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
            if previous is not None:
                previous.close()
            if local and not (self._explicit_launch and workspace.data_path == self.library.home):
                self.active_path = workspace.data_path
                self._preferences.setValue(self._selection_key, self.library.identifier(self.active_path))
                self._preferences.sync()
                if self._preferences.status() != QSettings.Status.NoError:
                    window.statusBar().showMessage("Workspace opened. Could not save the selection for next launch.")
            self._explicit_launch = False

    def run(self, app):
        """! Run the desktop event loop until exit, returning to sign-in after sign-out."""
        while self.sign_in(self.active_path):
            self._signing_out = False
            try:
                result = app.exec()
            finally:
                self._resources.close()
                self.window = self._host = None
            if not self._signing_out:
                return result
        return 0
