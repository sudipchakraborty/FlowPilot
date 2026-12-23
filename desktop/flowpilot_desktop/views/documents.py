"""! Project document shortcuts alongside files previously saved in the attachment store."""

import os
from functools import partial
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QSignalBlocker, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QHeaderView, QHBoxLayout, QLineEdit, QMenu, QTableWidgetItem, QVBoxLayout,
)

from ..attachments.document_removal import removal_question, remove_stored_copies
from ..attachments.document_table import DocumentTable
from ..attachments.folder_tracker import FolderTracker
from ..attachments.preview_media import AUDIO, VIDEO
from ..attachments.shortcuts import link_batches, locate_document, selected_links
from ..attachments.widget import AttachmentPanel
from ..controls import ToolbarCaption, button, text_label
from ..core.errors import WorkspaceError


# Look at the original extension, never the user-editable label. Do not pass
# executable files, scripts or shell shortcuts from a shared workspace to the OS.
_LINK_FORMATS = AUDIO | VIDEO | {
    ".avif", ".heic", ".heif", ".ico", ".jfif", ".m4b", ".m4p", ".mts", ".m2ts", ".3g2",
    ".flv", ".mpe", ".mxf", ".vob", ".amr", ".ac3", ".ape", ".caf", ".mka", ".rar",
    ".docm", ".dotx", ".pps", ".ppsx", ".xlsb", ".xps", ".epub", ".ifc", ".rvt",
    ".dgn", ".iges", ".igs", ".skp", ".psd", ".mdx", ".yaml", ".yml", ".htm", ".html",
}


