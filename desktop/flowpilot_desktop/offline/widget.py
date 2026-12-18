"""! Bottom bar for the command console and Ask Prabha."""

from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLineEdit, QPlainTextEdit, QStackedWidget, QVBoxLayout, QWidget

from ..background import BackgroundJob
from ..controls import button
from .assistant import answer_question, ask_local_model


class _InputPanel(QWidget):
    def __init__(self, placeholder, action, submit):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        self.output = QPlainTextEdit()
        self.output.setAccessibleName(f"{action} output")
        self.output.setReadOnly(True)
        self.output.document().setMaximumBlockCount(450)
        self.output.setMinimumHeight(82)
        self.output.setMaximumHeight(132)
        layout.addWidget(self.output)
        self.row = QHBoxLayout()
        self.entry = QLineEdit()
        self.entry.setAccessibleName(placeholder)
        self.entry.setPlaceholderText(placeholder)
        self.entry.setMaxLength(1000)
        self.send = button(action, primary=True)
        self.send.clicked.connect(submit)
        self.entry.returnPressed.connect(submit)
        self.row.addWidget(self.entry, 1)
        self.row.addWidget(self.send)
        layout.addLayout(self.row)

    def take_input(self, prefix):
        text = self.entry.text().strip()
        if text:
            self.output.appendPlainText(f"{prefix} {text}")
            self.entry.clear()
        return text


class OfflineTools(QFrame):
    """! Present two tools using injected command and workspace context callbacks.

    @param command Callback returning text for a typed workspace command.
    @param context Callback returning the visible snapshot and selected project ID.
    @param model Optional initial model name for the local Ollama answer mode.
    """

    def __init__(self, command, context, *, model="", parent=None):
        super().__init__(parent)
        self.setObjectName("offlineTools")
        self.command = command
        self.context = context
        self.job = BackgroundJob(self)
        self.job.finished.connect(self._model_response)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 5, 24, 5)
        layout.setSpacing(2)
        self.pages = QStackedWidget()
        self.console = _InputPanel('Type a workspace command, or type help', "Run", self._run)
        self.prabha = _InputPanel("Ask about projects, deadlines, or issues", "Ask", self._ask)
        self.mode = QComboBox()
        self.mode.setAccessibleName("Ask Prabha answer mode")
        self.mode.addItem("Workspace answers", False)
        self.mode.addItem("Local Ollama", True)
        self.prabha.row.insertWidget(1, self.mode)
        self.model_entry = QLineEdit(model)
        self.model_entry.setAccessibleName("Installed Ollama model name")
        self.model_entry.setPlaceholderText("Installed model name")
        self.model_entry.setMaxLength(128)
        self.model_entry.setMaximumWidth(205)
        self.model_entry.hide()
        self.prabha.row.insertWidget(2, self.model_entry)
        self.mode.currentIndexChanged.connect(lambda _: self.model_entry.setVisible(bool(self.mode.currentData())))
        self.pages.addWidget(self.console)
        self.pages.addWidget(self.prabha)
        self.pages.hide()
        layout.addWidget(self.pages)
        self._actions = QHBoxLayout()
        self._actions.setSpacing(8)
        self.console_button = button("Command console")
        self.prabha_button = button("Ask Prabha")
        self.toggles = (self.console_button, self.prabha_button)
        for index, control in enumerate(self.toggles):
            control.setCheckable(True)
            control.clicked.connect(lambda _checked, page=index: self.toggle(page))
        self._actions.addWidget(self.console_button)
        self._actions.addStretch()
        self._actions.addWidget(self.prabha_button)
        layout.addLayout(self._actions)

    def prepend_control(self, control):
        """! Place a host-provided control before the console when space is available."""
        self._actions.insertWidget(0, control)

    def toggle(self, page):
        """! Open the given tool or collapse it when it is already open."""
        opened = self.pages.isHidden() or self.pages.currentIndex() != page
        self.pages.setCurrentIndex(page)
        self.pages.setVisible(opened)
        for index, control in enumerate(self.toggles):
            control.setChecked(opened and index == page)
        if opened:
            self.pages.currentWidget().entry.setFocus()

    def _run(self):
        command = self.console.take_input("›")
        if command:
            self.console.output.appendPlainText(self.command(command) + "\n")

    def _ask(self):
        if self.job.running:
            return
        question = self.prabha.take_input("You")
        if not question:
            return
        snapshot, project_id = self.context()
        if self.mode.currentData():
            self.prabha.send.setEnabled(False)
            self.prabha.output.appendPlainText("Prabha is using the local model…")
            self.job.start(ask_local_model, self.model_entry.text().strip(), question, snapshot, project_id)
        else:
            self._model_response(answer_question(question, snapshot, project_id), None)

    def _model_response(self, text, error):
        if error:
            text = str(error) if isinstance(error, ValueError) else "Unable to reach the local Ollama model."
        self.prabha.send.setEnabled(True)
        self.prabha.output.appendPlainText(f"Prabha\n{text}\n")
