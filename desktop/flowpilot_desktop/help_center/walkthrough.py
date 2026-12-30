"""! Illustrated step navigation for a native Qt help window."""

from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)


@dataclass(frozen=True)
class Step:
    """! Supply the navigation label, heading, Markdown paragraphs and an example widget."""

    name: str
    title: str
    paragraphs: tuple[str, ...]
    illustration: QWidget


class Walkthrough(QWidget):
    """! Present a sequence of examples without invoking any real workspace commands.

    @param steps Ordered, nonempty sequence of Step objects. The guide owns their widgets.
    """

    finished = Signal()

    def __init__(self, steps):
        super().__init__()
        self.steps = steps
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 15, 24, 16)
        layout.setSpacing(12)
        strip = QHBoxLayout()
        self.buttons = QButtonGroup(self)
        self.pages = QStackedWidget()
        for index, step in enumerate(steps):
            if index:
                line = QFrame()
                line.setFrameShape(QFrame.Shape.HLine)
                line.setObjectName("stepLine")
                strip.addWidget(line, 1)
            button = QPushButton(f"{index + 1}   {step.name}")
            button.setObjectName(f"step{index + 1}")
            button.setProperty("guideStep", True)
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setToolTip(step.title)
            self.buttons.addButton(button, index)
            strip.addWidget(button)
            self.pages.addWidget(self._page(step))
        self.buttons.idClicked.connect(self.select)
        layout.addLayout(strip)
        card = QFrame()
        card.setObjectName("guideCard")
        panel = QVBoxLayout(card)
        panel.setContentsMargins(0, 0, 0, 0)
        panel.setSpacing(0)
        panel.addWidget(self.pages, 1)
        controls = QHBoxLayout()
        controls.setSpacing(10)
        controls.setContentsMargins(22, 0, 24, 20)
        self.position = QLabel()
        self.position.setObjectName("guidePosition")
        controls.addWidget(self.position)
        controls.addStretch()
        self.previous = QPushButton("←  Back")
        self.previous.setObjectName("previousStep")
        self.previous.clicked.connect(lambda: self.select(self.pages.currentIndex() - 1))
        self.next = QPushButton()
        self.next.setObjectName("nextStep")
        self.next.setProperty("primary", True)
        self.next.clicked.connect(self._advance)
        for button in (self.previous, self.next):
            button.setAutoDefault(False)
            controls.addWidget(button)
        panel.addLayout(controls)
        layout.addWidget(card, 1)
        self.select(0)

    @staticmethod
    def _page(step):
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(22, 20, 26, 20)
        row.setSpacing(26)
        row.addWidget(step.illustration, 11)
        copy = QVBoxLayout()
        copy.setSpacing(14)
        copy.addStretch()
        heading = QLabel(step.title)
        heading.setObjectName("guideTitle")
        heading.setWordWrap(True)
        copy.addWidget(heading)
        for paragraph in step.paragraphs:
            label = QLabel()
            label.setTextFormat(Qt.TextFormat.MarkdownText)
            label.setText(paragraph)
            label.setWordWrap(True)
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            copy.addWidget(label)
        copy.addStretch()
        row.addLayout(copy, 10)
        return page

    def select(self, index):
        """! Jump to a step from the navigation strip or a matching search result."""
        self.pages.setCurrentIndex(index)
        self.buttons.button(index).setChecked(True)
        self.previous.setEnabled(index > 0)
        caption = f"Next · {self.steps[index + 1].name}" if index + 1 < len(self.steps) else "Explore help topics"
        self.next.setText(f"{caption}  →")
        self.position.setText(f"Step {index + 1} of {len(self.steps)}")

    def _advance(self):
        if self.pages.currentIndex() + 1 < len(self.steps):
            self.select(self.pages.currentIndex() + 1)
        else:
            self.finished.emit()
