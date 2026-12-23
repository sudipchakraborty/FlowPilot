"""! Shared character-format controls for the draft, saved rows and inline editor."""

from collections import defaultdict

from PySide6.QtCore import QEvent, QObject, QTimer, Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import QColorDialog, QMenu, QToolButton
from shiboken6 import isValid

from ..core.note_styles import style_runs
from ..note_formats import char_format, properties_for
from .note_delegate import LINE_TEXT_ROLE, STYLE_ROLE
from .styled_line import StyledLineEdit


_COLOURS = (("Red", "#e45252"), ("Orange", "#e58632"), ("Green", "#28ac78"),
            ("Blue", "#478fe7"), ("Purple", "#ab74ed"), ("Pink", "#e45b9c"))


def _swatch(colour):
    sample = QPixmap(14, 14)
    sample.fill(QColor(colour))
    return QIcon(sample)


def _common(styles, start, end):
    """! Show a toggle as active only when the whole selection shares the property."""
    common = None
    covered = start
    for run in styles:
        if run["end"] <= start or run["start"] >= end:
            continue
        if run["start"] > covered:
            return {}
        covered = run["end"]
        values = {key: run[key] for key in ("bold", "italic", "color") if key in run}
        common = values if common is None else {k: v for k, v in common.items() if values.get(k) == v}
    return common if common and covered >= end else {}


def _apply(line, length, runs, start, end, key, value):
    """! Update only the chosen attribute and preserve overlapping styles."""
    properties = [{} for _ in range(length)]
    for run in runs:
        fmt = {k: run[k] for k in ("bold", "italic", "color") if k in run}
        for offset in range(run["start"], run["end"]):
            properties[offset] = fmt.copy()
    for position in range(start, end):
        if value:
            properties[position][key] = value
        else:
            properties[position].pop(key, None)
    return list(style_runs(line, properties))


def _row_changes(notes, rows, key, value):
    """! Group selected lines into a single reversible action across dated notes."""
    updates = defaultdict(dict)
    for row in rows:
        note_id, line = row.data(Qt.ItemDataRole.UserRole)
        length = len(row.data(LINE_TEXT_ROLE))
        if length:
            updates[note_id][line] = _apply(line, length, row.data(STYLE_ROLE) or [], 0, length, key, value)
    changes = []
    for index, note in enumerate(notes):
        if not (lines := updates.get(note["id"])):
            continue
        spans = [run for run in note.get("styles", []) if run["line"] not in lines]
        spans.extend(run for runs in lines.values() for run in runs)
        updated = note.copy()
        if spans:
            updated["styles"] = sorted(spans, key=lambda run: (run["line"], run["start"]))
        else:
            updated.pop("styles", None)
        if updated != note:
            changes.append({"index": index, "before": note, "after": updated})
    return changes


