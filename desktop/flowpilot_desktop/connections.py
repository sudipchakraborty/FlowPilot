"""! Native sign-in, LAN discovery, and workspace account management."""

from functools import partial

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from .background import BackgroundJob
from .collaboration.accounts import ROLES
from .collaboration.client import RemoteWorkspace, normalize_fingerprint
from .collaboration.discovery import DEFAULT_PORT, discover_hosts
from .controls import button, text_label
from .core import WorkspaceError
from .password_field import PasswordField
from .password_recovery_dialog import PasswordRecoveryDialog


def _line(label, *, password=False):
    field = QLineEdit()
    field.setAccessibleName(label)
    field.setMaxLength(256 if password else 140)
    if password:
        field.setEchoMode(QLineEdit.EchoMode.Password)
    return field


def _port():
    field = QSpinBox()
    field.setRange(1, 65535)
    field.setValue(DEFAULT_PORT)
    return field


class _RememberSignInFields:
    """! Apply the same opt-in and autofill behavior to either sign-in form."""

    def __init__(self, store, username, password, feedback, *, autofill=True):
        self.store = store
        self.username = username
        self.password = password
        self.feedback = feedback
        self.scope = None
        self._autofill = autofill
        self._autofilled = False
        self.choice = QCheckBox("Remember sign-in and open automatically")
        self.choice.setToolTip("Save this login in Windows Credential Manager. File → Sign out ends automatic sign-in.")
        self.choice.hide()
        self.choice.clicked.connect(self._choice_changed)
        self.username.textEdited.connect(self._username_edited)
        self.password.textEdited.connect(self._password_edited)

    def set_scope(self, scope, *, load=True, reset=False):
        if reset or (scope != self.scope and self.scope is not None):
            self.username.setText("")
            self.password.setText("")
            self.password.mask()
            self.choice.setChecked(False)
            self._autofilled = False
        self.scope = scope
        available = self.store is not None and self.store.available and scope is not None
        self.choice.setVisible(available)
        if not available or not load or not self._autofill or self.username.text() or self.password.text():
            return
        try:
            saved = self.store.load(scope)
        except OSError:
            self.feedback.setText("Saved sign-in details could not be read. Enter your username and password.")
            return
        if saved is not None:
            username, password = saved
            self.username.setText(username)
            self.password.mask()
            self.password.setText(password)
            self.choice.setChecked(True)
            self._autofilled = True

    def _username_edited(self, _text):
        if self._autofilled:
            self.password.setText("")
            self.password.mask()
            self.choice.setChecked(False)
            self._autofilled = False

    def _password_edited(self, _text):
        self._autofilled = False

    def _choice_changed(self, checked):
        if not checked:
            try:
                self.store.forget(self.scope)
            except OSError:
                self.feedback.setText("The saved sign-in could not be removed from Windows Credential Manager.")

    def signed_in(self, parent, username, password):
        """! Only a successful vault save allows automatic sign-in on the next launch."""
        if self.store is None or not self.store.available or self.scope is None:
            return False
        try:
            if self.choice.isChecked():
                self.store.save(self.scope, username, password)
                return True
            else:
                self.store.forget(self.scope)
        except OSError:
            QMessageBox.warning(parent, "Remember sign-in", "Windows could not update your saved sign-in details.")
        return False

    def password_reset(self, username):
        self.username.setText(username)
        self.password.setText("")
        self.password.mask()
        self.choice.setChecked(False)
        self._autofilled = False
        if self.store is not None and self.store.available and self.scope is not None:
            try:
                saved = self.store.load(self.scope)
                if saved is not None and saved[0].casefold() == username.casefold():
                    self.store.forget(self.scope)
            except OSError:
                self.feedback.setText("Password updated. Windows could not remove the saved sign-in details.")
                return
        self.feedback.setText("Password updated. Sign in with your new password.")


