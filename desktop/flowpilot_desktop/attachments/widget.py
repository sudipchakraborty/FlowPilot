"""! @file Native attachment browser over an injected local or LAN file service."""

import logging
import tempfile
from datetime import datetime
from pathlib import Path
from threading import Lock

from PySide6.QtCore import QLocale, QObject, QRunnable, QSaveFile, QSignalBlocker, QThreadPool, QTimer, QUrl, Qt, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..core.errors import WorkspaceError
from .store import MAX_ATTACHMENT_BYTES, validate_attachment_name


_OPEN_SUFFIXES = frozenset({
    ".7z", ".bmp", ".brd", ".csv", ".doc", ".docm", ".docx", ".dwg", ".dxf", ".gif", ".jpeg", ".jpg",
    ".json", ".kicad_pcb", ".kicad_sch", ".log", ".md", ".odg", ".odp", ".ods", ".odt", ".pdf", ".png",
    ".ppt", ".pptx", ".rtf", ".sch", ".step", ".stl", ".stp", ".svg", ".tif", ".tiff", ".tsv", ".txt",
    ".vsd", ".vsdx", ".webp", ".xls", ".xlsm", ".xlsx", ".xml", ".zip",
})
_cache_lock = Lock()
_opened_files = None
_logger = logging.getLogger(__name__)


def _opened_copy(name: str, content: bytes) -> Path:
    global _opened_files
    with _cache_lock:
        if _opened_files is None:
            _opened_files = tempfile.TemporaryDirectory(prefix="FlowPilot-open-", ignore_cleanup_errors=True)
        directory = Path(tempfile.mkdtemp(dir=_opened_files.name))
    path = directory / validate_attachment_name(name)
    path.write_bytes(content)
    return path


def _save_file(path: Path, content: bytes) -> None:
    destination = QSaveFile(str(path))
    if not destination.open(QSaveFile.OpenModeFlag.WriteOnly):
        raise OSError(destination.errorString())
    if destination.write(content) != len(content):
        destination.cancelWriting()
        raise OSError(destination.errorString() or "The file could not be saved.")
    if not destination.commit():
        raise OSError(destination.errorString())


def _display_time(value: str) -> str:
    try:
        return datetime.fromisoformat(value).astimezone().strftime("%d %b %Y, %H:%M")
    except (ValueError, OverflowError, OSError):
        return value


class _WorkerSignals(QObject):
    completed = Signal(object, object)


class _Worker(QRunnable):
    def __init__(self, operation):
        super().__init__()
        self.operation = operation
        self.signals = _WorkerSignals()

    def run(self):
        try:
            result = self.operation()
        except (OSError, ValueError, WorkspaceError) as error:
            self.signals.completed.emit(None, str(error))
        except Exception:
            _logger.exception("Unexpected attachment operation failure")
            self.signals.completed.emit(None, "The attachment operation failed.")
        else:
            self.signals.completed.emit(result, None)


