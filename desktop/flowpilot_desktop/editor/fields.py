"""@file Reusable native field controls for creating and editing work items."""

from PySide6.QtCore import QDate, QSignalBlocker, Signal
from PySide6.QtWidgets import (
    QCalendarWidget, QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLineEdit, QMenu, QPlainTextEdit, QToolButton,
    QWidget, QWidgetAction,
)

from .model import KIND_LABELS, PRIORITY_LABELS, item_path


def set_options(combo, options, selected):
    """Populate a native selector with label/value pairs and select its value."""
    with QSignalBlocker(combo):
        combo.clear()
        current_index = 0
        for index, (label, value) in enumerate(options):
            combo.addItem(label, value)
            if value == selected:
                current_index = index
        combo.setCurrentIndex(current_index)


class OptionalDate(QWidget):
    """! Editable date with a native popup calendar and a configurable text format.

    @param date_format Qt display format used for calendar selection and parsing.
    @param compact Use an arrow beside the text field to fit narrow columns.
    """

    changed = Signal()

    def __init__(self, field_name, parent=None, *, date_format='yyyy-MM-dd', compact=False):
        super().__init__(parent)
        self.date_format = date_format
        self.editor = QLineEdit()
        self.editor.setAccessibleName(field_name)
        self.editor.setPlaceholderText(date_format.upper())
        self.editor.setClearButtonEnabled(not compact)
        self.editor.setMaxLength(len(date_format))
        self.calendar = QCalendarWidget()
        self.calendar.setDateRange(QDate(1, 1, 1), QDate(9999, 12, 31))
        self.menu = QMenu(self)
        calendar_action = QWidgetAction(self.menu)
        calendar_action.setDefaultWidget(self.calendar)
        self.menu.addAction(calendar_action)
        calendar_button = QToolButton()
        calendar_button.setText('▾' if compact else 'Calendar')
        calendar_button.setAccessibleName(f'Choose {field_name.lower()}')
        if compact:
            self.editor.setFixedWidth(self.editor.fontMetrics().horizontalAdvance('88.88.8888') + 26)
            calendar_button.setToolTip('Choose date from calendar')
            calendar_button.setStyleSheet('QToolButton { padding: 6px 8px; } QToolButton::menu-indicator { image: none; }')
        calendar_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        calendar_button.setMenu(self.menu)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.editor, 1)
        layout.addWidget(calendar_button)
        self.editor.textChanged.connect(self.changed)
        self.menu.aboutToShow.connect(self._current_date)
        self.calendar.clicked.connect(self._select_date)
        self.calendar.activated.connect(self._select_date)

    def date(self):
        """! Return an invalid QDate for empty or incomplete input, without silently correcting it."""
        return QDate.fromString(self.editor.text(), self.date_format)

    def _current_date(self):
        date = self.date()
        self.calendar.setSelectedDate(date if date.isValid() else QDate.currentDate())

    def _select_date(self, date):
        self.editor.setText(date.toString(self.date_format))
        self.menu.close()

    def set_value(self, value):
        """! Display the supplied date text or an empty field."""
        self.editor.setText(value or '')

    def value(self):
        """@return Entered date text or None when the field is empty."""
        return self.editor.text().strip() or None


class ItemFields(QWidget):
    """An item form shared between creation and editing dialogs."""

    changed = Signal()

    def __init__(self, include_parent=False, parent=None):
        super().__init__(parent)
        self.title = QLineEdit()
        self.title.setMaxLength(160)
        self.title.setPlaceholderText('What needs to be done?')
        self.kind = QComboBox()
        self.status = QComboBox()
        self.priority = QComboBox()
        self.assignee = QComboBox()
        self.parent_selector = QComboBox() if include_parent else None
        self.start_date = OptionalDate('Start date')
        self.due_date = OptionalDate('Due date')
        self.issue = QCheckBox('Mark as an issue')
        self.description = QPlainTextEdit()
        self.description.setPlaceholderText('Add details, decisions, or acceptance criteria')
        self.description.setTabChangesFocus(True)
        self.description.setMinimumHeight(95)
        form = QFormLayout(self)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.addRow('&Title', self.title)
        form.addRow('T&ype', self.kind)
        if self.parent_selector is not None:
            form.addRow('P&arent', self.parent_selector)
            self.parent_selector.currentIndexChanged.connect(self.changed)
        form.addRow('&Status', self.status)
        form.addRow('P&riority', self.priority)
        form.addRow('Assi&gnee', self.assignee)
        form.addRow('Start &date', self.start_date)
        form.labelForField(self.start_date).setBuddy(self.start_date.editor)
        form.addRow('D&ue date', self.due_date)
        form.labelForField(self.due_date).setBuddy(self.due_date.editor)
        form.addRow('Issue', self.issue)
        form.addRow('D&escription', self.description)
        for combo in (self.kind, self.status, self.priority, self.assignee):
            combo.currentIndexChanged.connect(self.changed)
        self.title.textChanged.connect(self.changed)
        self.start_date.changed.connect(self.changed)
        self.due_date.changed.connect(self.changed)
        self.issue.toggled.connect(self.changed)
        self.description.textChanged.connect(self.changed)

    def load(self, snapshot, values):
        """Populate the form using the supplied workspace and explicit item defaults."""
        with QSignalBlocker(self):
            self.title.setText(values.get('title', ''))
            set_options(self.kind, ((label, kind) for kind, label in KIND_LABELS.items()), values.get('kind', 'task'))
            set_options(self.status, ((entry['name'], entry['id']) for entry in snapshot['statuses']), values.get('statusId'))
            set_options(self.priority, ((label, priority) for priority, label in PRIORITY_LABELS.items()), values.get('priority', 'medium'))
            people = [(member['name'], member['id']) for member in snapshot['members']]
            set_options(self.assignee, [('Unassigned', None), *people], values.get('assigneeId'))
            self.start_date.set_value(values.get('startDate'))
            self.due_date.set_value(values.get('dueDate'))
            self.issue.setChecked(values.get('isIssue', False))
            self.description.setPlainText(values.get('description', ''))
            if self.parent_selector is not None:
                by_id = {item['id']: item for item in snapshot['items']}
                parents = [
                    (f"{item_path(by_id, item['id'])} ({item['key']})", item['id'])
                    for item in snapshot['items']
                ]
                set_options(self.parent_selector, [('Workspace root', None), *parents], values.get('parentId'))

    def values(self):
        """@return Values using the shared workspace action field names."""
        values = {
            'title': self.title.text().strip(),
            'kind': self.kind.currentData(),
            'statusId': self.status.currentData(),
            'priority': self.priority.currentData(),
            'assigneeId': self.assignee.currentData(),
            'startDate': self.start_date.value(),
            'dueDate': self.due_date.value(),
            'isIssue': self.issue.isChecked(),
            'description': self.description.toPlainText(),
        }
        if self.parent_selector is not None:
            values['parentId'] = self.parent_selector.currentData()
        return values
