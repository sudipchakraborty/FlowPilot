"""! Drop-in Qt help window with local search and an illustrated walkthrough."""

from functools import partial

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QSizePolicy,
    QStackedWidget, QTabBar, QToolButton, QVBoxLayout, QWidget,
)

from .walkthrough import Step, Walkthrough

__all__ = ["HelpWindow", "Step"]


def _search_text(text):
    """! Match straight apostrophes from the keyboard and hyphenated commands in the guide."""
    return text.casefold().replace("’", "'").replace("-", " ").replace("*", "")


_STYLE = """
QFrame#helpHeader, QFrame#helpFooter { background: palette(base); }
QFrame#helpHeader { border-bottom: 1px solid palette(mid); }
QFrame#helpFooter { border-top: 1px solid palette(mid); }
QLabel#helpTitle { font-size: 23px; font-weight: 700; }
QTabBar#helpTabs::tab { background: transparent; padding: 10px 16px; }
QTabBar#helpTabs::tab:selected { color: palette(link); border-bottom: 3px solid palette(link); }
QTabBar#helpTabs::tab:hover { background: palette(light); }
QScrollArea { background: transparent; border: 0; }
QFrame#guideCard, QFrame#helpEntry {
    background: palette(base); border: 1px solid palette(mid); border-radius: 12px;
}
QPushButton[guideStep="true"] { background: transparent; border-color: transparent; padding: 6px 12px; }
QPushButton[guideStep="true"]:hover { background: palette(light); }
QPushButton[guideStep="true"]:checked { background: palette(highlight); color: palette(highlighted-text); }
QPushButton[guideStep="true"]:focus { border-color: palette(link); }
QFrame#stepLine { color: palette(mid); max-height: 1px; }
QLabel#guideTitle { font-size: 25px; font-weight: 700; }
QLabel#guidePosition { color: palette(link); font-weight: 600; }
QToolButton { border: 1px solid transparent; background: transparent; color: palette(link); }
QToolButton:disabled { color: palette(placeholder-text); }
QToolButton#entryTitle { padding: 10px 12px; color: palette(text); }
QToolButton#entryTitle:checked { color: palette(link); }
QToolButton:hover { background: palette(light); }
QToolButton:focus { border-color: palette(link); }
"""


class _Entry(QFrame):
    """! Keyboard-operable disclosure with selectable answer text."""

    def __init__(self, title, answer):
        super().__init__()
        self.setObjectName("helpEntry")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(0)
        self.button = QToolButton()
        self.button.setObjectName("entryTitle")
        self.button.setCheckable(True)
        self.button.setText(title)
        self.button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.button)
        self.answer = QLabel()
        self.answer.setTextFormat(Qt.TextFormat.MarkdownText)
        self.answer.setText(answer)
        self.answer.setWordWrap(True)
        self.answer.setContentsMargins(36, 1, 22, 15)
        self.answer.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.answer)
        self.button.toggled.connect(self._expand)
        self._expand(False)

    def _expand(self, opened):
        self.button.setArrowType(Qt.ArrowType.DownArrow if opened else Qt.ArrowType.RightArrow)
        self.answer.setVisible(opened)