class SignInDialog(QDialog):
    """! Open an authenticated local session or join a pinned LAN workspace.

    @param accounts Account store for the local workspace.
    @param local_session Factory accepting an authenticated local Account.
    @param parent Optional Qt parent widget.
    @param remembered_sign_in Optional credential store for this Windows user.
    @param local_scope Stable identity of the active local workspace.
    @param local_recovery Optional local password recovery service.
    @param local_choices Optional (key, display name) pairs, current workspace first.
    @param select_local Resolve a key to accounts, session factory, scope and recovery.
    @param switching Keep the previous workspace available while choosing a new session.
    @param resume_local Optional resolver returning a session when the current identity has access.
    @param autofill Suppress saved passwords after sign-out or a failed startup check.
    """

    def __init__(self, accounts, local_session, parent=None, *, remembered_sign_in=None, local_scope=None,
                 local_recovery=None, local_choices=(), select_local=None, switching=False, resume_local=None,
                 autofill=True):
        super().__init__(parent)
        self._switching = switching
        self._resume_local = resume_local
        self.setWindowTitle("Switch workspace" if switching else "Open FlowPilot")
        self.resize(650, 430)
        self.session = None
        self.remembered = None  # An in-session workspace switch inherits the original choice.
        self.accounts = accounts
        self.local_session = local_session
        self.local_recovery = local_recovery
        self.local_scope = local_scope
        self.setup = not accounts.has_accounts()
        layout = QVBoxLayout(self)
        layout.addWidget(text_label("Switch workspace" if switching else "Open your workspace", "heading"))
        tabs = QTabWidget()
        layout.addWidget(tabs, 1)
        local = QWidget()
        self.local_form = QFormLayout(local)
        self.local_help = text_label(role="muted")
        self.local_help.setWordWrap(True)
        self.local_form.addRow(self.local_help)
        self.local_picker = None
        if local_choices:
            self._select_local = select_local
            self._local_index = 0
            self.local_picker = QComboBox()
            self.local_picker.setAccessibleName("Workspace")
            self.local_picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            for key, label in local_choices:
                self.local_picker.addItem(label, key)
            self.local_picker.setEnabled(select_local is not None and self.local_picker.count() > 1)
            self.local_picker.currentIndexChanged.connect(self._change_local_workspace)
            self.local_form.addRow("Workspace", self.local_picker)
        self.local_user = _line("Local username")
        self.local_password = PasswordField("Local password")
        self.repeat = PasswordField("Confirm local password")
        self.local_email = _line("Recovery email")
        self.local_email.setMaxLength(254)
        self.local_email.setPlaceholderText("Optional, for password recovery")
        self.local_form.addRow("Username", self.local_user)
        self.local_form.addRow("Password", self.local_password)
        self.local_form.addRow("Confirm password", self.repeat)
        self.local_form.addRow("Recovery email", self.local_email)
        self.local_open = button("", primary=True)
        self.local_forgot = button("Forgot password?")
        self.local_forgot.setAutoDefault(False)
        self.local_forgot.clicked.connect(self._recover_local)
        self.local_open.clicked.connect(self._sign_in_local)
        self.local_password.returnPressed.connect(self._sign_in_local)
        self.repeat.returnPressed.connect(self._sign_in_local)
        self.local_feedback = text_label()
        self.local_feedback.setObjectName("errorText")
        self.local_feedback.setWordWrap(True)
        self.local_memory = _RememberSignInFields(remembered_sign_in, self.local_user, self.local_password,
                                                  self.local_feedback, autofill=autofill)
        self.local_form.addRow(self.local_memory.choice)
        actions = QHBoxLayout()
        actions.addWidget(self.local_open)
        actions.addWidget(self.local_forgot)
        actions.addStretch()
        self.local_form.addRow(actions)
        self.local_form.addRow(self.local_feedback)
        self._local_mode()
        tabs.addTab(local, "This computer")

        self.join_panel = QWidget()
        join_form = QFormLayout(self.join_panel)
        guidance = text_label("Find a host on this network or enter its IP address. Ask the host administrator for the fingerprint and your account.", "muted")
        guidance.setWordWrap(True)
        join_form.addRow(guidance)
        self.discover = button("Find hosts")
        self.discover.clicked.connect(self._discover)
        self.hosts = QComboBox()
        self.hosts.setAccessibleName("Discovered LAN hosts")
        self.hosts.addItem("Enter host manually", None)
        self.hosts.activated.connect(self._select_host)
        results = QHBoxLayout()
        results.addWidget(self.hosts, 1)
        results.addWidget(self.discover)
        join_form.addRow("Hosts", results)
        self.ip = _line("Host IPv4 address")
        self.ip.setPlaceholderText("192.168.1.20")
        self.port = _port()
        self.fingerprint = _line("Host fingerprint")
        self.fingerprint.setPlaceholderText("Paste the fingerprint from the host")
        self.remote_user = _line("Host username")
        self.remote_password = PasswordField("Host password")
        join_form.addRow("IP address", self.ip)
        join_form.addRow("Port", self.port)
        join_form.addRow("Fingerprint", self.fingerprint)
        join_form.addRow("Username", self.remote_user)
        join_form.addRow("Password", self.remote_password)
        self.join = button("Join workspace", primary=True)
        self.remote_forgot = button("Forgot password?")
        self.remote_forgot.setAutoDefault(False)
        self.remote_forgot.clicked.connect(self._recover_remote)
        self.join.clicked.connect(self._sign_in_remote)
        self.remote_password.returnPressed.connect(self._sign_in_remote)
        self.remote_feedback = text_label(role="muted")
        self.remote_feedback.setWordWrap(True)
        self.remote_memory = _RememberSignInFields(remembered_sign_in, self.remote_user, self.remote_password,
                                                   self.remote_feedback, autofill=autofill)
        self.fingerprint.textChanged.connect(self._remember_remote_scope)
        join_form.addRow(self.remote_memory.choice)
        actions = QHBoxLayout()
        actions.addWidget(self.join)
        actions.addWidget(self.remote_forgot)
        actions.addStretch()
        join_form.addRow(actions)
        join_form.addRow(self.remote_feedback)
        self.discover_job = BackgroundJob(self)
        self.discover_job.finished.connect(self._discovered)
        self.join_job = BackgroundJob(self)
        self.join_job.finished.connect(self._joined)
        self._discard_join = False
        tabs.addTab(self.join_panel, "Join LAN workspace")
        tabs.currentChanged.connect(self._tab_changed)
        self._searched = False
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        if switching and self.local_picker is not None and self.local_picker.isEnabled():
            self.local_picker.setFocus()
        else:
            self.local_user.setFocus()

    def _change_local_workspace(self, index):
        """! Bind the form to the selected workspace only after its account store opens."""
        if index == self._local_index:
            return
        if index < 0 or self._select_local is None:
            with QSignalBlocker(self.local_picker):
                self.local_picker.setCurrentIndex(self._local_index)
            return
        try:
            target = self._select_local(self.local_picker.itemData(index))
            if self._resume_local is not None:
                session = self._resume_local(target)
                if session is not None:
                    self.session = session
                    self.accept()
                    return
            setup = not target.accounts.has_accounts()
        except (OSError, ValueError, WorkspaceError) as error:
            with QSignalBlocker(self.local_picker):
                self.local_picker.setCurrentIndex(self._local_index)
            self.local_feedback.setText(str(error))
            return
        self._local_index = index
        self.accounts = target.accounts
        self.local_session = target.session
        self.local_recovery = target.recovery
        self.local_scope = target.scope
        self.setup = setup
        self.local_feedback.clear()
        self.repeat.setText("")
        self.repeat.mask()
        self.local_email.setText("")
        self._local_mode(reset=True)

    def _local_mode(self, *, reset=False):
        if self.setup:
            help_text = "Create the first administrator for this workspace."
        elif self._switching and self.local_picker is not None and self.local_picker.count() > 1:
            help_text = "Your workspaces open immediately. Other workspaces require a sign-in."
        elif self._switching:
            help_text = ("Only one local workspace is available. Use File → Create workspace to add another, "
                         "or join a LAN workspace.")
        else:
            help_text = "Sign in to the workspace stored on this computer."
        self.local_help.setText(help_text)
        self.local_open.setText("Create administrator" if self.setup else "Sign in")
        self.local_form.setRowVisible(self.repeat, self.setup)
        self.local_form.setRowVisible(self.local_email, self.setup)
        self.local_forgot.setVisible(not self.setup and self.local_recovery is not None)
        self.local_memory.set_scope(self.local_scope, load=not self.setup, reset=reset)

    def _recover_local(self):
        if self.local_recovery is not None and not self.setup:
            self._recover(self.local_recovery.request, self.local_recovery.reset, self.local_memory)

    def _recover_remote(self):
        host, port = self.ip.text().strip(), self.port.value()
        try:
            if not host:
                raise WorkspaceError("Enter the host's IPv4 address or computer name.")
            fingerprint = normalize_fingerprint(self.fingerprint.text())
        except WorkspaceError as error:
            self.remote_feedback.setText(str(error))
            return
        self._recover(partial(RemoteWorkspace.request_password_reset, host, port, fingerprint),
                      partial(RemoteWorkspace.reset_password, host, port, fingerprint), self.remote_memory)

    def _recover(self, request_code, reset_password, fields):
        dialog = PasswordRecoveryDialog(request_code, reset_password, username=fields.username.text(), parent=self)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                fields.password_reset(dialog.username.text().strip())
                fields.password.setFocus()
        finally:
            dialog.deleteLater()

    def _sign_in_local(self):
        user, password = self.local_user.text(), self.local_password.text()
        try:
            if self.setup:
                if password != self.repeat.text():
                    raise ValueError("The passwords do not match.")
                account = self.accounts.bootstrap(user, password, email=self.local_email.text().strip() or None)
            else:
                account = self.accounts.authenticate(user, password)
            self.session = self.local_session(account)
        except (OSError, ValueError, WorkspaceError) as error:
            self.local_feedback.setText(str(error))
            if self.setup and self.accounts.has_accounts():
                self.setup = False
                self._local_mode()
            return
        self.remembered = self.local_memory.signed_in(self, account.username, password)
        self.local_password.setText("")
        self.repeat.setText("")
        self.local_email.clear()
        self.accept()

    def _tab_changed(self, index):
        if index == 0 and self.join_job.running:
            # A late response must not sign in after the user has chosen a local workspace.
            self._discard_join = True
        if index == 1 and not self._searched:
            self._discover()

    def _discover(self):
        self._searched = True
        self.discover.setEnabled(False)
        self.remote_feedback.setText("Finding FlowPilot hosts…")
        self.discover_job.start(discover_hosts)

    def _discovered(self, hosts, error):
        self.discover.setEnabled(True)
        self.hosts.clear()
        self.hosts.addItem("Enter host manually", None)
        for host in hosts or ():
            self.hosts.addItem(f"{host.name} · {host.host}:{host.port}", host)
        if error or not hosts:
            self.remote_feedback.setText("No hosts found. You can enter the host IP address directly.")
        else:
            self.remote_feedback.setText(f"{len(hosts)} found. Confirm the fingerprint with the host administrator.")

    def _select_host(self, index):
        host = self.hosts.itemData(index)
        if host is not None:
            self.ip.setText(host.host)
            self.port.setValue(host.port)
            self.fingerprint.clear()

    def _remember_remote_scope(self, fingerprint):
        try:
            scope = f"lan:{normalize_fingerprint(fingerprint)}"
        except WorkspaceError:
            scope = None
        self.remote_memory.set_scope(scope)

    def _sign_in_remote(self):
        if self.join_job.running:
            return
        self._discard_join = False
        self.join_panel.setEnabled(False)
        self.remote_feedback.setText("Connecting to the workspace…")
        self.join_job.start(
            RemoteWorkspace.connect, self.ip.text().strip(), self.port.value(), self.fingerprint.text().strip(),
            self.remote_user.text(), self.remote_password.text(),
        )

    def _joined(self, session, error):
        self.join_panel.setEnabled(True)
        if self._discard_join or not self.isVisible():
            self.remote_feedback.clear()
            if session is not None:
                session.close()
            return
        if error:
            self.remote_feedback.setText(str(error))
            return
        self.session = session
        self.remembered = False
        if self.remote_memory.scope == f"lan:{session.fingerprint}":
            self.remembered = self.remote_memory.signed_in(self, session.account.username, self.remote_password.text())
        self.remote_password.setText("")
        self.accept()


