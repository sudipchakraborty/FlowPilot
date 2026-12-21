"""! Local, account-specific recipient lists and a reusable Qt address editor."""

import json
from hashlib import sha256

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLineEdit, QListWidget, QVBoxLayout

from .controls import button, text_label
from .core.mailbox import mailbox


def _address(value):
    """! Accept one bare mailbox, including its ASCII-normalized domain."""
    address = mailbox(value)
    return address if len(address) <= 254 else ""


class MailingList:
    """! Store recipients separately from portable preferences and workspace data.

    @param settings Workspace-scoped QSettings, or None for an in-memory list.
    @param account_id Stable local account name within that workspace.
    """

    def __init__(self, settings: QSettings | None, *, account_id: str = ""):
        self._settings = settings
        self._key = "mailingList/" + sha256(account_id.casefold().encode("utf-8")).hexdigest()
        self._memory = []

    @property
    def persistent(self) -> bool:
        """! Whether changes can be saved beyond the current session."""
        return self._settings is not None

    def addresses(self) -> list[str]:
        """! Return a fresh list in insertion order, skipping invalid or duplicate records."""
        if self._settings is None:
            return self._memory.copy()
        try:
            saved = json.loads(self._settings.value(self._key, "[]", type=str))
        except (OSError, TypeError, ValueError, RecursionError):
            return []
        if not isinstance(saved, list):
            return []
        unique = {}
        for value in saved:
            if address := _address(value):
                unique.setdefault(address.casefold(), address)
        return list(unique.values())

    def add(self, value: str) -> str:
        """! Persist a single recipient and return its normalized email address."""
        address = _address(value)
        if not address:
            raise ValueError("Enter one valid email address of up to 254 characters.")
        addresses = self.addresses()
        if any(item.casefold() == address.casefold() for item in addresses):
            raise ValueError("This email address is already on the list.")
        self._save([*addresses, address])
        return address

    def remove(self, address: str) -> None:
        """! Remove the selected address without relying on a potentially stale row index."""
        self._save([item for item in self.addresses() if item != address])

    def _save(self, addresses):
        settings = self._settings
        if settings is None:
            self._memory = addresses
            return
        previous = settings.value(self._key)
        settings.setValue(self._key, json.dumps(addresses))
        settings.sync()
        if settings.status() != QSettings.Status.NoError:
            # QSettings caches pending changes across instances even when the write fails.
            if previous is None:
                settings.remove(self._key)
            else:
                settings.setValue(self._key, previous)
            settings.sync()
            raise OSError("Could not save the mailing list on this device.")


class MailingListDialog(QDialog):
    """! Add and remove single recipients, applying each change immediately.

    @param mailing_list Recipient store for the current account and workspace.
    @param parent Optional owning window.
    """

    def __init__(self, mailing_list: MailingList, parent=None):
        super().__init__(parent)
        self._mailing_list = mailing_list
        self.setWindowTitle("Mailing List")
        self.resize(485, 365)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        scope = ("Recipients are saved on this device for your account in this workspace."
                 if mailing_list.persistent else "Recipients are available for this session only.")
        hint = text_label(scope, "muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        row = QHBoxLayout()
        self.email = QLineEdit()
        self.email.setAccessibleName("Email address")
        self.email.setPlaceholderText("manager@example.com")
        self.email.setClearButtonEnabled(True)
        self.add_button = button("Add", primary=True)
        self.add_button.setAutoDefault(False)
        self.add_button.setEnabled(False)
        self.add_button.clicked.connect(self._add)
        self.email.returnPressed.connect(self.add_button.click)
        self.email.textChanged.connect(self._typing)
        row.addWidget(self.email, 1)
        row.addWidget(self.add_button)
        layout.addLayout(row)
        self.feedback = text_label()
        self.feedback.setObjectName("errorText")
        self.feedback.setWordWrap(True)
        self.feedback.hide()
        layout.addWidget(self.feedback)

        self.heading = text_label(role="strong")
        layout.addWidget(self.heading)
        self.recipients = QListWidget()
        self.recipients.setAccessibleName("Saved recipients")
        self.recipients.setStyleSheet("QListWidget::item { padding: 6px 8px; }")
        layout.addWidget(self.recipients, 1)
        actions = QHBoxLayout()
        self.remove_button = button("Remove")
        self.remove_button.setAutoDefault(False)
        self.remove_button.setToolTip("Remove the selected address (Delete)")
        self.remove_button.clicked.connect(self._remove)
        delete = QShortcut(QKeySequence.StandardKey.Delete, self.recipients)
        delete.setContext(Qt.ShortcutContext.WidgetShortcut)
        delete.activated.connect(self.remove_button.click)
        actions.addWidget(self.remove_button)
        actions.addStretch()
        close = button("Close")
        close.setAutoDefault(False)
        close.clicked.connect(self.accept)
        actions.addWidget(close)
        layout.addLayout(actions)
        self.recipients.itemSelectionChanged.connect(self._selection_changed)
        self._reload()
        self.email.setFocus()

    def _reload(self):
        self.recipients.clear()
        self.recipients.addItems(self._mailing_list.addresses())
        count = self.recipients.count()
        self.heading.setText(f"Saved recipients ({count})" if count else "No saved recipients yet")
        self._selection_changed()
        self.feedback.hide()

    def _selection_changed(self):
        self.remove_button.setEnabled(bool(self.recipients.selectedItems()))

    def _typing(self, value):
        self.add_button.setEnabled(bool(value.strip()))
        self.feedback.hide()

    def _add(self):
        try:
            self._mailing_list.add(self.email.text())
        except (ValueError, OSError) as error:
            self.feedback.setText(str(error))
            self.feedback.show()
        else:
            self._reload()
            self.recipients.setCurrentRow(self.recipients.count() - 1)
            self.email.clear()
        self.email.setFocus()

    def _remove(self):
        selected = self.recipients.selectedItems()
        if not selected:
            return
        try:
            self._mailing_list.remove(selected[0].text())
        except OSError as error:
            self.feedback.setText(str(error))
            self.feedback.show()
        else:
            self._reload()
