"""! Render a project progress report directly to PDF without HTML or temporary files."""

from collections.abc import Iterable
from contextlib import ExitStack
from datetime import date

from PySide6.QtCore import QBuffer, QIODevice, QMarginsF, QPointF, QRectF, QStandardPaths, Qt
from PySide6.QtGui import (
    QColor, QFont, QFontDatabase, QFontMetricsF, QGuiApplication, QPageLayout, QPageSize, QPainter,
    QPdfWriter, QPen, QTextLayout, QTextOption,
)

from .core.comment_text import CHECKED, checkbox_state, is_dated_stamp
from .core.list_outline import NUMBER_MARKER, split_indent
from .core.note_entries import note_title
from .note_formats import layout_formats


_INK = QColor("#182d3e")
_TEAL = QColor("#08746f")
_MUTED = QColor("#526779")
_RULE = QColor("#cedde0")
_LIST_STEP = 34  # One list level in the PDF writer's 144 dpi layout.


def render_progress_pdf(project_key: str, project_title: str,
                        entries: Iterable[tuple[str, str] | tuple[str, str, list[dict]]],
                        *, note_field="comments") -> bytes:
    """! Produce one A4 report suitable for saving or attaching to an email.

    @param project_key Project reference printed on every page.
    @param project_title Full project name for the first page and PDF title.
    @param entries Date or timestamp and plain body in display order, optionally followed by style ranges.
        A DD.MM.YYYY: label creates a date column beside the text.
    @param note_field Project history used for the report title and repeated page headings.
    @return PDF bytes including the supplied entries only. Requires a running Qt GUI application.
    """
    if not isinstance(QGuiApplication.instance(), QGuiApplication):
        raise RuntimeError("Start a Qt application before rendering a progress report.")
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    writer = QPdfWriter(buffer)
    writer.setCreator("FlowPilot")
    heading = note_title(note_field)
    writer.setTitle(f"{project_key} - {project_title} - {heading}")
    writer.setResolution(144)  # Two layout units per point, independent of display scaling.
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(42, 35, 42, 35), QPageLayout.Unit.Point)
    with ExitStack() as stack:
        # The Windows offscreen platform exposes no fonts. Register system fonts
        # only for this render so a headless export cannot become boxes of ink.
        if not QFontDatabase.families():
            for name in ("segoeui.ttf", "seguisb.ttf", "segoeuib.ttf", "segoeuii.ttf", "segoeuiz.ttf",
                         "Nirmala.ttc", "msyh.ttc"):
                path = QStandardPaths.locate(QStandardPaths.StandardLocation.FontsLocation, name)
                if path and (font_id := QFontDatabase.addApplicationFont(path)) >= 0:
                    stack.callback(QFontDatabase.removeApplicationFont, font_id)
            if not QFontDatabase.families():
                raise OSError("No system fonts are available for the progress report.")
        painter = stack.enter_context(QPainter(writer))
        if not painter.isActive():
            raise OSError("Cannot start the PDF writer.")
        _Report(writer, painter, project_key, heading).draw(project_title, entries)
    return bytes(buffer.data())


class _Report:
    """! Lay out dated notes with hanging list indents and repeated page headers."""

    def __init__(self, writer, painter, key, heading):
        self.writer = writer
        self.painter = painter
        self.width = writer.width()
        self.bottom = writer.height() - 84
        self.key = key
        self.heading = heading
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
        p.drawText(0, 25, self.heading)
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
        for entry in entries:
            stamp, body = entry[:2]
            # Match the LF-based line addresses used by the saved editor.
            rows = body.split("\n")
            by_line = {}
            if len(entry) == 3:
                for span in entry[2]:
                    by_line.setdefault(span["line"], []).append(span)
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
            for index, row in enumerate(rows):
                if not row.strip():
                    self.y += 18
                else:
                    self._paragraph(row.removesuffix("\r"), self.body, stamp, left=self.date_width if dated else 0,
                                    styles=by_line.get(index))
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

    def _paragraph(self, text, font, stamp=None, *, left=0, styles=None):
        """! Keep wrapped text aligned under its first word, including on continuation pages."""
        # Layout literal text so pasted markup cannot introduce remote or local resources.
        checked, marker, indent, prefix = None, "", 0, 0
        if stamp is not None:
            depth, text = split_indent(text)
            # Reserve room for wrapping even when imported text has many leading tabs.
            left += min(depth * _LIST_STEP, (self.width - left) / 2)
            checked = checkbox_state(text)
            if checked is not None:
                text, indent = text[len(CHECKED):], _LIST_STEP
            elif text.startswith("- "):
                text, marker, indent = text[2:], "•", _LIST_STEP
            elif number := NUMBER_MARKER.match(text):
                width = QFontMetricsF(font, self.writer).horizontalAdvance(number[1]) + 12
                # Extremely long markers wrap as part of the text instead of clipping it.
                if width <= (self.width - left) / 2:
                    marker, text = number[1], text[number.end():]
                    indent = max(_LIST_STEP, width)
                else:
                    prefix = number.end()

        layout = QTextLayout(text, font, self.writer)
        layout.setTextOption(self.wrap)
        if styles:
            layout.setFormats(layout_formats(text, styles, prefix=prefix))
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