class _AccountEditor(QDialog):
    def __init__(self, workspace, account=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit account" if account else "Add account")
        self.setMinimumWidth(365)
        self.workspace = workspace
        self.account = account
        form = QFormLayout(self)
        self.username = _line("Username")
        self.username.setMaxLength(80)
        self.username.setReadOnly(account is not None)
        self.username.setText(account.username if account else "")
        self.role = QComboBox()
        for role in ROLES:
            self.role.addItem(role.title(), role)
        self.role.setCurrentIndex(self.role.findData(account.role if account else "editor"))
        self.password = _line("Password", password=True)
        self.password.setPlaceholderText("Leave blank to keep the current password" if account else "At least 10 characters")
        self.email = _line("Recovery email")
        self.email.setMaxLength(254)
        self.email.setPlaceholderText("Optional, for password recovery")
        self.initial_email = account.email if account else ""
        self.email.setText(self.initial_email)
        form.addRow("Username", self.username)
        form.addRow("Role", self.role)
        form.addRow("Password", self.password)
        form.addRow("Recovery email", self.email)
        self.message = text_label()
        self.message.setObjectName("errorText")
        self.message.setWordWrap(True)
        form.addRow(self.message)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Save)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _save(self):
        try:
            email = self.email.text().strip()
            self.workspace.save_account(self.username.text(), self.role.currentData(), self.password.text() or None,
                                        email=email if email != self.initial_email else None)
        except (OSError, ValueError, WorkspaceError) as error:
            self.message.setText(str(error))
        else:
            self.password.clear()
            self.accept()


