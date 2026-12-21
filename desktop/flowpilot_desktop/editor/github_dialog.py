"""! Select and review GitHub comments before adding them to one work item."""

from datetime import datetime

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QGridLayout, QHeaderView, QHBoxLayout, QLineEdit,
    QPlainTextEdit, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from ..background import BackgroundJob
from ..controls import button, text_label
from ..github_comments import GitHubError
from ..github_import import dated_notes, fetch_page, import_action, last_repository


class GitHubDialog(QDialog):
    """! Fetch on demand and import only checked entries through the host's write callback.

    @param item Work item whose saved notes provide source IDs for duplicate detection.
    @param save Callable receiving a reviewed import action and returning success.
    @param fetch Worker-compatible GitHub page reader, injectable for offline use.
    """

    def __init__(self, item, save, parent=None, *, fetch=fetch_page):
        super().__init__(parent)
        self.setWindowTitle("Add from GitHub")
        self.resize(820, min(665, self.screen().availableGeometry().height() - 72))
        self._item_id = item["id"]
        self._save = save
        self._fetch_page = fetch
        self._known = {c.get("sourceId") for c in item["comments"]}
        self._selected = {}
        self._rows = ()
        self._page = 0
        self._more = False
        self._job = BackgroundJob(self)
        self._job.finished.connect(self._loaded)
        body = QVBoxLayout(self)
        body.setContentsMargins(16, 12, 16, 14)
        body.setSpacing(9)
        title = text_label(f"{item['key']}  ·  {item['title']}", "heading")
        title.setWordWrap(True)
        title.setMaximumHeight(56)
        body.addWidget(title)
        self._connection_fields(body)
        self._results(body)
        self.status = text_label("Fetch comments, then check the entries you want to add.", "muted")
        self.status.setWordWrap(True)
        body.addWidget(self.status)
        footer = QHBoxLayout()
        disclosure = text_label("Added notes are visible to other workspace members.", "muted")
        disclosure.setWordWrap(True)
        footer.addWidget(disclosure, 1)
        cancel = button("Cancel")
        cancel.clicked.connect(self.reject)
        footer.addWidget(cancel)
        self.add_button = button("Add selected", primary=True)
        self.add_button.clicked.connect(self._add)
        footer.addWidget(self.add_button)
        body.addLayout(footer)
        self.repository.setText(last_repository(item["comments"]))
        self._update_actions()
        self.repository.setFocus()
        self.repository.selectAll()

    def _connection_fields(self, body):
        grid = QGridLayout()
        self.repository = QLineEdit()
        self.repository.setPlaceholderText("owner/repository or GitHub issue or pull request URL")
        self.repository.setAccessibleName("GitHub repository")
        self.repository.setMaxLength(512)
        self.source = QComboBox()
        self.source.setAccessibleName("GitHub comment source")
        for caption, value in (("Issue and PR comments", "conversation"), ("PR review comments", "review"),
                               ("Commit comments", "commit_comments"), ("Commit messages", "commits")):
            self.source.addItem(caption, value)
        self.number = QLineEdit()
        self.number.setPlaceholderText("All")
        self.number.setMaxLength(19)
        self.number.setMaximumWidth(104)
        self.number.setAccessibleName("Optional issue or pull request number")
        self.access = QComboBox()
        self.access.setAccessibleName("GitHub access")
        for label, value in (("Public", "public"), ("Saved Git sign-in", "git"), ("Access token", "token")):
            self.access.addItem(label, value)
        self.token = QLineEdit()
        self.token.setEchoMode(QLineEdit.EchoMode.Password)
        self.token.setPlaceholderText("Read token · kept only while this dialog is open")
        self.token.setAccessibleName("GitHub access token")
        self.token.setMaxLength(4096)
        self.token.hide()
        self.fetch_button = button("Fetch")
        self.fetch_button.setDefault(True)
        self.fetch_button.clicked.connect(lambda: self._fetch(1))
        grid.addWidget(text_label("Repository"), 0, 0)
        grid.addWidget(self.repository, 0, 1, 1, 4)
        grid.addWidget(text_label("Source"), 1, 0)
        grid.addWidget(self.source, 1, 1)
        self.number_label = text_label("Issue / PR #")
        grid.addWidget(self.number_label, 1, 2)
        grid.addWidget(self.number, 1, 3, Qt.AlignmentFlag.AlignLeft)
        grid.addWidget(text_label("Access"), 2, 0)
        grid.addWidget(self.access, 2, 1)
        grid.addWidget(self.token, 2, 2, 1, 2)
        grid.addWidget(self.fetch_button, 2, 4)
        grid.setColumnStretch(1, 2)
        grid.setColumnStretch(3, 1)
        body.addLayout(grid)
        for field in (self.repository, self.number, self.token):
            field.textChanged.connect(self._reset_query)
        self.access.currentIndexChanged.connect(self._reset_query)
        self.source.currentIndexChanged.connect(self._reset_query)

    def _results(self, body):
        bar = QHBoxLayout()
        self.select_page = button("Select page")
        self.select_page.clicked.connect(self._select_page)
        self.clear_selection = button("Clear selection")
        self.clear_selection.clicked.connect(self._clear)
        self.previous = button("Previous")
        self.previous.clicked.connect(lambda: self._fetch(self._page - 1))
        self.next = button("Next")
        self.next.clicked.connect(lambda: self._fetch(self._page + 1))
        self.page_label = text_label("", "muted")
        bar.addWidget(self.select_page)
        bar.addWidget(self.clear_selection)
        bar.addStretch()
        bar.addWidget(self.previous)
        bar.addWidget(self.page_label)
        bar.addWidget(self.next)
        body.addLayout(bar)
        self.table = QTableWidget(0, 4)
        self.table.setAccessibleName("GitHub results")
        self.table.setHorizontalHeaderLabels(("Add", "Date", "Author", "Comment"))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setStyleSheet(
            "QTableView::item { padding: 3px 7px; }"
            "QTableView::indicator:unchecked { border: 1px solid palette(link); border-radius: 2px; }"
        )
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(2, 156)
        self.table.currentCellChanged.connect(self._preview)
        self.table.itemChanged.connect(self._check)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setAccessibleName("Preview of the dated note")
        self.detail.setPlaceholderText("Select a row to preview the full note and its GitHub link.")
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(self.table)
        splitter.addWidget(self.detail)
        splitter.setSizes([250, 115])
        body.addWidget(splitter, 1)

    def _reset_query(self):
        """! A different repository, filter or access choice invalidates previous results."""
        if self.access.currentData() != "token":
            self.token.clear()
        self.token.setVisible(self.access.currentData() == "token")
        self._page, self._more, self._rows = 0, False, ()
        self._selected.clear()
        self.table.setRowCount(0)
        self.detail.clear()
        self.status.setText("Fetch comments, then check the entries you want to add.")
        self._update_actions()

    def _update_actions(self):
        free = not self._job.running
        numbered = self.source.currentData() in ("conversation", "review")
        self.number.setEnabled(free and numbered)
        self.number_label.setEnabled(numbered)
        for field in (self.repository, self.source, self.access, self.token, self.table):
            field.setEnabled(free)
        self.fetch_button.setEnabled(free and bool(self.repository.text().strip()))
        self.previous.setEnabled(free and self._page > 1)
        self.next.setEnabled(free and self._more)
        self.page_label.setText(f"Page {self._page}" if self._page else "")
        self.select_page.setEnabled(free and any(c.id not in self._known for c in self._rows))
        self.clear_selection.setEnabled(free and bool(self._selected))
        self.add_button.setEnabled(free and bool(self._selected))
        self.add_button.setText(f"Add selected ({len(self._selected)})" if self._selected else "Add selected")

    def _fetch(self, page):
        self.status.setText("Fetching from GitHub…")
        self._requested_page = page
        number = self.number.text().strip() if self.number.isEnabled() else ""
        self._job.start(self._fetch_page, self.repository.text().strip(), self.source.currentData(),
                        number or None, self.access.currentData(), self.token.text().strip(), page)
        self._update_actions()

    def _loaded(self, result, error):
        if error:
            self.status.setText(str(error) if isinstance(error, GitHubError) else "Unable to fetch GitHub comments.")
        else:
            self._page = self._requested_page
            self._rows, self._more = result.comments, result.has_more
            self._populate()
            count = sum(c.id in self._known for c in self._rows)
            self.status.setText(f"{len(self._rows)} on this page · {count} already added" if self._rows
                                else "No matching entries on this page.")
        self._update_actions()

    def _populate(self):
        with QSignalBlocker(self.table):
            self.table.clearContents()
            self.table.setRowCount(len(self._rows))
            for row, entry in enumerate(self._rows):
                known = entry.id in self._known
                date = datetime.fromisoformat(entry.created_at).astimezone().strftime("%d.%m.%Y")
                fields = ("Added" if known else "", date, entry.author, " ".join(entry.text.split())[:240])
                for column, value in enumerate(fields):
                    cell = QTableWidgetItem(value)
                    if column == 0 and not known:
                        cell.setCheckState(Qt.CheckState.Checked if entry.id in self._selected else Qt.CheckState.Unchecked)
                    self.table.setItem(row, column, cell)
            if self._rows:
                self.table.setCurrentCell(0, 0)
        self._preview(self.table.currentRow())

    def _preview(self, row):
        if 0 <= row < len(self._rows):
            parts = list(dated_notes(self._rows[row]))
            self.detail.setPlainText("\n\n".join(part["body"] for part in parts))
        else:
            self.detail.clear()

    def _check(self, cell):
        if cell.column() == 0:
            entry = self._rows[cell.row()]
            if cell.checkState() == Qt.CheckState.Checked and entry.id not in self._known:
                self._selected[entry.id] = entry
            else:
                self._selected.pop(entry.id, None)
            self._update_actions()

    def _select_page(self):
        for row, entry in enumerate(self._rows):
            if entry.id not in self._known:
                self.table.item(row, 0).setCheckState(Qt.CheckState.Checked)

    def _clear(self):
        self._selected.clear()
        for row, entry in enumerate(self._rows):
            if entry.id not in self._known:
                self.table.item(row, 0).setCheckState(Qt.CheckState.Unchecked)
        self._update_actions()

    def _add(self):
        try:
            action = import_action(self._item_id, self._selected.values())
        except GitHubError as error:
            self.status.setText(str(error))
            return
        if self._save(action):
            self.accept()
        else:
            self.status.setText("Could not add these comments. Check the workspace or reopen the item and try again.")

    def done(self, result):
        """! Never persist tokens in the workspace, user settings or project draft."""
        with QSignalBlocker(self.token):
            self.token.clear()
        super().done(result)
