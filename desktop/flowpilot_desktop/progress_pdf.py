"""! Render a project progress report directly to PDF without HTML or temporary files."""

import re
from collections.abc import Iterable
from contextlib import ExitStack
from datetime import date

from PySide6.QtCore import QBuffer, QIODevice, QMarginsF, QPointF, QRectF, QStandardPaths, Qt
from PySide6.QtGui import (
    QColor, QFont, QFontDatabase, QFontMetricsF, QGuiApplication, QPageLayout, QPageSize, QPainter,
    QPdfWriter, QPen, QTextLayout, QTextOption,
)

from .core.comment_text import CHECKED, checkbox_state, is_dated_stamp


_INK = QColor("#182d3e")
_TEAL = QColor("#08746f")
_MUTED = QColor("#526779")
_RULE = QColor("#cedde0")


def render_progress_pdf(project_key: str, project_title: str, entries: Iterable[tuple[str, str]]) -> bytes:
    """! Produce one A4 report suitable for saving or attaching to an email.

    @param project_key Project reference printed on every page.
    @param project_title Full project name for the first page and PDF title.
    @param entries Pairs of date or timestamp and plain body in display order.
        A DD.MM.YYYY: label creates a date column beside the text.
    @return PDF bytes including the supplied entries only. Requires a running Qt GUI application.
    """
    if not isinstance(QGuiApplication.instance(), QGuiApplication):
        raise RuntimeError("Start a Qt application before rendering a progress report.")
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    writer = QPdfWriter(buffer)
    writer.setCreator("FlowPilot")
    writer.setTitle(f"{project_key} - {project_title} - Progress Info")
    writer.setResolution(144)  # Two layout units per point, independent of display scaling.
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(42, 35, 42, 35), QPageLayout.Unit.Point)
    with ExitStack() as stack:
        # The Windows offscreen platform exposes no fonts. Register system fonts
        # only for this render so a headless export cannot become boxes of ink.
        if not QFontDatabase.families():
            for name in ("segoeui.ttf", "seguisb.ttf", "segoeuib.ttf", "Nirmala.ttc", "msyh.ttc"):
                path = QStandardPaths.locate(QStandardPaths.StandardLocation.FontsLocation, name)
                if path and (font_id := QFontDatabase.addApplicationFont(path)) >= 0:
                    stack.callback(QFontDatabase.removeApplicationFont, font_id)
            if not QFontDatabase.families():
                raise OSError("No system fonts are available for the progress report.")
        painter = stack.enter_context(QPainter(writer))
        if not painter.isActive():
            raise OSError("Cannot start the PDF writer.")
        _Report(writer, painter, project_key).draw(project_title, entries)
    return bytes(buffer.data())