class AttachmentPanel(QWidget):
    """! Browse and manage attachments for a selected work item.

    @param service Local or remote file service with list, add, download, rename and remove methods.
    @param can_edit Whether the session can change files.
    @param protected_paths Files and directories where downloads cannot be saved.
    @param parent Optional Qt owner.
    @details Listing and file transfer run in a worker thread. While the panel is
    visible it refreshes periodically to show other collaborators' changes.
    """

    changed = Signal(str)
    table_type = QTableWidget

    def __init__(self, service, *, can_edit=True, protected_paths=(), parent=None):
        super().__init__(parent)
        self._service = service
        self._can_edit = can_edit
        self._item_id = None
        self._operation = None
        self._choosing = False
        self._reload_pending = False
        self._records = []
        self._message = ""
        self._load_error = ""
        store_root = getattr(service, "root", None)
        paths = (*protected_paths, store_root) if store_root is not None else protected_paths
        self._protected_paths = tuple(Path(path).resolve() for path in paths if path is not None)
        self._max_bytes = getattr(service, "max_bytes", MAX_ATTACHMENT_BYTES)

        layout = QVBoxLayout(self)
        self.table = self.table_type(0, 3)
        self.table.setAccessibleName("Item attachments")
        self.table.setHorizontalHeaderLabels(("File", "Size", "Added"))
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        headers = self.table.horizontalHeader()
        headers.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        headers.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        headers.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._update_actions)
        self.table.cellActivated.connect(lambda *_: self._open_attachment())
        layout.addWidget(self.table, 1)

        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setAccessibleName("Attachment status")
        layout.addWidget(self.status)

        self.add_button = QPushButton("Add files…")
        self.add_button.clicked.connect(self._choose_uploads)
        self.open_button = QPushButton("Open")
        self.open_button.clicked.connect(self._open_attachment)
        self.save_button = QPushButton("Save as…")
        self.save_button.clicked.connect(self._choose_download)
        self.rename_button = QPushButton("Rename")
        self.rename_button.clicked.connect(self._rename)
        self.remove_button = QPushButton("Remove")
        self.remove_button.clicked.connect(self._confirm_remove)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self._manual_refresh)
        self._layout_actions(layout)

        self._timer = QTimer(self)
        self._timer.setInterval(4000)
        self._timer.timeout.connect(self._auto_refresh)
        self._update_actions()

    def _layout_actions(self, layout):
        """! Arrange shared file commands in the item details footer."""
        actions = QHBoxLayout()
        actions.addWidget(self.add_button)
        actions.addWidget(self.refresh_button)
        actions.addStretch()
        for command in (self.open_button, self.save_button, self.rename_button, self.remove_button):
            command.setAutoDefault(False)
            actions.addWidget(command)
        layout.addLayout(actions)

    def set_item(self, item_id: str | None) -> None:
        """! Follow navigation within the item editor or clear the current selection."""
        if item_id == self._item_id:
            return
        self._item_id = item_id
        self._message = "Loading attachments…" if item_id else ""
        self._load_error = ""
        self._render([])
        if self.isVisible():
            self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self._timer.start()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def refresh(self) -> None:
        """! Request the latest attachment list for the current item."""
        item_id = self._item_id
        if not item_id or self._service is None:
            return
        if self._operation is not None:
            self._reload_pending = True
            return
        if self._choosing:
            return
        service = self._service
        self._begin(lambda: service.list(item_id), item_id, self._render, listing=True)

    def _manual_refresh(self):
        self._message = "Loading attachments…"
        self._update_actions()
        self.refresh()

    def _auto_refresh(self):
        if self._operation is None:
            self.refresh()

    def _begin(self, operation, item_id, on_success, *, listing=False):
        worker = _Worker(operation)
        self._operation = (worker, item_id, on_success, listing)
        worker.signals.completed.connect(self._completed, Qt.ConnectionType.QueuedConnection)
        self._update_actions()
        QThreadPool.globalInstance().start(worker)

    @Slot(object, object)
    def _completed(self, result, error):
        _, item_id, on_success, listing = self._operation
        self._operation = None
        if item_id == self._item_id:
            if listing:
                self._load_error = error or ""
                if self._message == "Loading attachments…":
                    self._message = ""
            if error and not listing:
                self._message = error
            if not error:
                on_success(result)
        if self._reload_pending and self._operation is None:
            self._reload_pending = False
            self.refresh()
        self._update_actions()

    def _render(self, records):
        current = self._selected()
        if records != self._records:
            self._records = records
            with QSignalBlocker(self.table):
                self.table.clearContents()
                self.table.setRowCount(len(records))
                for index, record in enumerate(records):
                    for column, cell in enumerate(self._cells(record)):
                        self.table.setItem(index, column, cell)
                    if current is not None and current["id"] == record["id"]:
                        self.table.selectRow(index)
        self._update_actions()

    def _cells(self, record):
        """! Build a row for a stored file. Embedded browsers may provide other record types."""
        name = QTableWidgetItem(record["name"])
        name.setData(Qt.ItemDataRole.UserRole, record["id"])
        name.setToolTip(record["name"])
        size = QLocale().formattedDataSize(record["size"])
        return name, QTableWidgetItem(size), QTableWidgetItem(_display_time(record["createdAt"]))

    def _selected(self):
        index = self.table.currentRow()
        if not 0 <= index < len(self._records) or self.table.isRowHidden(index) or not self.table.selectedItems():
            return None
        return self._records[index]

    def _update_actions(self):
        record = self._selected()
        free = self._operation is None
        item_ready = bool(self._item_id) and free and self._service is not None
        self.add_button.setEnabled(item_ready and self._can_edit)
        self.refresh_button.setEnabled(item_ready)
        self.open_button.setEnabled(
            free and record is not None and self._can_open(record["name"]),
        )
        self.save_button.setEnabled(free and record is not None)
        self.rename_button.setEnabled(free and self._can_edit and record is not None
                                     and callable(getattr(self._service, "rename", None)))
        self.remove_button.setEnabled(free and self._can_edit and record is not None)
        status = self._status_text()
        self.status.setText(status)
        self.status.setVisible(bool(status))

    def _status_text(self):
        return self._message or self._load_error or ("No attachments." if self._item_id and not self._records else "")

    def _choose_uploads(self):
        item_id = self._item_id
        choices, _ = self._choose(lambda: QFileDialog.getOpenFileNames(self, "Choose files to upload"))
        if item_id == self._item_id:
            self._upload_files(choices)

    def _upload_files(self, choices):
        """! Transfer selected local files, reporting partial successes separately."""
        if not choices or not self.add_button.isEnabled():
            return
        service, item_id, limit = self._service, self._item_id, self._max_bytes

        def upload():
            count = 0
            failures = []
            for choice in choices:
                path = Path(choice)
                try:
                    with path.open("rb") as stream:
                        content = stream.read(limit + 1)
                    if len(content) > limit:
                        raise WorkspaceError(f"File exceeds the {limit:,}-byte attachment limit.")
                    service.add(item_id, path.name, content)
                    count += 1
                except (OSError, ValueError, WorkspaceError) as error:
                    failures.append(f"{path.name}: {error}")
            return count, failures

        self._message = "Adding files…"
        self._begin(upload, item_id, self._uploaded)

    def _uploaded(self, result):
        count, failures = result
        message = f"{count} file attached." if count == 1 else f"{count} files attached."
        if failures:
            message = "\n".join((message, *failures))
        self._after_change(message, changed=bool(count))

    def _after_change(self, message, *, changed=True):
        self._message = message
        if changed:
            self.changed.emit(self._item_id)
        self.refresh()

    def _can_open(self, name):
        """! Only send known document types to the operating system."""
        return Path(name).suffix.lower() in _OPEN_SUFFIXES

    def _open_attachment(self):
        record = self._selected()
        if not self.open_button.isEnabled() or record is None:
            return
        service, item_id = self._service, self._item_id

        def open_copy():
            metadata, content = service.download(item_id, record["id"])
            name = validate_attachment_name(metadata["name"])
            if Path(name).suffix.lower() not in _OPEN_SUFFIXES:
                raise WorkspaceError("Save this file to open it in its application.")
            return _opened_copy(name, content)

        self._message = "Preparing file…"
        self._begin(open_copy, item_id, self._launch_copy)

    def _launch_copy(self, path):
        if QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self._message = ""
        else:
            self._message = f"No application could open this file. Use {self.save_button.text()} to keep a copy."

    def _choose_download(self):
        record = self._selected()
        item_id = self._item_id
        if record is None:
            return
        try:
            name = validate_attachment_name(record["name"])
        except WorkspaceError as error:
            self._message = str(error)
            self._update_actions()
            return
        chosen, _ = self._choose(lambda: QFileDialog.getSaveFileName(self, "Save a copy", name))
        if not chosen or item_id != self._item_id:
            return
        path = Path(chosen).resolve()
        if path in self._protected_paths or any(parent in self._protected_paths for parent in path.parents):
            self._message = "Choose a destination outside FlowPilot’s workspace files."
            self._update_actions()
            return
        service = self._service

        def download():
            _, content = service.download(item_id, record["id"])
            _save_file(path, content)

        self._message = "Saving file…"
        self._begin(download, item_id, self._saved)

    def _saved(self, _result):
        self._message = "File saved."

    def _rename(self):
        """! Edit the display filename without replacing the stored file or changing its ID."""
        record = self._selected()
        if record is None or not self.rename_button.isEnabled():
            return
        item_id = self._item_id
        prompt = QInputDialog(self)
        prompt.setWindowTitle("Rename shortcut" if "path" in record else "Rename file")
        prompt.setLabelText("Display name (the original file stays unchanged)" if "path" in record else "File name")
        prompt.setTextValue(record["name"])
        prompt.setOkButtonText("Rename")
        prompt.resize(420, prompt.sizeHint().height())
        editor = prompt.findChild(QLineEdit)
        editor.setMaxLength(255)
        stem_length = len(Path(record["name"]).stem.encode("utf-16-le")) // 2
        QTimer.singleShot(0, editor, lambda: editor.setSelection(0, stem_length))
        accepted = self._choose(prompt.exec)
        name = prompt.textValue()
        prompt.deleteLater()
        if not accepted or name == record["name"] or item_id != self._item_id:
            return
        try:
            validate_attachment_name(name)
        except WorkspaceError as error:
            self._message = str(error)
            self._update_actions()
            return
        self._rename_record(record, name)

    def _rename_record(self, record, name):
        service, item_id = self._service, self._item_id
        self._message = "Renaming file…"
        self._begin(lambda: service.rename(item_id, record["id"], name), item_id,
                    lambda _result: self._after_change("File renamed."))

    def _remove_prompt(self, record):
        return "Remove attachment", f"Remove {record['name']} from this item?"

    def _confirm_remove(self):
        record = self._selected()
        item_id = self._item_id
        if record is None or not self.remove_button.isEnabled():
            return
        action, question = self._remove_prompt(record)
        if self._ask_remove(action, question) and item_id == self._item_id:
            self._remove_record(record)

    def _ask_remove(self, action, question):
        """! Require explicit confirmation, keeping Cancel as the default for any selection."""
        prompt = QMessageBox(QMessageBox.Icon.Warning, action, "", parent=self)
        prompt.setTextFormat(Qt.TextFormat.PlainText)
        prompt.setText(question)
        remove = prompt.addButton(action, QMessageBox.ButtonRole.DestructiveRole)
        cancel = prompt.addButton(QMessageBox.StandardButton.Cancel)
        prompt.setDefaultButton(cancel)
        prompt.setEscapeButton(cancel)
        self._choose(prompt.exec)
        prompt.deleteLater()
        return prompt.clickedButton() is remove

    def _remove_record(self, record):
        service, item_id = self._service, self._item_id
        self._message = "Removing file…"
        self._begin(lambda: service.remove(item_id, record["id"]), item_id, self._removed)

    def _removed(self, _result):
        self._after_change("Attachment removed.")

    def _choose(self, prompt):
        # File and confirmation dialogs keep processing QTimer events on some platforms.
        self._choosing = True
        try:
            return prompt()
        finally:
            self._choosing = False