class HelpWindow(QDialog):
    """! Show a searchable manual without blocking the parent application.

    @param title Caption for the window and its heading.
    @param steps Sequence of illustrated Step objects.
    @param topics Sequence of (heading, Markdown body) pairs.
    @param faq Sequence of (question, Markdown answer) pairs.
    @param actions Optional host QActions including their live enabled states.
    @param parent Owning window. No application data is read here.
    """

    def __init__(self, title, steps, topics, faq, *, actions=(), parent=None):
        super().__init__(parent)
        self.setObjectName("helpWindow")
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.setStyleSheet(_STYLE)
        self.setMinimumSize(710, 455)
        available = self.screen().availableGeometry()
        self.resize(min(940, available.width() - 48), min(638, available.height() - 62))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._header(title))

        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)
        self.guide = Walkthrough(steps)
        self.guide.finished.connect(lambda: self.tabs.setCurrentIndex(1))
        self._add_page(self.guide)
        self._search_index = self.tabs.count()
        self._build_index(steps, topics, faq)
        self.tabs.currentChanged.connect(self._switch_page)
        self.search.textChanged.connect(self._filter)
        layout.addWidget(self._footer(actions))

    def _build_index(self, steps, topics, faq):
        """! Keep expanded topics and scroll positions intact while showing search matches."""
        self.results = []
        entries = QWidget()
        column = QVBoxLayout(entries)
        column.setContentsMargins(24, 18, 24, 18)
        for index, step in enumerate(steps):
            link = QPushButton(f"Getting started   /   {step.title}   →")
            link.setAutoDefault(False)
            link.clicked.connect(partial(self._open_step, index))
            column.addWidget(link)
            text = " ".join((self.tabs.tabText(0), step.name, step.title, *step.paragraphs))
            self.results.append((_search_text(text), link))
        for tab, section in enumerate((topics, faq), start=1):
            section_widget = QWidget()
            section_layout = QVBoxLayout(section_widget)
            section_layout.setContentsMargins(24, 18, 24, 18)
            section_layout.setSpacing(9)
            for index, (heading, answer) in enumerate(section):
                entry = _Entry(heading, answer)
                entry.button.setChecked(index == 0)
                section_layout.addWidget(entry)
                result = _Entry(heading, answer)
                column.addWidget(result)
                text = f"{self.tabs.tabText(tab)} {heading} {answer}"
                self.results.append((_search_text(text), result))
            section_layout.addStretch()
            self._add_page(section_widget)
        self.empty = QLabel("No matching help. Try a shorter search, such as “task” or “sync”.")
        self.empty.setObjectName("noResults")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(self.empty)
        column.addStretch()
        self._add_page(entries)

    def _header(self, title):
        header = QFrame()
        header.setObjectName("helpHeader")
        layout = QVBoxLayout(header)
        layout.setContentsMargins(22, 16, 22, 1)
        row = QHBoxLayout()
        row.setSpacing(11)
        if not self.windowIcon().isNull():
            logo = QLabel()
            logo.setPixmap(self.windowIcon().pixmap(32, 32))
            row.addWidget(logo)
        heading = QLabel(title)
        heading.setObjectName("helpTitle")
        row.addWidget(heading, 1)
        self.search = QLineEdit()
        self.search.setObjectName("helpSearch")
        self.search.setPlaceholderText("Search all help   (Ctrl+F)")
        self.search.setAccessibleName("Search all help")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(260)
        QShortcut(QKeySequence.StandardKey.Find, self, activated=self._focus_search)
        row.addWidget(self.search)
        layout.addLayout(row)
        self.tabs = QTabBar()
        self.tabs.setObjectName("helpTabs")
        self.tabs.setDrawBase(False)
        self.tabs.setExpanding(False)
        for tab in ("Getting started", "Help topics", "FAQ"):
            self.tabs.addTab(tab)
        layout.addWidget(self.tabs)
        return header

    def _add_page(self, content):
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(content)
        self.pages.addWidget(area)

    def _footer(self, actions):
        footer = QFrame()
        footer.setObjectName("helpFooter")
        row = QHBoxLayout(footer)
        row.setContentsMargins(16, 10, 22, 10)
        for action in actions:
            button = QToolButton()
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
            button.setDefaultAction(action)
            row.addWidget(button)
        row.addStretch()
        close = QPushButton("Close")
        close.setAutoDefault(False)
        close.clicked.connect(self.close)
        row.addWidget(close)
        return footer

    def _focus_search(self):
        self.search.setFocus()
        self.search.selectAll()

    def _open_step(self, index):
        self.tabs.setCurrentIndex(0)
        self.guide.select(index)
        self.guide.buttons.button(index).setFocus()

    def _switch_page(self, index):
        self.pages.setCurrentIndex(index)
        if index != self._search_index and self.search.text().strip():
            self.search.clear()

    def _filter(self, text):
        """! Match all words across steps and articles. Clearing returns to the previous tab."""
        words = _search_text(text).split()
        index = self._search_index
        if not words:
            if self.tabs.count() > index:
                if self.tabs.currentIndex() == index:
                    self.tabs.setCurrentIndex(self._previous_tab)
                self.tabs.removeTab(index)
            return
        if self.tabs.count() == index:
            self._previous_tab = self.tabs.currentIndex()
            self.tabs.addTab("Search results")
            self.tabs.setCurrentIndex(index)
        count = 0
        for haystack, widget in self.results:
            matches = all(word in haystack for word in words)
            widget.setVisible(matches)
            if matches:
                count += 1
                if isinstance(widget, _Entry):
                    widget.button.setChecked(True)
        self.empty.setVisible(count == 0)
        self.tabs.setTabText(index, f"Search results ({count})")
        self.pages.currentWidget().verticalScrollBar().setValue(0)
