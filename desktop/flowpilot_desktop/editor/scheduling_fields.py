"""@file Reusable scheduling controls for desktop item forms."""

from PySide6.QtCore import QRegularExpression, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QCheckBox, QFormLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout, QWidget,
)

from ..core.schema import MAX_SAFE_INTEGER, PERT_ESTIMATE_FIELDS
from .model import item_path


_ESTIMATE_LABELS = ("Optimistic days", "Most likely days", "Pessimistic days")


class SchedulingFields(QWidget):
    """! Edit predecessor links and an optional three-point PERT estimate."""

    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.search = QLineEdit()
        self.search.setAccessibleName("Search predecessors")
        self.search.setPlaceholderText("Search work by title or key")
        self.search.setClearButtonEnabled(True)
        self.predecessors = QListWidget()
        self.predecessors.setAccessibleName("Predecessors")
        self.predecessors.setAlternatingRowColors(True)
        self.predecessors.setTextElideMode(Qt.TextElideMode.ElideRight)

        self.estimate_enabled = QCheckBox("Use a three-point PERT estimate")
        self.estimate_fields = QWidget()
        form = QFormLayout(self.estimate_fields)
        form.setContentsMargins(0, 0, 0, 0)
        self.estimates = {}
        digits = len(str(MAX_SAFE_INTEGER))
        for field, label in zip(PERT_ESTIMATE_FIELDS, _ESTIMATE_LABELS):
            editor = QLineEdit()
            editor.setMaxLength(digits)
            editor.setValidator(QRegularExpressionValidator(QRegularExpression(rf"[0-9]{{0,{digits}}}"), editor))
            editor.setAccessibleName(label)
            editor.textChanged.connect(self.changed)
            self.estimates[field] = editor
            form.addRow(label, editor)
        self.estimate_fields.setEnabled(False)

        layout = QVBoxLayout(self)
        description = QLabel("Predecessors must finish before this item starts.")
        description.setWordWrap(True)
        layout.addWidget(description)
        layout.addWidget(self.search)
        layout.addWidget(self.predecessors, 1)
        layout.addWidget(self.estimate_enabled)
        layout.addWidget(self.estimate_fields)
        self.search.textChanged.connect(self._filter)
        self.predecessors.itemChanged.connect(self.changed)
        self.estimate_enabled.toggled.connect(self.estimate_fields.setEnabled)
        self.estimate_enabled.toggled.connect(self.changed)

    def load(self, snapshot, values, item_id):
        """! Populate controls using the workspace and saved or draft item fields."""
        selected = set(values.get("predecessorIds", []))
        by_id = {item["id"]: item for item in snapshot["items"]}
        estimate = values.get("pertEstimate")
        with QSignalBlocker(self):
            self.search.clear()
            self.predecessors.clear()
            for current_id, item in by_id.items():
                if current_id == item_id:
                    continue
                row = QListWidgetItem(f"{item['key']} | {item['title']}")
                row.setData(Qt.ItemDataRole.UserRole, current_id)
                row.setToolTip(item_path(by_id, current_id))
                row.setCheckState(Qt.CheckState.Checked if current_id in selected else Qt.CheckState.Unchecked)
                self.predecessors.addItem(row)
            self.estimate_enabled.setChecked(estimate is not None)
            for field, editor in self.estimates.items():
                days = estimate.get(field) if estimate is not None else None
                editor.setText("" if days is None else str(days))

    def _rows(self):
        return (self.predecessors.item(index) for index in range(self.predecessors.count()))

    def _filter(self, query):
        search = query.strip().casefold()
        for row in self._rows():
            row.setHidden(search not in row.text().casefold() and search not in row.toolTip().casefold())

    def values(self):
        """! Return the scheduling fields, including any incomplete estimate draft."""
        predecessors = [
            row.data(Qt.ItemDataRole.UserRole) for row in self._rows()
            if row.checkState() == Qt.CheckState.Checked
        ]
        estimate = None
        if self.estimate_enabled.isChecked():
            estimate = {
                field: int(editor.text()) if editor.hasAcceptableInput() and editor.text() else None
                for field, editor in self.estimates.items()
            }
        return {"predecessorIds": predecessors, "pertEstimate": estimate}
