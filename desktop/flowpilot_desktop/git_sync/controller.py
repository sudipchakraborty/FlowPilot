"""! Schedule one private GitHub transfer at a time without blocking the Qt UI."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from queue import Empty, SimpleQueue

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QMessageBox, QToolButton

from ..collaboration.accounts import authorize
from ..core import WorkspaceError
from .credentials import GitHubCredentials
from .dialog import SyncDialog
from .engine import SyncConfig, SyncEngine, state_directory
from .publication import owns_publication, publish_signins
from .remote import GitHubRemote
from .replica import check_session


def _sync(engine, notify, repository, **options):
    """! Operate entirely outside Qt so an exit check can finish after window destruction."""
    try:
        # A queued sync may outlive a permission change or the window that scheduled it.
        account = getattr(repository, "account", None)
        if account is not None:
            authorize(account.role, "export")
        store = getattr(repository, "account_store", None)
        if store is not None:
            def check_settings():
                # An older window may be finishing its last transfer after a
                # different window withdrew consent. Check again under sync.lock.
                saved = SyncConfig.load(engine.directory)
                if saved != engine.config:
                    raise WorkspaceError("Project sync settings changed. Reopen this workspace.")

            def publish():
                check_settings()
                authorize(repository.account.role, "export")
                publish_signins(engine, store, enabled=engine.config.share_signins)

            options["before_upload"] = lambda: authorize(repository.account.role, "updateItem")
            if store._read().replica:
                options["before_transfer"] = lambda: check_session(engine, store, account)
            elif owns_publication(engine):
                # Password changes and revocations must reach other PCs even if
                # an unrelated project conflict needs manual resolution.
                options["before_transfer"] = publish
            elif engine.config.share_signins:
                options["before_transfer"] = check_settings
                options["after_transfer"] = publish
        return engine.run(notify, **options), ""
    except WorkspaceError as error:
        return None, str(error)
    except Exception:
        # Exceptions from Git, a credential provider or the OS may contain private details.
        return None, "Sync failed. Check the local files, internet connection and GitHub access."


class SyncController(QObject):
    """! Bind a single workspace to its status bar, Edit menu and background worker.

    @param window Local workspace window with live administrator authorization.
    @param directory Optional host-specific preferences directory.
    @param remote_factory Callable accepting repository, key and a credential provider.
    @param replica_credentials Resolve an authorized GitHub login in this library on a receiving PC.
    """

    progress_changed = Signal(str)
    close_ready = Signal(str)
    request_finished = Signal(str, bool)  # Result of a sync the user asked for, and whether it succeeded.

    def __init__(self, window, *, directory=None, remote_factory=GitHubRemote, replica_credentials=None):
        super().__init__()
        self.window = window
        self.path = window.workspace_path
        self.directory = directory or state_directory(self.path)
        self.remote_factory = remote_factory
        store = getattr(window.repository, "account_store", None)
        self.replica = bool(store is not None and store._read().replica)
        self._credentials = replica_credentials if self.replica and replica_credentials else GitHubCredentials
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ProjectSync")
        self.messages = SimpleQueue()
        self.job = self.config = self.engine = self.conflict = self.dialog = None
        self.closing = self.closed = False
        self.requested = self.failed = self._again = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.start)
        self.poll = QTimer(self)
        self.poll.timeout.connect(self._progress)
        self.status = QToolButton(window)
        self.status.setObjectName("projectSyncStatus")
        self.status.clicked.connect(self.settings)
        window.statusBar().addPermanentWidget(self.status)
        menu = window.workspace_menu.edit_menu
        self.settings_action = menu.addAction("Project sync…")
        self.settings_action.triggered.connect(self.settings)
        self.check = menu.addAction("Sync now")
        self.check.triggered.connect(self.request)
        try:
            self._use(SyncConfig.load(self.directory))
        except (ValueError, OSError, TypeError):
            self.check.setEnabled(False)
            self._report("Check sync settings", "Cannot read this computer’s settings. Review and save them again.")

    @property
    def busy(self):
        return self.job is not None

    def _use(self, config, *, requested=False):
        self.timer.stop()
        self.failed = self._again = False
        self.config, self.conflict, self.engine = config, None, None
        self.check.setEnabled(False)
        if config and config.enabled:
            auth = self._credentials(self.path, config.repository)
            remote = self.remote_factory(config.repository, config.key, auth)
            self.engine = SyncEngine(self.path, config, remote, self.directory)
            self.timer.start(config.interval * 1000)
            self.requested = requested
            self.start(verify=True)
        else:
            self._report("Sync off", "This workspace is stored locally on this computer.")
            if requested:
                self.request_finished.emit("Project sync is off. This workspace is stored only on this computer.", True)

    def _authorize(self):
        if self.closed or self.closing or self.window.repository.account.role != "admin":
            raise WorkspaceError("Ask a workspace administrator to manage project sync.")

    def configure(self, config, token="", forget=False):
        """! Authorize at save time and start a verified comparison of the chosen pair."""
        self._authorize()
        if self.busy:
            raise WorkspaceError("Wait for the current check to finish.")
        fixed = self.replica or (self.engine and (self.config.share_signins or owns_publication(self.engine)))
        if fixed and ((forget and not self.replica) or not config.enabled or not self.config or
                      config.repository.casefold() != self.config.repository.casefold()
                      or config.key != self.config.key):
            if self.replica:
                raise WorkspaceError("This synced login is bound to the original project.")
            raise WorkspaceError("Turn off sign-in sharing and finish syncing before changing the destination.")
        if config.share_signins and (self.replica or not getattr(self.window.repository, "account_store", None)):
            raise WorkspaceError("Enable sign-in sharing on the original computer.")
        credentials = GitHubCredentials(self.path, config.repository)
        if forget:
            credentials.forget()
        elif token:
            credentials.save(token)
        config.save(self.directory)
        self._use(config, requested=True)

    def resolve(self, side, reviewed):
        """! Require both a live administrator and the exact conflict shown for review."""
        self._authorize()
        if self.busy or side not in ("local", "remote") or not reviewed or reviewed != self.conflict:
            raise WorkspaceError("The comparison changed. Review the current project versions.")
        self.requested = True
        self.start(resolution=side, reviewed=reviewed, verify=True)

    def settings(self):
        """! Show settings without a background tick changing the decision under the user."""
        if self.closed or self.closing:
            return
        try:
            self._authorize()
        except WorkspaceError as error:
            QMessageBox.information(self.window, "Project sync", str(error))
            return
        self.timer.stop()
        self.dialog = SyncDialog(self)
        try:
            self.dialog.exec()
        finally:
            self.dialog.deleteLater()
            self.dialog = None
            if self.engine and not self.closed and not self.closing:
                self.timer.start(self.config.interval * 1000)

    def _report(self, text, detail=None):
        self.detail = detail or text
        self.status.setText(text)
        self.status.setToolTip(self.detail)
        if self.dialog:
            self.dialog.refresh()
        self.progress_changed.emit(text)

    def request(self):
        """! Sync because the user asked, and report the result even if nothing changed.

        A running check may have read the project before the latest edit. Check
        once more after it, so that the result covers everything saved so far.
        """
        if self.closed or self.closing or not self.engine:
            return
        self.requested = True
        if self.busy:
            self._again = True
            self.check.setEnabled(False)
            self.progress_changed.emit(self.status.text())
        else:
            self.start(verify=True)

    def start(self, *, verify=False, resolution=None, reviewed=None):
        """! Ignore overlapping ticks. Any edit during a transfer is picked up next time."""
        if self.closed or self.closing or self.busy or not self.engine:
            return
        self._submit(verify=verify, resolution=resolution, reviewed=reviewed)

    def _submit(self, **options):
        queued = self.busy
        # Keep Sync now available during an automatic check so that a click is never lost.
        self.check.setEnabled(not self.requested and not self.closing)
        self.job = self.executor.submit(_sync, self.engine, self.messages.put, self.window.repository, **options)
        self.poll.start(100)
        if not queued:
            self._report("Starting project sync…")

    def begin_close(self):
        """! Return True while the window should stay open to show final sync progress.

        The single worker finishes a running transfer first. Its messages stay in
        order, while only the final comparison determines the close_ready result.
        """
        if self.closed or not self.engine:
            return False
        if not self.closing:
            self.closing = True
            self.timer.stop()
            self.status.setEnabled(False)
            self.settings_action.setEnabled(False)
            self._submit()
        return True

    def _progress(self):
        """! Only the GUI thread touches widgets. The workspace revision poll refreshes views."""
        if self.closed or not self.job:
            return
        job = self.job
        done = job.done()
        while True:
            try:
                self._report(self.messages.get_nowait())
            except Empty:
                break
        if not done or self.closed or self.job is not job:
            return
        self.poll.stop()
        result, error = job.result()
        self.job = None
        final = self.closing
        self.conflict = result.conflict if result else None
        self.failed = bool(error or self.conflict)
        again, self._again = self._again, False
        if again and not final and not self.failed:
            self._submit(verify=True)
            return
        self.check.setEnabled(not final)
        warning = ""
        if error:
            warning = "Project sync couldn’t finish. FlowPilot will retry when you reopen this workspace."
            message = f"Your project was not synced. {error} Your work is saved on this PC. FlowPilot will retry automatically."
            self._report("Sync pending · Retry", warning if final else
                         f"{error} Local work is saved. Retrying automatically.")
        elif self.conflict:
            detail = ("Both versions have changes. Choose a version to keep or cancel to leave both intact."
                      if self.conflict.remote else "The remote project was deleted. Restore it from this PC or disable sync.")
            warning = "Sync conflict. Your local work is saved. Review Project sync when you reopen this workspace."
            message = ("Your project was not synced. " + ("This PC and GitHub both have changes."
                       if self.conflict.remote else "The GitHub copy was deleted.")
                       + " Open Edit → Project sync… to choose what to do.")
            self._report("Sync conflict · Review", detail)
        else:
            label = {"uploaded": "Uploaded", "downloaded": "Downloaded"}.get(result.action, "Synced")
            detail = ("Project, attachments and sign-ins are in sync." if self.config.share_signins
                      else "Project and attachments are in sync.")
            if not self.config.share_signins and not self.replica:
                detail += " Usernames and passwords stay on this PC until you allow sign-in from other PCs."
            now = f"{datetime.now():%H:%M}"
            message = "Your project is synced. " + {
                "uploaded": f"Your changes were uploaded at {now}.",
                "downloaded": f"The latest changes were downloaded at {now}.",
            }.get(result.action, f"Everything is up to date as of {now}.")
            self._report(f"{label} · {now}", detail + " Click for settings.")
        if final:
            self.shutdown()
            self.close_ready.emit(warning)
        elif self.requested:
            self.requested = False
            self.request_finished.emit(message, not self.failed)

    def revoke(self):
        """! Stop scheduling transfers once the current workspace session is revoked."""
        self.closing = True
        self.check.setEnabled(False)
        self.settings_action.setEnabled(False)
        self.status.hide()
        self.shutdown()

    def shutdown(self):
        """! End polling and queue a final comparison if the window didn't request one.

        Python waits for executor workers before exiting. If offline, the persisted common
        version is unchanged so the next launch detects any outstanding local edits.
        """
        if self.closed:
            return
        self.closed = True
        self.timer.stop()
        self.poll.stop()
        if self.engine and not self.closing:
            self.executor.submit(_sync, self.engine, lambda _: None, self.window.repository)
        self.executor.shutdown(wait=False)
