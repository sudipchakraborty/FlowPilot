"""! Native File commands for a portable copy of the signed-in workspace."""

import re
from pathlib import Path

from PySide6.QtCore import QEventLoop, Qt
from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox, QProgressDialog

from .background import BackgroundJob
from .core import WorkspaceError
from .core.transfer import export_workspace
from .create_workspace_dialog import CreateWorkspaceDialog
from .workspace_package import export_package, open_workspace_package


_PACKAGE = "Workspace with attachments (*.flowpilot)"
_JSON = "Workspace data without attachments (*.json)"


def _run_transfer(parent, label, operation):
    """! Keep Qt responsive while files are copied, including over a LAN connection."""
    progress = QProgressDialog(label, None, 0, 0, parent)
    progress.setWindowTitle("FlowPilot")
    progress.setWindowModality(Qt.WindowModality.WindowModal)
    progress.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
    progress.setMinimumDuration(400)
    loop = QEventLoop()
    job = BackgroundJob(progress)
    result = []

    def finish(value, error):
        result.append((value, error))
        loop.quit()

    job.finished.connect(finish)
    progress.setValue(0)
    job.start(operation)
    loop.exec()
    progress.close()
    progress.deleteLater()
    if not result:
        raise WorkspaceError("Workspace transfer was interrupted.")
    value, error = result[0]
    if error is not None:
        raise error
    return value


class WorkspaceTransfer:
    """! Import and export without opening another workspace's storage directly.

    @param window Signed-in native window providing the scoped repository and preferences.
    @param library Local provider of distinct workspace names and staged creation.
    @param activate Callback to activate an imported workspace after a successful publish.
    @param can_leave Callback asking for confirmation when switching would stop LAN sharing.
    """

    def __init__(self, window, library, activate, can_leave):
        self.window = window
        self.library = library
        self.activate = activate
        self.can_leave = can_leave

    def export_workspace(self):
        """! Export this workspace as a file package or a backward-compatible JSON document."""
        window = self.window
        if not window._can_export:
            return
        name = window.snapshot["workspace"]["name"]
        safe = re.sub(r'[\\/:*?"<>|.\x00-\x1f\ud800-\udfff]', "_", name[:80]).strip()
        filename, selected = QFileDialog.getSaveFileName(
            window, f"Export workspace — {name}", f"FlowPilot-{safe}", f"{_PACKAGE};;{_JSON}",
        )
        if not filename or not window._can_export:
            return
        try:
            path = Path(filename)
            if not path.suffix:
                path = path.with_suffix(".json" if selected == _JSON else ".flowpilot")
                if path.exists():
                    raise WorkspaceError(f"{path.name} already exists. Select the full filename to replace it.")
            path = path.resolve()
            if any(path == protected.resolve() or protected.resolve() in path.parents
                   for protected in window._protected_paths):
                raise WorkspaceError("Save the export outside FlowPilot's workspace storage.")
            repository, preferences = window.repository, window._preferences()
            if path.suffix.lower() == ".json":
                export_workspace(path, repository.read(), preferences)
                detail = "Workspace data without attachments"
            elif path.suffix.lower() == ".flowpilot":
                count = _run_transfer(window, "Exporting workspace and attachments…",
                                      lambda: export_package(path, repository, preferences))
                detail = f"Workspace with {count} attachment(s)"
            else:
                raise WorkspaceError("Choose a .flowpilot or .json file.")
        except (OSError, ValueError, RuntimeError, WorkspaceError) as error:
            if not window._end_revoked_session(error):
                window._show_message("Unable to export workspace", str(error), QMessageBox.Icon.Warning)
        else:
            window.statusBar().showMessage(f"{detail} exported to {path}", 10000)

    def import_workspace(self):
        """! Collect a fresh administrator and open a validated export under a distinct name."""
        window = self.window
        if not window._can_import:
            return
        filename, _ = QFileDialog.getOpenFileName(
            window, "Import as a new workspace", "", "FlowPilot exports (*.flowpilot *.json)",
        )
        if not filename:
            return
        try:
            with open_workspace_package(Path(filename)) as source:
                window._require_live_admin()
                if not self.can_leave():
                    return
                original = source.snapshot["workspace"]["name"]
                summary = (
                    f"Import “{original}” with {len(source.snapshot['items'])} work item(s) and "
                    f"{len(source.files)} attachment(s) into a new local workspace. "
                    "Set up its administrator below. Existing workspaces stay unchanged."
                )

                def create(*fields):
                    window._require_live_admin()
                    return _run_transfer(dialog, "Importing workspace…",
                                         lambda: self.library.create(*fields, source=source))

                dialog = CreateWorkspaceDialog(
                    create, window, username=window.repository.account.username,
                    import_name=self.library.available_name(original), summary=summary,
                )
                try:
                    if dialog.exec() != QDialog.DialogCode.Accepted:
                        return
                    path, account = dialog.created
                finally:
                    dialog.deleteLater()
                self.activate(path, account, source.preferences)
        except (OSError, ValueError, RuntimeError, WorkspaceError) as error:
            window._show_message("Unable to import workspace", str(error), QMessageBox.Icon.Warning)