class NoteFormatting(QObject):
    """! Bind one toolbar to the active selection, scoped to a single notes panel.

    @param composer Owner of the draft editor and format toolbar.
    @param history Saved rows with note IDs and editable text in the delegate roles.
    @param current_item Callback for the latest projected item.
    @param actions Revision-checked saved-line commands with undo support.
    """

    def __init__(self, composer, history, current_item, actions):
        super().__init__(composer)
        self.editor = composer.editor
        self.history = history
        self._item = current_item
        self._actions = actions
        self._target = self.editor
        bar = composer.format_bar
        bar.insertSpacing(bar.count() - 1, 5)

        def control(label, name, tip):
            button = QToolButton(composer)
            button.setText(label)
            button.setAccessibleName(name)
            button.setToolTip(tip)
            # Clicking a format must not dismiss a saved line's editor.
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            bar.insertWidget(bar.count() - 1, button)
            return button

        self.bold = control("B", "Bold", "Bold (Ctrl+B)")
        self.italic = control("I", "Italic", "Italic (Ctrl+I)")
        self.bold.setStyleSheet("QToolButton { font-weight: bold; min-width: 13px; }")
        self.italic.setStyleSheet("QToolButton { font-style: italic; min-width: 13px; }")
        for button, key in ((self.bold, "bold"), (self.italic, "italic")):
            button.setCheckable(True)
            button.clicked.connect(lambda checked, key=key: self._format(key, checked))
        self.colour = control("Colour", "Text colour", "Change text colour or restore the theme default")
        self.colour.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.colour.setStyleSheet("QToolButton::menu-indicator { subcontrol-position: center right; right: 5px; }")
        menu = QMenu(self.colour)
        self.colour.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.colour.setMenu(menu)
        menu.aboutToShow.connect(self._opening_palette)
        menu.addAction("Default colour").triggered.connect(lambda: self._format("color", None))
        menu.addSeparator()
        for label, colour in _COLOURS:
            action = menu.addAction(_swatch(colour), label)
            action.triggered.connect(lambda checked=False, value=colour: self._format("color", value))
        menu.addSeparator()
        menu.addAction("More colours…").triggered.connect(self._custom_colour)
        self.history.installEventFilter(self)
        self.editor.installEventFilter(self)
        self.editor.currentCharFormatChanged.connect(self._refresh)
        self.editor.selectionChanged.connect(self._refresh)
        self.history.itemSelectionChanged.connect(self._selection_changed)
        self.history.itemDelegate().editor_created.connect(self._watch_inline)
        self.history.reloaded.connect(menu.close)
        self.history.reloaded.connect(self._refresh)
        self._refresh()

    def _watch_inline(self, editor):
        editor.installEventFilter(self)
        editor.selectionChanged.connect(self._refresh)

    def _opening_palette(self):
        """! Keep the pending edit alive across popup activation and focus restoration."""
        editor = self._active()
        if not isinstance(editor, StyledLineEdit):
            return
        editor.setProperty("choosingColour", True)

        def finish():
            if isValid(editor):
                QTimer.singleShot(0, editor, lambda: editor.setProperty("choosingColour", False))

        self.colour.menu().aboutToHide.connect(finish, Qt.ConnectionType.SingleShotConnection)

    def _selection_changed(self):
        if self.history.selectedItems():
            self._target = self.history
        self._refresh()

    def eventFilter(self, watched, event):
        """! Route shortcuts locally, including while editing a word inside a saved row."""
        if event.type() == QEvent.Type.FocusIn:
            self._target = watched
            self._refresh()
        elif (event.type() == QEvent.Type.KeyPress and event.modifiers() == Qt.KeyboardModifier.ControlModifier
              and event.key() in (Qt.Key.Key_B, Qt.Key.Key_I)):
            self._target = watched
            self._refresh()
            (self.bold if event.key() == Qt.Key.Key_B else self.italic).click()
            return True
        return False

    def _active(self):
        if isinstance(self._target, StyledLineEdit):
            if isValid(self._target) and self._target.line_index.isValid() and self._target.isVisible():
                return self._target
            self._target = self.history
        if self._target is self.history and self.history.selectedItems():
            return self.history
        return self.editor

    def _properties(self, target):
        if target is self.editor:
            return properties_for(target.currentCharFormat())
        if target is self.history:
            shared = None
            for row in target.selectedItems():
                if text := row.data(LINE_TEXT_ROLE):
                    fmt = _common(row.data(STYLE_ROLE) or [], 0, len(text))
                    shared = fmt if shared is None else {k: v for k, v in shared.items() if fmt.get(k) == v}
                    if not shared:
                        break
            return shared or {}
        return _common(target.styles, *target.selected_range())

    def _refresh(self):
        props = self._properties(self._active())
        self.bold.setChecked(bool(props.get("bold")))
        self.italic.setChecked(bool(props.get("italic")))
        self.colour.setIcon(_swatch(props.get("color") or self.editor.palette().text().color()))

    def _custom_colour(self):
        target = self._active()
        snapshot = self._item()
        initial = QColor(self._properties(target).get("color") or target.palette().text().color())
        target.setProperty("choosingCustomColour", True)
        try:
            result = QColorDialog.getColor(initial, self.parent(), "Choose text colour")
        finally:
            if isValid(target):
                target.setProperty("choosingCustomColour", False)
        if isValid(target) and target is self._active() and self._item() == snapshot:
            target.setFocus()
            if result.isValid():
                self._format("color", result.name())

    def _format(self, key, value):
        target = self._active()
        if target is self.editor:
            target.mergeCurrentCharFormat(char_format({key: value}))
            target.setFocus()
        elif target is self.history:
            if item := self._item():
                changes = _row_changes(item["comments"], target.selectedItems(), key, value)
                self._actions.apply_in_place(changes)
        else:
            target.set_styles(_apply(target.line, len(target.text()), target.styles,
                                     *target.selected_range(), key, value))
            if key == "color":
                target.window().activateWindow()
            target.setFocus()
        self._refresh()
