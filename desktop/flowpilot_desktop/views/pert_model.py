"""Dependency graph and exact PERT timing for a workspace item selection."""

from collections import deque
from dataclasses import dataclass

from .view_model import parse_day


UNITS_PER_DAY = 6


@dataclass(frozen=True)
class PertNode:
    """! Represent one task or a prerequisite beyond the chart scope."""

    item_id: str
    title: str
    key: str
    level: int = 0
    duration_units: int | None = None
    duration_source: str | None = None
    start_units: int | None = None
    slack_units: int | None = None
    external: bool = False
    available: bool = True


@dataclass(frozen=True)
class PertLink:
    """! A saved dependency directed from prerequisite to dependent."""

    source_id: str
    target_id: str
    critical: bool = False


@dataclass(frozen=True)
class PertPlan:
    """! Dependency network with timing when all prerequisites are known."""

    nodes: tuple[PertNode, ...]
    links: tuple[PertLink, ...]
    duration_units: int | None
    cyclic: bool


def _duration(item):
    estimates = item.get("pertEstimate")
    if isinstance(estimates, dict):
        optimistic, likely, pessimistic = (
            estimates.get(name) for name in ("optimistic", "mostLikely", "pessimistic")
        )
        if all(type(value) is int for value in (optimistic, likely, pessimistic)):
            if 0 <= optimistic <= likely <= pessimistic:
                # Use sixths of a day to preserve exact comparisons on tied paths.
                return optimistic + 4 * likely + pessimistic, "estimate"

    start = parse_day(item.get("startDate"))
    due = parse_day(item.get("dueDate"))
    if start is not None and due is not None and start <= due:
        return ((due - start).days + 1) * UNITS_PER_DAY, "dates"
    return None, None


def _timing(order, predecessors, successors, durations):
    starts = {}
    finishes = {}
    for item_id in order:
        starts[item_id] = max((finishes[source] for source in predecessors[item_id]), default=0)
        finishes[item_id] = starts[item_id] + durations[item_id][0]
    duration = max(finishes.values())
    latest_starts = {}
    for item_id in reversed(order):
        latest_finish = min((latest_starts[target] for target in successors[item_id]), default=duration)
        latest_starts[item_id] = latest_finish - durations[item_id][0]
    slack = {item_id: latest_starts[item_id] - starts[item_id] for item_id in order}
    return duration, starts, finishes, slack


def build_pert_plan(items, by_id):
    """! Build a network with critical links and slack for a complete schedule.

    @param items Work records in this chart's scope, in display order.
    @param by_id Complete workspace records for resolving external prerequisites.
    @return An immutable plan whose times are measured in sixths of a calendar day.
    """
    records = {item["id"]: item for item in items}
    predecessors = {}
    successors = {item_id: [] for item_id in records}
    remaining = {}
    levels = dict.fromkeys(records, 0)
    external = {}
    for item_id, item in records.items():
        sources = item.get("predecessorIds")
        sources = sources if isinstance(sources, list) else []
        predecessors[item_id] = tuple(dict.fromkeys(source for source in sources if isinstance(source, str)))
        remaining[item_id] = 0
        for source in predecessors[item_id]:
            if source in records:
                successors[source].append(item_id)
                remaining[item_id] += 1
            else:
                external[source] = by_id.get(source)
                levels[item_id] = 1

    order = []
    pending = deque(item_id for item_id, count in remaining.items() if count == 0)
    while pending:
        source = pending.popleft()
        order.append(source)
        for target in successors[source]:
            levels[target] = max(levels[target], levels[source] + 1)
            remaining[target] -= 1
            if remaining[target] == 0:
                pending.append(target)

    cyclic = len(order) != len(records)
    durations = {item_id: _duration(item) for item_id, item in records.items()}
    duration, starts, finishes, slack = None, {}, {}, {}
    if records and not cyclic and not external and all(units is not None for units, _ in durations.values()):
        duration, starts, finishes, slack = _timing(order, predecessors, successors, durations)

    nodes = [
        PertNode(
            item_id, item["title"] if item else "Unavailable prerequisite", item.get("key", "") if item else "",
            external=True, available=item is not None,
        )
        for item_id, item in external.items()
    ]
    for item_id, item in records.items():
        units, source = durations[item_id]
        nodes.append(PertNode(
            item_id, item["title"], item.get("key", ""), levels[item_id], units, source,
            starts.get(item_id), slack.get(item_id),
        ))
    links = tuple(
        PertLink(source, target, slack.get(source) == slack.get(target) == 0 and finishes[source] == starts[target])
        for target, sources in predecessors.items()
        for source in sources
    )
    return PertPlan(tuple(nodes), links, duration, cyclic)
