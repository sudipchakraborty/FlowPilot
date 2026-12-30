"""! Bottom bar for the command console and Ask Prabha."""

from PySide6.QtCore import Signal, Slot
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLineEdit, QPlainTextEdit, QStackedWidget, QVBoxLayout, QWidget

from ..background import BackgroundJob
from ..controls import button
from .assistant import answer_question, ask_local_model
from .commands import CommandSyntaxError, parse_command
from .intents import interpret, resolve_intent
from .qwen_runtime import QwenRuntime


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


class CommandConsole(_InputPanel):
    """! Run exact commands immediately and review local model changes before executing.

    @param execute Host callback accepting a resolved Command.
    @param context Callable supplying the workspace snapshot and open project.
    @param access_error Host permission check returning an explanation or an empty string.
    @param runtime Local inference adapter with available() and complete().
    """

    def __init__(self, execute, context, access_error, runtime):
        super().__init__("Enter a command or type help", "Run", self._run)
        self.execute = execute
        self.context = context
        self.access_error = access_error
        self.runtime = runtime
        self.job = BackgroundJob(self)
        self.job.finished.connect(self._translated)
        self._request = None
        self._pending = None
        self.mode = QComboBox()
        self.mode.setAccessibleName("Command interpreter")
        self.mode.addItem("Auto · Qwen", "auto")
        self.mode.addItem("Local Qwen", "qwen")
        self.mode.addItem("Exact commands", "exact")
        self.mode.setToolTip("Auto runs exact commands first. Local Qwen interprets plain language on this PC.")
        self.row.insertWidget(1, self.mode)
        self.apply = button("Apply", primary=True)
        self.apply.clicked.connect(self._apply)
        self.cancel = button("Cancel")
        self.cancel.clicked.connect(self.discard)
        self.row.addWidget(self.cancel)
        self.row.addWidget(self.apply)
        self.mode.currentIndexChanged.connect(self._hint)
        self.mode.setCurrentIndex(0 if runtime.available() else 2)
        self._hint()
        self._controls()

    def _hint(self):
        self.entry.setPlaceholderText('Try “Create a project called River Bridge” or type help'
                                      if self.mode.currentData() != "exact" else 'Type a workspace command or help')

    def _controls(self):
        busy = self._request is not None
        self.entry.setReadOnly(busy)
        self.mode.setEnabled(not busy)
        self.send.setVisible(self._pending is None)
        self.send.setEnabled(not busy)
        self.send.setText("Reading…" if busy else "Run")
        self.apply.setVisible(self._pending is not None)
        self.cancel.setVisible(busy)

    def _run(self):
        if self._request is not None:
            return
        text = self.take_input("›")
        if not text:
            return
        snapshot, project = self.context()
        mode = self.mode.currentData()
        if mode != "qwen" or text.lower() == "help":
            try:
                command = parse_command(text, snapshot)
            except CommandSyntaxError as error:
                if mode == "exact":
                    self.output.appendPlainText(str(error))
                    return
            except ValueError as error:
                self.output.appendPlainText(str(error))
                return
            else:
                self.output.appendPlainText(self.execute(command) + "\n")
                return
        if self.job.running:
            self.output.appendPlainText("The previous inference is finishing. Retry in a moment.")
            self.entry.setText(text)
            return
        self._request = (text, snapshot["revision"], project)
        self._controls()
        self.entry.setText(text)
        self.job.start(interpret, self.runtime, text)

    def _check_context(self):
        snapshot, project = self.context()
        if (snapshot["revision"], project) != self._request[1:]:
            raise ValueError("The workspace or project changed. Review it and run the request again.")
        return snapshot, project

    @Slot(object, object)
    def _translated(self, data, error):
        if self._request is None:
            return
        try:
            if error:
                raise error if isinstance(error, ValueError) else ValueError("Local Qwen could not read the request.")
            snapshot, project = self._check_context()
            result = resolve_intent(data, self._request[0], snapshot, project)
            if reason := self.access_error(result):
                raise ValueError(reason)
        except ValueError as failure:
            self._finish(str(failure), retry=True)
            return
        if not result.changes_workspace:
            self._finish(self.execute(result))
            return
        self._pending = result
        self.output.appendPlainText(f"Local Qwen · Review before applying\n{result.output}")
        self._controls()

    def _apply(self):
        if self._pending is None:
            return
        try:
            self._check_context()
        except ValueError as error:
            self._finish(str(error), retry=True)
            return
        command, self._pending = self._pending, None
        self._finish(self.execute(command))

    def _finish(self, message, *, retry=False):
        self._request = self._pending = None
        self._controls()
        if not retry:
            self.entry.clear()
        self.output.appendPlainText(message + "\n")
        self.entry.setFocus()

    def discard(self):
        """! Invalidate a pending change or any late response when the console closes."""
        if self._request is not None:
            self._finish("Canceled. No changes made.", retry=True)


class OfflineTools(QFrame):
    """! Present two tools using injected command and workspace context callbacks.

    @param command Callback returning text for a resolved workspace command.
    @param context Callback returning the visible snapshot and selected project ID.
    @param access_error Permission check before acting on a model response.
    @param runtime Optional local Qwen inference adapter for the command console.
    @param model Optional initial model name for the local Ollama answer mode.
    """

    expansion_changed = Signal()

    def __init__(self, command, context, *, access_error, runtime=None, model="", parent=None):
        super().__init__(parent)
        self.setObjectName("offlineTools")
        self.context = context
        self.job = BackgroundJob(self)
        self.job.finished.connect(self._model_response)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 5, 24, 5)
        layout.setSpacing(2)
        self.pages = QStackedWidget()
        self.console = CommandConsole(command, context, access_error, runtime or QwenRuntime.configured())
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
        if not opened or page != 0:
            self.console.discard()
        self.pages.setCurrentIndex(page)
        self.pages.setVisible(opened)
        self.expansion_changed.emit()
        for index, control in enumerate(self.toggles):
            control.setChecked(opened and index == page)
        if opened:
            self.pages.currentWidget().entry.setFocus()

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
