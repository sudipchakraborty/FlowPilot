"""! Add selection replacement to Qt's native text editing menu."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QLineEdit, QPlainTextEdit, QTextEdit, QVBoxLayout
from shiboken6 import isValid


def ask_replacement(parent, text: str, *, multiline=True) -> str | None:
    """! Edit a literal selection without changing its source until confirmation.

    @param parent Widget owning the prompt.
    @param text Selected text to prefill.
    @param multiline Allow paragraph breaks when replacing draft or history text.
    @return The replacement, or None when canceled.
    """
    dialog = QDialog(parent)
    dialog.setWindowTitle('Replace')
    layout = QVBoxLayout(dialog)
    prompt = QLabel('Replace selected text with')
    layout.addWidget(prompt)
    field = QPlainTextEdit() if multiline else QLineEdit()
    field.setAccessibleName(prompt.text())
    layout.addWidget(field)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    if multiline:
        field.setPlainText(text)
        read = field.toPlainText
    else:
        def validate(value):
            valid = not value or value.splitlines() == [value]
            buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(valid)
            prompt.setText(field.accessibleName() if valid else 'Enter a single line of text.')

        field.textChanged.connect(validate)
        field.setText(text)
        read = field.text
    field.selectAll()
    dialog.resize(480, 245 if multiline else dialog.sizeHint().height())
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    if not isValid(dialog):
        return None
    dialog.deleteLater()
    return read() if accepted else None


def _selection(editor):
    """! Snapshot the selection and its source to recheck after a nested event loop."""
    if isinstance(editor, QLineEdit):
        return editor.text(), editor.selectionStart(), editor.selectedText()
    cursor = editor.textCursor()
    text = cursor.selectedText().replace('\u2029', '\n')
    return editor.document(), editor.document().revision(), cursor.selectionStart(), text


def _replace(editor, selection):
    """! Restrict the change to the originally highlighted span, even during refresh."""
    text = selection[-1]
    if not text or editor.isReadOnly() or _selection(editor) != selection:
        return
    multiline = isinstance(editor, QTextEdit)
    editor.setProperty('replacingSelection', True)
    try:
        value = ask_replacement(editor, text, multiline=multiline)
    finally:
        if isValid(editor):
            editor.setProperty('replacingSelection', False)
    if not isValid(editor) or not editor.isVisible() or editor.isReadOnly() or _selection(editor) != selection:
        return
    editor.window().activateWindow()
    editor.setFocus()
    if value is not None and value != text:
        if multiline:
            editor.insertPlainText(value)
        else:
            editor.insert(value)


def install_text_menu(editor: QLineEdit | QTextEdit):
    """! Keep native editing commands and add an undoable plain-text Replace action.

    @param editor Single-line or rich text editor to receive the context menu.
    """
    key = QKeySequence('Ctrl+H')
    shortcut = QShortcut(key, editor)
    shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
    shortcut.activated.connect(lambda: _replace(editor, _selection(editor)))

    def show(point):
        selection = _selection(editor)
        target = editor.viewport() if isinstance(editor, QTextEdit) else editor
        menu = editor.createStandardContextMenu()
        menu.addSeparator()
        action = menu.addAction('Replace…')
        action.setShortcut(key)
        action.setEnabled(bool(selection[-1]) and not editor.isReadOnly())
        action.triggered.connect(lambda: _replace(editor, selection))
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(target.mapToGlobal(point))

    editor.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    editor.customContextMenuRequested.connect(show)
