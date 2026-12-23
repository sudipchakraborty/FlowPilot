"""! Reconcile an explicitly selected document folder while its project is open."""

import os

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from ..background import BackgroundJob
from ..core.errors import WorkspaceError
from .folders import discover_files, folder_path, linked_names
from .shortcuts import link_batches


class FolderTracker(QObject):
    """! Poll one directory off the UI thread and publish new shortcuts on the Qt thread.

    @param preferences Local settings with read and write operations scoped to one account.
    @param append Commit one batch through the host's normal authorized project action.
    @param available Check current edit access and whether a modal action is in progress.
    @param protected_paths Application paths excluded from automatic discovery.
    @param interval_ms Delay between checks, including retries for disconnected drives.
    """

    status_changed = Signal(str, str)

    def __init__(self, preferences, append, available, protected_paths=(), *, interval_ms=2000, parent=None):
        super().__init__(parent)
        self._preferences = preferences
        self._append = append
        self._available = available
        self._protected = protected_paths
        self._active = False
        self._generation = 0
        self._project = None
        self._known = set()
        self._manual_exclusions = None
        self._preference_error = ""
        self._last_status = None
        self._scan = None
        self.folder = ""
        self._timer = QTimer(self)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self.refresh)
        self._job = BackgroundJob(self)
        self._job.finished.connect(self._finished)

    @property
    def busy(self):
        """! Include results already queued for delivery to the GUI thread."""
        return self._scan is not None or self._job.running

    def set_active(self, active):
        """! Observe the project surface regardless of which of its tabs is displayed."""
        if self._active != active:
            self._active = active
            self._restart()

    def load(self, project):
        """! Follow the selected project, including externally added and removed shortcuts."""
        key = (project["id"], project.get("createdAt")) if project else None
        changed = key != self._project
        if changed:
            self._project = key
            self._preference_error = ""
            self.folder, self._known = self._preferences.read(key) if key else ("", set())
        if self.folder:
            names = set(linked_names(self.folder, project.get("documentLinks", ())))
            if self._manual_exclusions is not None:
                # Never undo a link, relink or removal made after the user clicked Sync.
                self._manual_exclusions.update(names)
            if not names.issubset(self._known):
                self._known.update(names)
                try:
                    self._preferences.write(key, self.folder, self._known)
                    self._preference_error = ""
                except OSError as error:
                    self._preference_error = str(error)
                    self._status()
        if changed:
            self._restart()

    def choose(self, value, links):
        """! Enable, change or forget a folder. No shared shortcut or original is removed."""
        if not self._active or not self._project or not self._available():
            return
        try:
            folder = folder_path(value) if value else ""
            known = set(linked_names(folder, links)) if folder else set()
            if folder and os.path.normcase(folder) == os.path.normcase(self.folder):
                known.update(self._known)
            self._preferences.write(self._project, folder, known)
        except (OSError, ValueError, WorkspaceError) as error:
            self._preference_error = str(error)
            self._status()
            return
        self._preference_error = ""
        self.folder, self._known = folder, known
        self._restart()

    def _status(self, message=""):
        status = (self.folder, self._preference_error or message)
        if status != self._last_status:
            self._last_status = status
            self.status_changed.emit(*status)

    def _restart(self):
        # Even returning to the same project must invalidate the previous in-flight scan.
        self._generation += 1
        self._manual_exclusions = None
        self._timer.stop()
        self._status()
        if self._active and self.folder:
            self._timer.start()
            self.refresh()

    def sync_now(self, links):
        """! Link missing direct children, including previously removed shortcuts, once.

        @param links Current project shortcuts, including any manually renamed labels.
        @return True if the scan started or was queued behind a running directory listing.
        """
        if not self._timer.isActive() or not self._available():
            return False
        # Supersede an in-flight poll. Its stale completion will start the requested scan.
        # Keep the durable history of excluded names untouched even if this scan fails.
        self._generation += 1
        self._manual_exclusions = set(linked_names(self.folder, links))
        self._status("Syncing folder…")
        self.refresh()
        return True

    def _exclusions(self):
        return self._known if self._manual_exclusions is None else self._manual_exclusions

    def refresh(self):
        """! Queue at most one directory listing, including on shared or slow drives."""
        if self._timer.isActive() and not self.busy and self._available():
            self._scan = self._generation
            self._job.start(discover_files, self.folder, self._exclusions().copy(), self._protected)

    @Slot(object, object)
    def _finished(self, result, error):
        generation, self._scan = self._scan, None
        if not self._available():
            if self._manual_exclusions is not None:
                self._manual_exclusions = None
                self._status("Folder sync canceled.")
            return
        if generation != self._generation:
            self.refresh()
            return
        exclusions = self._exclusions()
        manual = self._manual_exclusions is not None
        self._manual_exclusions = None
        if manual:
            self._timer.start()  # Give the result a full interval before the next automatic poll.
        if error is not None:
            retry = "Try Sync with folder again." if manual else "Retrying automatically."
            self._status(str(error) if isinstance(error, WorkspaceError) else f"Folder unavailable. {retry}")
            return
        candidates, skipped = result
        # A manual change can arrive between starting the scan and delivering its result.
        additions = [link for link in candidates if os.path.normcase(link["name"]) not in exclusions]
        try:
            for batch in link_batches(additions):
                if generation != self._generation or not self._available():
                    return
                # A successful dispatch refreshes the project and records the new names in load().
                self._append(batch)
        except (OSError, ValueError, WorkspaceError) as failure:
            if generation == self._generation:
                self._status(str(failure))
            return
        if generation == self._generation:
            messages = []
            if manual and additions:
                count = len(additions)
                messages.append(f"Added {count} shortcut{'s' if count != 1 else ''}.")
            elif manual and not skipped:
                messages.append("Folder is up to date.")
            if skipped:
                messages.append(f"Skipped {skipped} invalid or unreadable files.")
            self._status(" ".join(messages))
