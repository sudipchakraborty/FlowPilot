"""! Administrator controls for one local workspace's private project package."""

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLineEdit, QMessageBox, QVBoxLayout,
)

from ..controls import button, text_label
from ..core import WorkspaceError
from .engine import SyncConfig


class SyncDialog(QDialog):
    """! Configure one repository and resolve conflicts without exposing stored credentials.

    @param controller Host with status, configure and resolve operations for the current project.
    """

    def __init__(self, controller):
        super().__init__(controller.window)
        self.controller = controller
        self.setWindowTitle("Project sync")
        self.setMinimumWidth(460)
        self.resize(540, 420)
        layout = QVBoxLayout(self)
        layout.addWidget(text_label(controller.window.snapshot["workspace"]["name"], "heading"))
        self.status = text_label()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.local = button("Use local version")
        self.remote = button("Use remote version")
        self.local.clicked.connect(lambda: self._choose("local"))
        self.remote.clicked.connect(lambda: self._choose("remote"))
        choices = QHBoxLayout()
        choices.addWidget(self.local)
        choices.addWidget(self.remote)
        layout.addLayout(choices)
        self.enabled = QCheckBox("Sync this workspace with a private GitHub repository")
        layout.addWidget(self.enabled)
        fields = QFormLayout()
        self.repository = QLineEdit()
        self.repository.setPlaceholderText("owner/repository")
        self.key = QLineEdit()
        self.key.setPlaceholderText("Same key on every computer")
        self.interval = QComboBox()
        self.interval.addItem("Every minute", 60)
        self.interval.addItem("Every 10 seconds", 10)
        self.token = QLineEdit()
        self.token.setEchoMode(QLineEdit.EchoMode.Password)
        self.token.setPlaceholderText("Optional · use saved token or Git sign-in")
        self.forget = QCheckBox("Remove this repository’s saved token")
        self.forget.toggled.connect(self.token.setDisabled)
        fields.addRow("Private repository", self.repository)
        fields.addRow("Workspace key", self.key)
        fields.addRow("Check for changes", self.interval)
        fields.addRow("GitHub token", self.token)
        fields.addRow("", self.forget)
        layout.addLayout(fields)
        note = text_label("Everyone with repository access can read project history and attachments. "
                          "Sign in with Git or supply a token with Contents read and write access. "
                          "Tokens stay in Windows Credential Manager.", "muted")
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addStretch()
        row = QHBoxLayout()
        self.save = button("Save and sync", primary=True)
        self.save.clicked.connect(self._save)
        self.enabled.toggled.connect(lambda enabled: self.save.setText("Save and sync" if enabled else "Save"))
        cancel = button("Cancel")
        cancel.clicked.connect(self.reject)
        row.addStretch()
        row.addWidget(self.save)
        row.addWidget(cancel)
        layout.addLayout(row)
        config = controller.config
        if config:
            self.repository.setText(config.repository)
            self.key.setText(config.key)
            self.interval.setCurrentIndex(self.interval.findData(config.interval))
        self.enabled.setChecked(config.enabled if config else True)
        if not self.enabled.isChecked():
            self.save.setText("Save")
        self.refresh()

    def refresh(self):
        """! Reflect in-flight work and only offer decisions for the current comparison."""
        service = self.controller
        self.status.setText(service.detail)
        self.reviewed = service.conflict
        self.local.setVisible(bool(self.reviewed))
        self.remote.setVisible(bool(self.reviewed and self.reviewed.remote))
        for control in (self.local, self.remote, self.save):
            control.setEnabled(not service.busy)

    def _choose(self, side):
        reviewed = self.reviewed
        prompt = ("Replace the GitHub copy with this computer’s current project? Prior versions remain in Git."
                  if side == "local" else
                  "Replace this computer’s project with the GitHub copy? A local backup will be saved.")
        if QMessageBox.question(self, "Resolve project conflict", prompt,
                                defaultButton=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.controller.resolve(side, reviewed)
        except (OSError, WorkspaceError) as error:
            QMessageBox.warning(self, "Project sync", str(error))
            return
        self.accept()

    def _save(self):
        try:
            config = SyncConfig(self.repository.text().strip(), self.key.text().strip(),
                                self.interval.currentData(), self.enabled.isChecked())
            self.controller.configure(config, self.token.text().strip(), self.forget.isChecked())
        except (ValueError, OSError, WorkspaceError) as error:
            QMessageBox.warning(self, "Project sync", str(error))
            return
        self.accept()
