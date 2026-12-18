"""Date-window calculations shared by the native Gantt header and rows."""

from dataclasses import dataclass
from datetime import date
from functools import lru_cache


@dataclass(frozen=True)
class CalendarWindow:
    """! A chronological viewport using inclusive calendar-day bounds.

    @param first Start date as a Python calendar ordinal.
    @param days Number of visible calendar days.
    """

    first: int
    days: int

    @property
    def last(self):
        return self.first + self.days - 1

    def offset(self, day):
        """! Return a day's leading boundary on the zero-to-one axis."""
        return (day - self.first) / self.days

    def bar_span(self, start, end):
        """! Return the visible part of an inclusive item span, or None."""
        start, end = max(start, self.first), min(end, self.last)
        if start <= end:
            return self.offset(start), self.offset(end + 1)
        return None

    @lru_cache(maxsize=64)
    def ticks(self, label_count):
        """! Return calendar-aligned landmarks at a density suitable for the chart."""
        step = (self.days + max(1, label_count) - 1) // max(1, label_count)
        if step <= 14:
            spacing = next(candidate for candidate in (1, 2, 3, 7, 14) if candidate >= step)
            first_tick = self.first + (1 - self.first) % spacing
            days = range(first_tick, self.last + 1, spacing)
            label_format = "%d %b"
        else:
            months = (step + 29) // 30
            spacing = next((candidate for candidate in (1, 2, 3, 6, 12) if candidate >= months), None)
            if spacing is None:
                spacing = 12 * ((months + 11) // 12)
            first = _month_index(date.fromordinal(self.first))
            last = _month_index(date.fromordinal(self.last))
            first_tick = first + (-first % spacing)
            days = (_month_start(month) for month in range(first_tick, last + 1, spacing))
            label_format = "%Y" if spacing >= 12 else "%b %Y"
        landmarks = (self.first, *(day for day in days if day > self.first))
        return tuple((day, date.fromordinal(day).strftime(label_format)) for day in landmarks)


def _month_index(day):
    return (day.year - 1) * 12 + day.month - 1


def _month_start(index):
    years, month = divmod(index, 12)
    return date(years + 1, month + 1, 1).toordinal()
