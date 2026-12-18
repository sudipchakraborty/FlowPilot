"""Native Gantt chart with a shared date axis and scrollable calendar window."""

from datetime import date

from PySide6.QtCore import QSignalBlocker, QRectF, Qt, Signal
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox, QHeaderView, QHBoxLayout, QScrollBar, QStyledItemDelegate,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..controls import button, text_label
from .gantt_model import CalendarWindow
from .shared import ITEM_ID, configure_tree, decorate_row, item_identity, ui_color
from .view_model import day_label, scheduled_rows

_SPAN = ITEM_ID + 1
_DATE_COLUMN = 3


def _track(rect):
    return QRectF(rect).adjusted(7, 0, -7, 0)


def _tick_positions(window, track):
    labels = max(1, int(track.width()) // 82)
    return tuple((track.left() + track.width() * window.offset(day), text) for day, text in window.ticks(labels))


def _date_range(first, last):
    start = date.fromordinal(first)
    end = date.fromordinal(last)
    return f"{start:%d %b %Y} – {end:%d %b %Y}" if first != last else f"{start:%d %b %Y}"


class _CalendarHeader(QHeaderView):
    """Render the same calendar landmarks as the date bars below the header."""

    def __init__(self, parent):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.calendar = None

    def paintSection(self, painter, rect, logical_index):  # noqa: N802 -- Qt override.
        super().paintSection(painter, rect, logical_index)
        if logical_index != _DATE_COLUMN or self.calendar is None:
            return
        track = _track(rect)
        if track.width() <= 0:
            return
        painter.save()
        painter.setClipRect(rect)
        ticks = _tick_positions(self.calendar, track)
        palette = self.palette()
        for position, (x, label) in enumerate(ticks):
            painter.setPen(palette.mid().color())
            painter.drawLine(round(x), rect.bottom() - 6, round(x), rect.bottom())
            end = ticks[position + 1][0] if position + 1 < len(ticks) else track.right()
            label_bounds = QRectF(x + 3, rect.top(), end - x - 6, rect.height() - 2)
            if painter.fontMetrics().horizontalAdvance(label) <= label_bounds.width():
                painter.setPen(palette.windowText().color())
                painter.drawText(label_bounds, Qt.AlignmentFlag.AlignVCenter, label)
        painter.restore()


class _ScheduleDelegate(QStyledItemDelegate):
    """Paint a calendar span over regular ticks while preserving native row selection."""

    def __init__(self, parent):
        super().__init__(parent)
        self.calendar = None
        self.today = None

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        span = index.data(_SPAN)
        if not span or self.calendar is None:
            return
        track = _track(option.rect)
        if track.width() <= 0:
            return
        start, due, color = span
        painter.save()
        painter.setClipRect(option.rect)
        painter.setPen(QPen(option.palette.mid(), 1))
        for x, _ in _tick_positions(self.calendar, track):
            painter.drawLine(round(x), round(track.top()), round(x), round(track.bottom()))
        if self.today is not None and self.calendar.first <= self.today <= self.calendar.last:
            x = round(track.left() + track.width() * self.calendar.offset(self.today))
            painter.setPen(QPen(option.palette.link(), 1, Qt.PenStyle.DashLine))
            painter.drawLine(x, round(track.top()), x, round(track.bottom()))

        visible = self.calendar.bar_span(start, due)
        if visible is not None:
            first, last = visible
            left = track.left() + track.width() * first
            right = track.left() + track.width() * last
            minimum_width = min(4, track.width())
            box = QRectF(min(left, track.right() - minimum_width), track.center().y() - 7,
                         max(right - left, minimum_width), 14)
            shade = ui_color(color)
            shade.setAlpha(200)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setBrush(shade)
            painter.setPen(QPen(option.palette.placeholderText().color(), 1))
            painter.drawRoundedRect(box, 4, 4)
        painter.restore()


class TimelineView(QWidget):
    """! Show dated work on a zoomable calendar and group items without dates."""

    item_open_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tree = QTreeWidget()
        self.tree.setAccessibleName("Work item Gantt timeline")
        self._header = _CalendarHeader(self.tree)
        self.tree.setHeader(self._header)
        configure_tree(self.tree)
        self.tree.setHeaderLabels(["Work item", "Start", "Due date", "Schedule"])
        self.tree.setColumnWidth(0, 214)
        self.tree.setColumnWidth(1, 104)
        self.tree.setColumnWidth(2, 104)
        self._header.setSectionResizeMode(_DATE_COLUMN, QHeaderView.ResizeMode.Stretch)
        self._bars = _ScheduleDelegate(self.tree)
        self.tree.setItemDelegateForColumn(_DATE_COLUMN, self._bars)
        self.tree.itemActivated.connect(self._open)

        self._bounds = None
        self.scale = QComboBox()
        self.scale.setAccessibleName("Gantt timeline scale")
        for title, days in (("Fit all dates", None), ("2 weeks", 14), ("12 weeks", 84), ("1 year", 365)):
            self.scale.addItem(title, days)
        self.scale.currentIndexChanged.connect(self._configure_window)
        self.date_range = text_label("No scheduled dates", "muted")
        self.today = button("Today")
        self.today.setToolTip("Center the visible date range on today")
        self.today.clicked.connect(self._go_to_today)
        toolbar = QHBoxLayout()
        toolbar.addWidget(self.scale)
        toolbar.addWidget(self.today)
        toolbar.addWidget(self.date_range, 1)
        self.date_scroll = QScrollBar(Qt.Orientation.Horizontal)
        self.date_scroll.setAccessibleName("Scroll Gantt calendar dates")
        self.date_scroll.valueChanged.connect(self._show_date_window)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.addLayout(toolbar)
        layout.addWidget(self.tree, 1)
        layout.addWidget(self.date_scroll)
        self._configure_window()

    def refresh(self, items, by_id, status_by_id):
        """! Update bars from work items in the current project or workspace scope.

        @param items The work items the caller wants the schedule to display.
        @param by_id Complete work item lookup used to label row paths.
        @param status_by_id Workflow states used to color scheduled bars.
        """
        scheduled, unscheduled = scheduled_rows(items)
        self._bounds = (
            min(start.toordinal() for _, start, _ in scheduled),
            max(due.toordinal() for _, _, due in scheduled),
        ) if scheduled else None
        current = item_identity(self.tree.currentItem())
        scrollbar = self.tree.verticalScrollBar()
        scroll_position = scrollbar.value()
        self.tree.setUpdatesEnabled(False)
        try:
            self.tree.clear()
            for item, start, end in scheduled:
                row = self._row(item, by_id)
                color = status_by_id.get(item.get("statusId"), {}).get("color")
                row.setData(_DATE_COLUMN, _SPAN, (start.toordinal(), end.toordinal(), color))
                dates = _date_range(start.toordinal(), end.toordinal())
                row.setData(_DATE_COLUMN, Qt.ItemDataRole.AccessibleDescriptionRole, dates)
                row.setToolTip(_DATE_COLUMN, dates)
                self.tree.addTopLevelItem(row)
                if item["id"] == current:
                    self.tree.setCurrentItem(row)

            if unscheduled:
                group = QTreeWidgetItem([f"Unscheduled ({len(unscheduled)})"])
                font = group.font(0)
                font.setBold(True)
                group.setFont(0, font)
                self.tree.addTopLevelItem(group)
                group.setFirstColumnSpanned(True)
                for item in unscheduled:
                    row = self._row(item, by_id)
                    group.addChild(row)
                    if item["id"] == current:
                        self.tree.setCurrentItem(row)
                group.setExpanded(True)
            scrollbar.setValue(scroll_position)
        finally:
            self.tree.setUpdatesEnabled(True)
        self._configure_window()

    def _configure_window(self):
        if self._bounds is None:
            self.scale.setEnabled(False)
            self.today.setEnabled(False)
            self.date_scroll.hide()
        else:
            first, last = self._bounds
            extent = last - first + 1
            visible_days = min(self.scale.currentData() or extent, extent)
            self.scale.setEnabled(True)
            today = date.today().toordinal()
            self.today.setEnabled(visible_days < extent and first <= today <= last)
            with QSignalBlocker(self.date_scroll):
                self.date_scroll.setRange(first, last - visible_days + 1)
                self.date_scroll.setPageStep(visible_days)
                self.date_scroll.setSingleStep(max(1, visible_days // 14))
            self.date_scroll.setVisible(visible_days < extent)
        self._show_date_window()

    def _show_date_window(self):
        window, label = None, "No scheduled dates"
        if self._bounds is not None:
            window = CalendarWindow(self.date_scroll.value(), self.date_scroll.pageStep())
            label = _date_range(window.first, window.last)
        self.date_range.setText(label)
        self.tree.headerItem().setText(_DATE_COLUMN, "" if window is not None else "Schedule")
        self.tree.headerItem().setToolTip(_DATE_COLUMN, label)
        self._header.calendar = window
        self._bars.calendar = window
        self._bars.today = date.today().toordinal()
        self._header.viewport().update()
        self.tree.viewport().update()

    def _go_to_today(self):
        self.date_scroll.setValue(date.today().toordinal() - self.date_scroll.pageStep() // 2)

    @staticmethod
    def _row(item, by_id):
        row = QTreeWidgetItem([item["title"], day_label(item.get("startDate")), day_label(item.get("dueDate")), ""])
        decorate_row(row, item, by_id)
        return row

    def _open(self, row, column):
        if item_id := item_identity(row):
            self.item_open_requested.emit(item_id)