class _Report:
    """! Lay out dated notes with hanging list indents and repeated page headers."""

    def __init__(self, writer, painter, key):
        self.writer = writer
        self.painter = painter
        self.width = writer.width()
        self.bottom = writer.height() - 84
        self.key = key
        self.exported = date.today().strftime("%d %b %Y")
        self.page = 0
        self.title = QFont("Segoe UI", 23, QFont.Weight.Bold)
        self.label = QFont("Segoe UI", 11, QFont.Weight.DemiBold)
        self.body = QFont("Segoe UI", 11)
        self.small = QFont("Segoe UI", 9)
        self.date_width = QFontMetricsF(self.label, writer).horizontalAdvance("88.88.8888:") + 28
        self.wrap = QTextOption()
        self.wrap.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)

    def _start_page(self):
        if self.page:
            self._footer()
            if not self.writer.newPage():
                raise OSError("Cannot add another PDF page.")
        self.page += 1
        p = self.painter
        p.setFont(self.label)
        p.setPen(_TEAL)
        p.drawText(0, 25, "Progress Info")
        key = p.fontMetrics().elidedText(self.key, Qt.TextElideMode.ElideMiddle, self.width // 2)
        p.drawText(self.width - p.fontMetrics().horizontalAdvance(key), 25, key)
        p.fillRect(0, 46, self.width, 2, _TEAL)
        self.y = 79

    def _footer(self):
        p = self.painter
        footer = self.writer.height() - 8
        p.fillRect(0, footer - 40, self.width, 2, _RULE)
        p.setPen(_MUTED)
        p.setFont(self.small)
        p.drawText(0, footer, f"FlowPilot    /    Exported {self.exported}")
        number = f"Page {self.page}"
        p.drawText(self.width - p.fontMetrics().horizontalAdvance(number), footer, number)

    def draw(self, title, entries):
        """! Keep each timestamp with its first lines, even near page boundaries."""
        self._start_page()
        self._paragraph(title, self.title)
        row_height = QFontMetricsF(self.body, self.writer).height() + 8
        previous_dated = False
        for stamp, body in entries:
            rows = body.splitlines()
            dated = is_dated_stamp(stamp)
            # Only ordinary timestamps occupy their own line above the text.
            gap = 33 if dated else 33 + 43
            if self.y + gap + min(3, len(rows)) * row_height > self.bottom:
                self._start_page()
            else:
                if dated and previous_dated:
                    self.painter.setPen(QPen(_RULE, 1.5, Qt.PenStyle.DashLine))
                    self.painter.drawLine(QPointF(0, self.y + 13), QPointF(self.width, self.y + 13))
                self.y += 33
            self._stamp(stamp)
            for row in rows:
                if not row.strip():
                    self.y += 18
                else:
                    self._paragraph(row, self.body, stamp, left=self.date_width if dated else 0)
            previous_dated = dated
        self._footer()

    def _stamp(self, text, *, continued=False):
        """! Place the date beside the first line and repeat it after a page break."""
        self.painter.setFont(self.label)
        self.painter.setPen(_TEAL)
        if is_dated_stamp(text):
            self.painter.drawText(QPointF(0, self.y + self.painter.fontMetrics().ascent()), text)
            if continued:
                self.painter.setFont(self.small)
                self.painter.setPen(_MUTED)
                self.painter.drawText(QPointF(0, self.y + 43), "(continued)")
            return
        self.painter.fillRect(0, int(self.y + 3), 6, 23, _TEAL)
        if continued:
            text += " (continued)"
        self.painter.drawText(QPointF(20, self.y + 22), text)
        self.y += 43

    def _paragraph(self, text, font, stamp=None, *, left=0):
        # Layout literal text so pasted markup cannot introduce remote or local resources.
        checked, marker, indent = None, "", 0
        if stamp is not None:
            checked = checkbox_state(text)
            if checked is not None:
                text, indent = text[len(CHECKED):], 34
            elif text.startswith("- "):
                text, marker, indent = text[2:], "•", 34
            elif number := re.match(r"(\d{1,4}\.) ", text):
                marker = number[1]
                text = text[number.end():]
                indent = max(34, QFontMetricsF(font, self.writer).horizontalAdvance(marker) + 12)

        layout = QTextLayout(text, font, self.writer)
        layout.setTextOption(self.wrap)
        layout.beginLayout()
        while (line := layout.createLine()).isValid():
            line.setLineWidth(self.width - left - indent)
        layout.endLayout()
        for index in range(layout.lineCount()):
            line = layout.lineAt(index)
            if self.y + line.height() > self.bottom:
                self._start_page()
                if stamp is not None:
                    self._stamp(stamp, continued=True)
            if index == 0 and checked is not None:
                self._box(checked, left, self.y + line.ascent() - 17)
            elif index == 0 and marker:
                self.painter.setFont(font)
                self.painter.setPen(_TEAL)
                self.painter.drawText(QPointF(left, self.y + line.ascent()), marker)
            self.painter.setPen(_INK)
            line.draw(self.painter, QPointF(left + indent, self.y))
            self.y += line.height() + 4
        self.y += 4

    def _box(self, checked, x, y):
        """! Draw checklist states as vectors even with fonts lacking checkbox glyphs."""
        p = self.painter
        p.save()
        p.translate(x, 0)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(_TEAL if checked else _MUTED, 2))
        p.setBrush(_TEAL if checked else QColor("white"))
        p.drawRoundedRect(QRectF(1, y, 17, 17), 3, 3)
        if checked:
            p.setPen(QPen(QColor("white"), 2))
            p.drawLine(QPointF(4, y + 8), QPointF(8, y + 12))
            p.drawLine(QPointF(8, y + 12), QPointF(15, y + 5))
        p.restore()