class DocumentsView(AttachmentPanel):
    """! Manage external files through an injected workspace action callback.

    @param service Local or LAN attachment adapter for earlier stored copies.
    @param dispatch Write an action and return the updated workspace snapshot.
    @param reload_workspace Optional host callback to refresh the snapshot on demand.
    @param folder_settings Optional per-user folder choices. Omit for nested item dialogs.
    @param folder_access Check the host's live permission before discovery or writing.
    @param options AttachmentPanel settings including protected paths and edit permission.
    """

    table_type = DocumentTable

    def __init__(self, service, *, dispatch=None, reload_workspace=None, folder_settings=None,
                 folder_access=lambda: True, **options):
        self._dispatch = dispatch
        self._reload_workspace = reload_workspace
        self._tracker = None
        self._folder_access = folder_access
        self._link_mode = True
        self._links = []
        self._stored = []
        self._last_open = (None, 0)
        super().__init__(service, **options)
        if folder_settings is not None and self._can_edit and dispatch is not None:
            self._tracker = FolderTracker(
                folder_settings, lambda links: self._save_links("addDocumentLinks", links=links),
                self._tracking_allowed, self._protected_paths, parent=self,
            )
            self._tracker.status_changed.connect(self._folder_status)
            self.hint.setText("Choose a folder to link its files automatically. Workspace members can see names and paths.")
        self.setAcceptDrops(self._can_edit)
        self.table.name_clicked.connect(self._click_name)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._document_menu)
        for key, command in (("F2", self.rename_button), ("Delete", self.remove_button)):
            shortcut = QShortcut(QKeySequence(key), self.table)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(command.click)

    def _layout_actions(self, layout):
        layout.setContentsMargins(0, 10, 0, 0)
        self.table.setAccessibleName("Project documents")
        self.table.setSelectionMode(DocumentTable.SelectionMode.ExtendedSelection)
        self.table.setToolTip("Drag across rows or press Ctrl+A to select visible files. Right-click for actions.")
        self.table.setHorizontalHeaderLabels(("File", "Location", "Source"))
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header.resizeSection(0, 220)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.setStyleSheet("QTableView::item { padding: 4px 9px; }")
        self.add_button.setText("Upload")
        self.add_button.setProperty("primary", True)
        self.save_button.setText("Download")
        self.relink_button = button("Relink")
        self.relink_button.setToolTip("Choose the new location of an existing file")
        self.relink_button.clicked.connect(self._relink)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("Search by file name or path")
        self.search.setAccessibleName("Search documents")
        self.search.textChanged.connect(lambda: self._filter_files())
        self.folder_button = button("Track folder")
        self.folder_button.setToolTip("Link existing and new files in this folder only. Subfolders are excluded.")
        self.folder_button.clicked.connect(self._choose_folder)
        self.folder_button.hide()
        top = QHBoxLayout()
        top.addWidget(self.add_button)
        top.addWidget(self.folder_button)
        top.addWidget(self.search, 1)
        top.addWidget(self.refresh_button)
        layout.insertLayout(0, top)
        self.hint = text_label("Upload saves only names and paths. Click an underlined name to open the original.", "muted")
        self.hint.setWordWrap(True)
        self.folder_caption = ToolbarCaption()
        self.folder_caption.setAccessibleName("Tracked document folder")
        self.folder_caption.hide()
        self.stop_button = button("Stop tracking")
        self.stop_button.setToolTip("Forget the folder on this device. Existing links and original files stay in place.")
        self.stop_button.clicked.connect(self._stop_tracking)
        self.stop_button.hide()
        info = QHBoxLayout()
        info.addWidget(self.hint, 1)
        info.addWidget(self.folder_caption, 1)
        info.addWidget(self.stop_button)
        layout.insertLayout(1, info)
        self.count_label = text_label("", "muted")
        footer = QHBoxLayout()
        footer.addWidget(self.count_label, 1)
        for control in (self.open_button, self.relink_button, self.save_button, self.rename_button, self.remove_button):
            control.setAutoDefault(False)
            footer.addWidget(control)
        layout.addLayout(footer)
        for control in (self.add_button, self.remove_button, self.rename_button):
            control.setVisible(self._can_edit)
        self.empty = text_label("", "muted")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        self.empty.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        QVBoxLayout(self.table.viewport()).addWidget(self.empty)
        self._filter_files()

    def load(self, item):
        """! Reconcile shortcut metadata without probing files on other computers.

        An item dialog can navigate from a project to an ordinary child, where the
        existing attachment workflow remains available.
        """
        item_id = item["id"] if item else None
        links = item.get("documentLinks", []) if item else []
        link_mode = item is None or item["kind"] == "project" or bool(links)
        if self._tracker:
            project = item if item and item["kind"] == "project" else None
            self.folder_button.setVisible(project is not None)
            self._tracker.load(project)
        if item_id == self._item_id and links == self._links and self._link_mode == link_mode:
            return
        self._links = links
        self._link_mode = link_mode
        self.hint.setVisible(link_mode and self.folder_caption.isHidden())
        self.add_button.setText("Upload" if link_mode else "Add files…")
        self.add_button.setToolTip("Choose files to link. Press Ctrl+A to select all files." if link_mode
                                   else "Attach copies of the selected files to this item")
        if item_id != self._item_id:
            self.table.clearSelection()
            self.search.clear()
            self._last_open = (None, 0)
            self.set_item(item_id)
        else:
            self._render(self._stored)

    def set_tracking_active(self, active):
        """! Keep the project tracker independent of visibility of the Documents tab."""
        if self._tracker:
            self._tracker.set_active(active)

    def _tracking_allowed(self):
        # A background write would make a modal editor's revision stale.
        return (self._can_edit and self._folder_access() and not self._choosing
                and QApplication.activeModalWidget() is None)

    def _choose_folder(self):
        """! Only a deliberate picker selection can authorize enumerating a folder."""
        if not self._tracker or not self._tracking_allowed():
            return
        item_id = self._item_id
        selected = self._choose(lambda: QFileDialog.getExistingDirectory(self, "Track project document folder"))
        if selected and item_id == self._item_id:
            self._tracker.choose(selected, self._links)

    def _stop_tracking(self):
        if self._tracker:
            self._tracker.choose("", self._links)

    def _sync_folder(self):
        """! Only a folder chosen for this project and account can supply missing links."""
        if not self._tracker or self.folder_button.isHidden() or not self._tracking_allowed():
            return
        if self._tracker.folder:
            self._tracker.sync_now(self._links)
        else:
            self._choose_folder()  # Choosing a folder immediately starts its initial scan.

    def _document_menu(self, point):
        """! Keep a right-click inside the selection from narrowing a batch to one file."""
        table = self.table
        row = table.rowAt(point.y())
        if row >= 0 and not table.item(row, 0).isSelected():
            table.selectRow(row)
        item_id, selection = self._item_id, self._selected_records()
        menu = QMenu(table)
        menu.setToolTipsVisible(True)
        if self._can_edit:
            remove = menu.addAction("Remove")
            remove.setEnabled(row >= 0 and self.remove_button.isEnabled())
            remove.setShortcut(QKeySequence("Delete"))

            def remove_selected():
                if self._item_id == item_id and selection == self._selected_records():
                    self._confirm_remove()

            remove.triggered.connect(remove_selected)
            if self._tracker and not self.folder_button.isHidden():
                sync = menu.addAction("Sync with folder")
                sync.setEnabled(self.folder_button.isEnabled() and self._tracking_allowed())
                sync.setToolTip("Link missing files, including previously removed shortcuts" if self._tracker.folder
                                else "Choose a folder to track and link its files")
                sync.triggered.connect(lambda: self._sync_folder() if self._item_id == item_id else None)
            menu.addSeparator()
        select = menu.addAction("Select all")
        select.setEnabled(not self.empty.isVisible())
        select.setShortcut(QKeySequence("Ctrl+A"))
        select.triggered.connect(table.selectAll)
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(table.viewport().mapToGlobal(point))

    def _folder_status(self, folder, message):
        self.folder_button.setText("Change folder" if folder else "Track folder")
        self.stop_button.setVisible(bool(folder))
        self.folder_caption.setVisible(bool(folder or message))
        self.hint.setVisible(self._link_mode and not (folder or message))
        compact = message or f"Tracking  ·  {Path(folder).name or folder}"
        self.folder_caption.set_caption("  ·  ".join(filter(None, (message or "Tracking", folder))), compact)

    def _manual_refresh(self):
        if self._reload_workspace:
            self._reload_workspace()
        if self._tracker:
            self._tracker.refresh()
        if self._service is not None:
            super()._manual_refresh()

    def _render(self, records):
        selected = {r["id"] for r in self._selected_records()}
        self._stored = records
        # IDs are presentation-only. The project persists exactly name and path.
        rows = [dict(link, id=link["path"]) for link in self._links]
        super()._render(rows + records)
        self._filter_files(selected)

    def _cells(self, record):
        if "path" not in record:
            name, size, date = super()._cells(record)
            detail = QTableWidgetItem(f"{size.text()}  ·  {date.text()}")
            detail.setToolTip(detail.text())
            return name, detail, QTableWidgetItem("Stored copy")
        name = QTableWidgetItem(record["name"])
        name.setData(Qt.ItemDataRole.UserRole, record["id"])
        name.setToolTip(record["path"])
        if self._can_launch(record["path"]):
            font = name.font()
            font.setUnderline(True)
            name.setFont(font)
            name.setForeground(self.palette().link())
        path = QTableWidgetItem(record["path"])
        path.setToolTip(record["path"])
        return name, path, QTableWidgetItem("Shortcut")

    def _selected_records(self):
        """! Only visible, selected rows can be acted on, regardless of the keyboard cursor."""
        rows = sorted(index.row() for index in self.table.selectionModel().selectedRows())
        return [self._records[i] for i in rows if i < len(self._records) and not self.table.isRowHidden(i)]

    def _selected(self):
        records = self._selected_records()
        return records[0] if len(records) == 1 else None

    def _filter_files(self, selected=None):
        if selected is None:
            selected = {r["id"] for r in self._selected_records()}
        query = self.search.text().strip().casefold()
        visible = 0
        retained = []
        with QSignalBlocker(self.table):
            for row, record in enumerate(self._records):
                hide = query not in record["name"].casefold() and query not in record.get("path", "").casefold()
                self.table.setRowHidden(row, hide)
                visible += not hide
                if not hide and record["id"] in selected:
                    retained.append(row)
            self.table.select_rows(retained)
        count = f"{visible} of {len(self._records)}" if query else str(visible)
        self._file_count = f"{count} file" if len(self._records) == 1 else f"{count} files"
        if self._records:
            message = "No files match your search."
        elif self._can_edit and self._link_mode:
            message = "Drop files here or choose Upload\nPress Ctrl+A in the file picker to select all files."
        elif self._can_edit:
            message = "Add files or drop them here."
        else:
            message = "No documents yet."
        self.empty.setText(message)
        self.empty.setVisible(not visible)
        self._update_actions()

    def _update_actions(self):
        super()._update_actions()
        selected = self._selected_records()
        record = selected[0] if len(selected) == 1 else None
        self.count_label.setText(self._file_count + (f"  ·  {len(selected)} selected" if selected else ""))
        shortcut = record is not None and "path" in record
        show_links = shortcut or (record is None and self._link_mode)
        free = self._operation is None
        editable = self._can_edit and self._dispatch is not None
        tracking = self._tracker is not None and self._folder_access() and self._item_id is not None
        self.folder_button.setEnabled(tracking)
        self.stop_button.setEnabled(tracking)
        if self._link_mode:
            self.add_button.setEnabled(free and editable and self._item_id is not None)
        self.refresh_button.setEnabled(free and self._item_id is not None)
        self.open_button.setText("Open" if show_links else "View")
        self.open_button.setToolTip("Open the original in its default application" if show_links else "View a stored copy")
        self.save_button.setVisible(not show_links)
        self.save_button.setEnabled(free and record is not None and not shortcut)
        self.relink_button.setVisible(show_links and editable)
        self.relink_button.setEnabled(free and shortcut and editable)
        self.remove_button.setText("Remove link" if show_links else "Delete")
        self.remove_button.setToolTip("Remove only the shortcut" if show_links else "Delete the stored copy")
        self.rename_button.setToolTip("Rename the shortcut only (F2)" if show_links else "Rename the stored copy (F2)")
        if shortcut:
            self.open_button.setEnabled(free and self._can_launch(record["path"]))
            self.rename_button.setEnabled(free and editable)
        if len(selected) > 1:
            self.remove_button.setText("Remove")
            self.remove_button.setToolTip("Review and remove the selected documents")
        self.remove_button.setEnabled(free and self._can_edit and bool(selected) and all(
            self._dispatch is not None if "path" in entry else self._service is not None for entry in selected
        ))

    def _status_text(self):
        if self._load_error:
            return self._load_error
        record = self._selected()
        if record is not None:
            if "path" in record and not self._can_launch(record["path"]):
                return "FlowPilot cannot launch this file type. Open its folder in File Explorer."
            if "path" not in record and not self._can_open(record["name"]) and not self._message:
                return "Preview unavailable for this type of file. Choose Download to save a copy."
        if self._service is None and self._message == "Loading attachments…":
            return ""
        return self._message

    def _save_links(self, command, **fields):
        """! Commit metadata through the host revision check, never the attachment transport."""
        item_id = self._item_id
        if not item_id or not self._can_edit or self._dispatch is None:
            raise WorkspaceError("You do not have permission to change document shortcuts.")
        snapshot = self._dispatch({"type": command, "id": item_id, **fields})
        if item_id == self._item_id:
            self.load(next((item for item in snapshot["items"] if item["id"] == item_id), None))
            self.changed.emit(item_id)

    def _upload_files(self, choices):
        """! Link any number of project files without reading, measuring or transferring them."""
        if not self._link_mode:
            super()._upload_files(choices)
            return
        if not choices or not self.add_button.isEnabled():
            return
        links, duplicates, errors = selected_links(choices, self._links)
        added = 0
        try:
            for batch in link_batches(links):
                self._save_links("addDocumentLinks", links=batch)
                added += len(batch)
        except (ValueError, WorkspaceError) as error:
            errors.append(str(error))
        if added:
            self.search.clear()
        parts = []
        if added:
            parts.append(f"{added} shortcut{'s' if added != 1 else ''} added.")
        if duplicates:
            parts.append(f"{duplicates} already linked.")
        if errors:
            parts.append(errors[0])
            if len(errors) > 1:
                parts.append(f"{len(errors) - 1} more files skipped.")
        self._message = " ".join(parts)
        self._update_actions()

    def _edit_link(self, record, command, message, **fields):
        try:
            self._save_links(command, path=record["path"], **fields)
            self._message = message
        except (ValueError, WorkspaceError) as error:
            self._message = str(error)
        self._update_actions()

    def _rename_record(self, record, name):
        if "path" in record:
            self._edit_link(record, "renameDocumentLink", "Shortcut renamed.", name=name)
        else:
            super()._rename_record(record, name)

    def _remove_prompt(self, record):
        if "path" in record:
            return "Remove link", (f"Remove the shortcut to {record['name']} from this project?\n\n"
                                   f"{record['path']}\n\nThe original file will stay in its folder.")
        return "Delete document", f"Delete the stored copy of {record['name']} for everyone?"

    def _confirm_remove(self):
        """! Confirm the complete visible selection once and recheck it after the dialog."""
        records = self._selected_records()
        if not records or not self.remove_button.isEnabled() or not self._folder_access():
            return
        item_id = self._item_id
        paths = [r["path"] for r in records if "path" in r]
        copies = [r for r in records if "path" not in r]
        if len(records) == 1:
            action, question = self._remove_prompt(records[0])
        else:
            action, question = "Remove", removal_question(len(paths), len(copies))
        if not self._ask_remove(action, question):
            return
        if (item_id != self._item_id or not self._folder_access() or not self.remove_button.isEnabled()
                or records != self._selected_records()):
            self._message = "The selection changed. Review the documents and try again."
            self._update_actions()
            return
        if len(records) == 1:
            self._remove_record(records[0])
            return
        removed = 0
        try:
            for batch in link_batches(paths):
                self._save_links("removeDocumentLinks", paths=batch)
                removed += len(batch)
                if self._item_id != item_id:
                    return
        except (ValueError, WorkspaceError) as error:
            self._message = f"Removed {removed} of {len(records)} documents. {error}"
            self._update_actions()
            return
        if not copies:
            self._message = f"Removed {removed} shortcuts. Original files are unchanged."
            self._update_actions()
            return

        def completed(result):
            count, error = result
            message = f"Removed {removed + count} of {len(records)} documents."
            self._after_change(f"{message} {error}".strip(), changed=bool(count))

        self._message = "Removing selected documents…"
        self._begin(partial(remove_stored_copies, self._service, item_id, copies), item_id, completed)

    def _remove_record(self, record):
        if "path" in record:
            self._edit_link(record, "removeDocumentLink", "Shortcut removed. The original file is unchanged.")
        else:
            super()._remove_record(record)

    def _relink(self):
        """! Repair a renamed or moved target without altering its project label."""
        record, item_id = self._selected(), self._item_id
        if not self.relink_button.isEnabled() or not record or "path" not in record:
            return
        chosen, _ = self._choose(lambda: QFileDialog.getOpenFileName(self, "Choose the original file"))
        if chosen and item_id == self._item_id:
            self._edit_link(record, "relinkDocument", "Shortcut location updated.", newPath=os.path.normpath(chosen))

    def _can_launch(self, path):
        return Path(path).suffix.lower() in _LINK_FORMATS or super()._can_open(path)

    def _can_open(self, name):
        from ..attachments.preview import can_preview
        return can_preview(name) or super()._can_open(name)

    def _click_name(self, row):
        """! A filename opens the link. Other columns select it for management."""
        if 0 <= row < len(self._records) and "path" in self._records[row]:
            self._open_attachment()

    def _open_attachment(self):
        """! Resolve a shortcut locally. Only earlier stored copies use the download service."""
        record = self._selected()
        if record is None or not self.open_button.isEnabled():
            return
        if "path" in record:
            path = record["path"]
            last, when = self._last_open
            if last == path and monotonic() - when < QApplication.doubleClickInterval() / 1000:
                return
            self._last_open = (path, monotonic())
            self._message = "Opening original file…"
            self._begin(lambda: locate_document(path), self._item_id, self._launch_original)
            return
        from ..attachments.preview import can_preview
        if not can_preview(record["name"]):
            super()._open_attachment()
            return
        service, item_id = self._service, self._item_id
        self._message = "Loading preview…"
        self._begin(lambda: service.download(item_id, record["id"]), item_id, self._preview)

    def _launch_original(self, path):
        self._message = ""
        if not self.isVisible() or not self._can_launch(path):
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            self._message = "No application could open this file. Check its default program or use Relink."

    def _preview(self, result):
        from ..attachments.preview import can_preview, show_preview

        self._message = ""
        record, content = result
        if self.isVisible() and can_preview(record["name"]):
            show_preview(self, record["name"], content)
        else:
            self.refresh()

    def dragEnterEvent(self, event):
        """! Accept file URLs without giving the drag source permission to move them."""
        urls = event.mimeData().urls()
        if self.add_button.isEnabled() and urls and all(url.isLocalFile() for url in urls):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if self.add_button.isEnabled() and paths:
            files = [path for path in paths if Path(path).is_file()]
            if files:
                event.setDropAction(Qt.DropAction.CopyAction)
                event.accept()
                self._upload_files(files)
