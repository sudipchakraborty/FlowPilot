"""! Export a project report or send its complete saved history by email."""

from pathlib import Path
from sqlite3 import Error as DatabaseError

from PySide6.QtCore import QIODevice, QSaveFile
from PySide6.QtWidgets import QComboBox, QDialog, QFileDialog, QHBoxLayout, QMessageBox, QVBoxLayout

from .background import BackgroundJob
from .controls import button, text_label
from .core import WorkspaceError
from .core.note_entries import note_entries, note_title
from .mailing_list import MailingListDialog
from .progress_mail import ProgressMailError, report_filename, send_progress_pdf
from .progress_pdf import render_progress_pdf


def _render(project, *, selected=None, date_range=None):
    notes = note_entries(project, selected=selected, date_range=date_range, include_styles=True)
    entries = [(stamp, body, styles) for _, stamp, body, styles in notes]
    if not entries:
        raise ValueError("No saved updates match this selection.")
    return render_progress_pdf(project["key"], project["title"], entries, note_field=project.get("noteField"))


def _verify_project(read, project):
    """! Recheck access and report content after a file or recipient picker closes."""
    try:
        snapshot = read()
    except (WorkspaceError, OSError, ValueError):
        raise ProgressMailError("Cannot verify workspace access. Reopen the project and try again.") from None
    current = next((row for row in snapshot["items"] if row["id"] == project["id"]), None)
    # The view projects its own history into "comments". Compare it to that same
    # field in the freshly authorized snapshot, including changes to styling.
    field = project.get("noteField", "comments")
    if (not current or field not in ("comments", "pendingTasks") or current.get(field, []) != project["comments"]
            or any(current[k] != project[k] for k in ("kind", "key", "title"))):
        raise ProgressMailError(f"The project changed. Reload and review {note_title(field)} before sharing.")


def export_progress(parent, project, read, protected_paths=(), *, selected=None, date_range=None):
    """! Save a filtered PDF atomically after verifying the full original project.

    @param selected Optional set of saved line addresses from the history.
    @param date_range Optional inclusive ISO day boundaries.
    @return Destination path on success, otherwise None.
    """
    field = project.get("noteField")
    filename, _ = QFileDialog.getSaveFileName(
        parent, f"Export {note_title(field)}", report_filename(project["key"], field), "PDF document (*.pdf)",
    )
    if not filename:
        return None
    try:
        path = Path(filename)
        if path.suffix.lower() != ".pdf":
            path = Path(filename + ".pdf")
            if path.exists() and QMessageBox.question(
                parent, "Replace PDF?", "A PDF with this name already exists. Replace it?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
            ) != QMessageBox.StandardButton.Yes:
                return None
        resolved = path.resolve()
        if any(p.resolve() == resolved or p.resolve() in resolved.parents for p in protected_paths):
            raise ValueError("Choose a destination outside FlowPilot's workspace files.")
        _verify_project(read, project)
        pdf = _render(project, selected=selected, date_range=date_range)
        output = QSaveFile(str(path))
        if not output.open(QIODevice.OpenModeFlag.WriteOnly):
            raise OSError(output.errorString())
        if output.write(pdf) != len(pdf) or not output.commit():
            raise OSError(output.errorString())
        return path
    except (OSError, RuntimeError, ValueError, ProgressMailError) as error:
        QMessageBox.warning(parent, f"Unable to export {note_title(field)}", str(error))
        return None


def _deliver(read, project, service, address, pdf, settings):
    _verify_project(read, project)
    send_progress_pdf(service, address, project["key"], project["title"], pdf,
                      expected_settings=settings, note_field=project.get("noteField"))


