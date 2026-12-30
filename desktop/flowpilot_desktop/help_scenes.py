"""! Scalable examples for the desktop walkthrough. All labels are sample data."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget


_INK = "#182f42"
_MUTED = "#50677a"
_TEAL = "#08746f"
_LINE = "#d5e1e7"
_LIGHT = "#f1f6f9"
_WHITE = "#ffffff"


class Example(QWidget):
    """! Paint one illustrative screen at the available logical size and device scale.

    @param name Step key identifying the sample interaction.
    @param description Accessible description of the illustrated action.
    """

    def __init__(self, name, description):
        super().__init__()
        self.setAccessibleName(f"Example · {description}")
        self.setMinimumSize(270, 218)
        self._name = name

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self.palette().highlight())
            painter.drawRoundedRect(self.rect(), 10, 10)
            scale = min(self.width() / 400, self.height() / 300)
            painter.translate((self.width() - 400 * scale) / 2, (self.height() - 300 * scale) / 2)
            painter.scale(scale, scale)
            scene = _Scene(painter)
            if self._name == "Workspace":
                scene.workspace()
            elif self._name in ("Project", "Task"):
                scene.form(task=self._name == "Task")
            elif self._name == "Board":
                scene.board()
            else:
                scene.progress()


class _Scene:
    """! Draw a small, read-only diagram with a pointer over the relevant control."""

    def __init__(self, painter):
        self.p = painter
        self.box(20, 35, 360, 244, "#180e3642", 12)
        self.box(20, 27, 360, 244, _WHITE, 12)

    def box(self, x, y, width, height, color, radius=5, *, border=None):
        self.p.setPen(QPen(QColor(border), 1.3) if border else Qt.PenStyle.NoPen)
        self.p.setBrush(QColor(color))
        self.p.drawRoundedRect(QRectF(x, y, width, height), radius, radius)

    def text(self, x, y, label, size=14, color=_INK, bold=False):
        font = QFont(self.p.font())
        font.setPixelSize(size)
        font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
        self.p.setFont(font)
        self.p.setPen(QColor(color))
        self.p.drawText(QPointF(x, y), label)

    def pointer(self, x, y):
        self.p.setPen(QPen(QColor("#f1a830"), 3))
        self.p.setBrush(QColor("#27ffc14d"))
        self.p.drawEllipse(QPointF(x, y), 19, 19)
        outline = QPen(QColor(_WHITE), 2)
        outline.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        self.p.setPen(outline)
        self.p.setBrush(QColor(_INK))
        tip = ((2, 3), (6, 34), (13, 26), (21, 40), (28, 36), (20, 22), (32, 21))
        self.p.drawPolygon(QPolygonF([QPointF(x + dx, y + dy) for dx, dy in tip]))

    def workspace(self):
        self.text(39, 52, "File     Edit     View     Help     Support     Theme", 13, bold=True)
        self.box(20, 64, 360, 1, _LINE, 0)
        self.box(20, 65, 154, 206, _INK, 10)
        self.box(20, 65, 154, 22, _INK, 0)
        self.box(155, 65, 19, 206, _INK, 0)
        self.text(34, 98, "Workspaces", 14, "#bcdae5", True)
        self.box(134, 78, 27, 27, "#345666", border="#72939e")
        self.text(140, 99, "+", 21, _WHITE, True)
        self.box(30, 120, 134, 36, "#285456", border="#4e8c8d")
        self.text(41, 143, "✓  Design team", 14, "#c4fff2", True)
        for index, label in enumerate(("All work", "Activity", "Projects")):
            self.text(39, 184 + 31 * index, label, 14, _WHITE)
        self.text(191, 103, "All work", 21, bold=True)
        self.text(191, 137, "List", 14, _TEAL, True)
        self.text(239, 137, "Board     Gantt", 14, _MUTED)
        self.box(190, 145, 170, 1, _LINE, 0)
        self.box(190, 143, 31, 3, _TEAL, 1)
        for i, width in enumerate((122, 88, 105)):
            self.box(193, 165 + 31 * i, 13, 13, "#f7fafb", 3, border=_LINE)
            self.box(218, 168 + 31 * i, width, 7, "#dce6eb", 3)
        self.pointer(148, 91)

    def form(self, *, task):
        self.text(43, 62, "Create item", 20, bold=True)
        self.box(42, 77, 316, 1, _LINE, 0)
        fields = (("Title", "Review layouts"), ("Type", "Task"), ("Parent", "Website refresh")) if task else (
            ("Title", "Website refresh"), ("Type", "Project"), ("Status", "Backlog"))
        for index, (label, value) in enumerate(fields):
            y = 91 + 40 * index
            self.text(44, y + 21, label, color=_MUTED)
            self.box(117, y, 240, 30, _WHITE, border=_TEAL if index == 0 else _LINE)
            self.text(128, y + 21, value, 14, bold=True)
            if index:
                self.text(335, y + 19, "⌄", 16, _MUTED)
        self.text(172, 241, "Cancel", color=_MUTED)
        self.box(240, 219, 117, 34, _TEAL, 7)
        self.text(256, 241, "Create item", 14, _WHITE, True)
        self.pointer(345, 242)

    def project(self, active):
        self.text(41, 61, "Website refresh", 21, bold=True)
        for x, name, width in ((41, "List", 28), (88, "Board", 44), (153, "Gantt", 44), (221, "Progress Info", 94)):
            current = name == active
            self.text(x, 95, name, 14, _TEAL if current else _MUTED, current)
            if current:
                self.box(x, 103, width, 3, _TEAL, 1)

    def board(self):
        self.project("Board")
        for x, label, dot in ((37, "Backlog", "#68738a"), (209, "In progress", "#6057e8")):
            self.box(x, 120, 154, 132, _LIGHT, 7)
            self.box(x + 12, 136, 10, 10, dot)
            self.text(x + 30, 146, label, 14, bold=True)
        dash = QPen(QColor("#98aebf"), 1.5, Qt.PenStyle.DashLine)
        self.p.setPen(dash)
        self.p.setBrush(Qt.BrushStyle.NoBrush)
        self.p.drawRoundedRect(QRectF(47, 162, 134, 68), 6, 6)
        self.text(84, 208, "→", 39, _TEAL, True)
        self.box(219, 162, 134, 68, _WHITE, 6, border=_TEAL)
        self.text(230, 186, "FP-2", 13, _MUTED)
        self.text(230, 211, "Review layouts", 14, bold=True)
        self.pointer(344, 228)

    def progress(self):
        self.project("Progress Info")
        self.box(41, 121, 315, 78, _WHITE, 6, border=_TEAL)
        self.text(54, 145, "Layouts approved.", 15)
        self.box(41, 212, 107, 34, _LIGHT, 6, border=_LINE)
        self.text(55, 234, "Export PDF", 14, _MUTED, True)
        self.box(228, 212, 128, 34, _TEAL, 7)
        self.text(249, 234, "Save update", 14, _WHITE, True)
        self.pointer(345, 239)