class CollaborationPane(QWidget):
    """! Manage accounts and optionally share the local workspace over LAN.

    @param workspace Authenticated admin workspace adapter.
    @param host Optional host service owned by the application.
    """

    def __init__(self, workspace, host=None, parent=None):
        super().__init__(parent)
        self.workspace = workspace
        self.host = host
        layout = QVBoxLayout(self)
        if host is not None:
            form = QFormLayout()
            self.port = _port()
            self.toggle_host = button("", primary=True)
            self.toggle_host.clicked.connect(self._toggle_host)
            controls = QHBoxLayout()
            controls.addWidget(self.port)
            controls.addWidget(self.toggle_host)
            form.addRow("LAN port", controls)
            self.addresses = text_label(role="muted")
            self.addresses.setWordWrap(True)
            self.addresses.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(self.addresses)
            self.fingerprint = _line("Host fingerprint")
            self.fingerprint.setReadOnly(True)
            self.copy = button("Copy")
            self.copy.clicked.connect(lambda: QApplication.clipboard().setText(self.fingerprint.text()))
            fingerprint_row = QHBoxLayout()
            fingerprint_row.addWidget(self.fingerprint, 1)
            fingerprint_row.addWidget(self.copy)
            form.addRow("Fingerprint", fingerprint_row)
            layout.addLayout(form)
            self._update_host()
        explanation = text_label("Admins manage workspace settings and accounts. Editors can change work and files. Viewers have read access.", "muted")
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        self.accounts = QListWidget()
        self.accounts.setAccessibleName("Workspace accounts")
        self.accounts.setAlternatingRowColors(True)
        self.accounts.itemActivated.connect(lambda _row: self._edit(True))
        layout.addWidget(self.accounts, 1)
        controls = QHBoxLayout()
        for label, callback in (
            ("Add account", lambda: self._edit(False)), ("Edit account", lambda: self._edit(True)), ("Remove", self._remove),
        ):
            control = button(label)
            control.clicked.connect(callback)
            controls.addWidget(control)
        controls.addStretch()
        layout.addLayout(controls)
        self.message = text_label()
        self.message.setObjectName("errorText")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self._refresh_accounts()

    def _update_host(self):
        active = self.host.port is not None
        self.port.setEnabled(not active)
        self.toggle_host.setText("Stop sharing" if active else "Share on LAN")
        self.fingerprint.setText(self.host.fingerprint if active else "")
        self.copy.setEnabled(active)
        self.addresses.setText(
            f"Host addresses: {', '.join(self.host.addresses)}\n{self.host.discovery_warning}".strip() if active
            else "Share the current workspace with other FlowPilot users on your local network.",
        )

    def _toggle_host(self):
        try:
            if self.workspace.account.role != "admin":
                raise WorkspaceError("Administrator access is required.")
            if self.host.port is None:
                self.host.start(self.port.value())
            else:
                self.host.stop()
            self.message.clear()
        except (OSError, ValueError, WorkspaceError) as error:
            self.message.setText(str(error))
        self._update_host()

    def _refresh_accounts(self):
        self.accounts.clear()
        try:
            for account in self.workspace.list_accounts():
                row = QListWidgetItem(f"{account.username} · {account.role.title()}", self.accounts)
                row.setData(Qt.ItemDataRole.UserRole, account)
        except (OSError, ValueError, WorkspaceError) as error:
            self.message.setText(str(error))

    def _selected(self):
        row = self.accounts.currentItem()
        return row.data(Qt.ItemDataRole.UserRole) if row is not None else None

    def _edit(self, existing):
        account = self._selected() if existing else None
        if not existing or account is not None:
            if _AccountEditor(self.workspace, account, self).exec() == QDialog.DialogCode.Accepted:
                self._refresh_accounts()

    def _remove(self):
        account = self._selected()
        if account is None:
            return
        answer = QMessageBox.question(self, "Remove account", f"Remove access for {account.username}?",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                      QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.workspace.remove_account(account.username)
            self.message.clear()
        except (OSError, ValueError, WorkspaceError) as error:
            self.message.setText(str(error))
        else:
            self._refresh_accounts()