class SendProgressDialog(QDialog):
    """! Choose a recipient and submit one saved progress report to the workspace relay.

    @param project Committed project shown when Send was requested.
    @param mailing_list Recipient source for this account and workspace.
    @param service Outgoing email service on the workspace host, or None on a LAN client.
    @param read Callable returning an authorized, current workspace snapshot.
    @param setup Optional command to open the host's email settings.
    """

    def __init__(self, project, mailing_list, service, read, *, setup=None, parent=None):
        super().__init__(parent)
        self._project = project
        self._list = mailing_list
        self._service = service
        self._read = read
        self._setup = setup
        self._job = BackgroundJob(self)
        self._job.finished.connect(self._completed)
        field = project.get("noteField")
        self.setWindowTitle(f"Send {note_title(field)}")
        self.resize(520, 280)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        name = text_label(f"{project['key']} · {project['title']}", "heading")
        name.setWordWrap(True)
        layout.addWidget(name)
        total = len(project["comments"])
        noun = "task" if field == "pendingTasks" else "update"
        count = f"1 saved {noun}" if total == 1 else f"All {total} saved {noun}s"
        layout.addWidget(text_label(f"{report_filename(project['key'], field)}   ·   {count}", "muted"))
        self.sender = text_label(role="muted")
        self.sender.setWordWrap(True)
        layout.addWidget(self.sender)
        layout.addWidget(text_label("Recipient", "strong"))
        row = QHBoxLayout()
        self.recipient = QComboBox()
        self.recipient.setAccessibleName("Recipient")
        self.recipient.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.recipient.setMinimumContentsLength(18)
        row.addWidget(self.recipient, 1)
        manage = button("Mailing List…")
        manage.clicked.connect(self._manage)
        row.addWidget(manage)
        layout.addLayout(row)
        self.feedback = text_label()
        self.feedback.setWordWrap(True)
        self.feedback.setObjectName("errorText")
        self.feedback.hide()
        layout.addWidget(self.feedback)
        layout.addStretch()
        actions = QHBoxLayout()
        if setup and service is not None:
            settings = button("Email settings…")
            settings.setAutoDefault(False)
            settings.clicked.connect(self._configure)
            actions.addWidget(settings)
        actions.addStretch()
        cancel = button("Cancel")
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        self.submit = button("Send PDF", primary=True)
        self.submit.clicked.connect(self._submit)
        actions.addWidget(self.submit)
        layout.addLayout(actions)
        for control in (manage, cancel, self.submit):
            control.setAutoDefault(False)
        self._refresh_sender()
        self._refresh_addresses()
        self.recipient.currentIndexChanged.connect(self._selection)
        self.recipient.setFocus()

    def _refresh_sender(self):
        self._settings = None
        if self._service is None:
            self.sender.setText("Open the workspace on its host computer to send email.")
        else:
            try:
                self._settings = self._service.settings()
                self.sender.setText(f"From {self._settings.sender}" if self._settings.configured else
                                    "Set up outgoing email in Workspace settings → Email & notifications.")
            except (OSError, ValueError, DatabaseError):
                self.sender.setText("Unable to read the workspace email settings.")
        self._selection()

    def _refresh_addresses(self):
        addresses = self._list.addresses()
        self.recipient.clear()
        self.recipient.addItems(addresses)
        self.recipient.setPlaceholderText("Choose an email address" if addresses else "Add an address in Mailing List")
        self.recipient.setCurrentIndex(-1)
        self._selection()

    def _selection(self):
        self.feedback.hide()
        self.recipient.setToolTip(self.recipient.currentText())
        self.submit.setEnabled(self._settings is not None and self._settings.configured
                               and self.recipient.currentIndex() >= 0)

    def _manage(self):
        dialog = MailingListDialog(self._list, self)
        dialog.exec()
        dialog.deleteLater()
        self._refresh_addresses()

    def _configure(self):
        self._setup()
        self._refresh_sender()

    def _error(self, message):
        self.feedback.setText(message)
        self.feedback.show()

    def _submit(self):
        if self._job.running or not self.submit.isEnabled():
            return
        address = self.recipient.currentText()
        if address not in self._list.addresses():
            self._refresh_addresses()
            self._error("The mailing list changed. Choose a recipient again.")
            return
        try:
            pdf = _render(self._project)
        except (OSError, RuntimeError, ValueError):
            self._error("Unable to prepare the PDF. Check the project and try again.")
            return
        self.feedback.hide()
        self.submit.setText("Sending…")
        self.setEnabled(False)
        self._job.start(_deliver, self._read, self._project, self._service, address, pdf, self._settings)

    def reject(self):
        """! Prevent accidental resubmission while waiting for the relay."""
        if not self._job.running:
            super().reject()

    def _completed(self, _result, error):
        if error is None:
            self.accept()
            return
        self.setEnabled(True)
        self.submit.setText("Send PDF")
        kind = note_title(self._project.get("noteField"))
        self._error(str(error) if isinstance(error, ProgressMailError) else f"Unable to send {kind}.")
