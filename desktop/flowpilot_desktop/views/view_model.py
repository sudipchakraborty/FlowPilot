"""Qt-free presentation logic for FlowPilot desktop work views."""

from datetime import date

KIND_LABELS = {"project": "Project", "epic": "Epic", "task": "Task", "subtask": "Subtask"}
PRIORITY_LABELS = {"low": "Low", "medium": "Medium", "high": "High", "urgent": "Urgent"}


def ancestors(parent_id, by_id):
    """Walk from a parent to the root, with cycle protection for external data."""
    seen = set()
    while parent_id in by_id and parent_id not in seen:
        seen.add(parent_id)
        parent = by_id[parent_id]
        yield parent
        parent_id = parent.get("parentId")


def arranged_rows(items, by_id):
    """Return each item after its closest displayed ancestor.

    @param items The displayed items in their workspace order.
    @param by_id The complete workspace used to look through hidden ancestors.
    @return Pairs of an item and its displayed parent identifier, or None for a root.
    """
    visible_ids = {item["id"] for item in items}
    children = {}
    for item in items:
        lineage = ancestors(item.get("parentId"), by_id)
        visible_parent = next((parent["id"] for parent in lineage if parent["id"] in visible_ids), None)
        children.setdefault(visible_parent, []).append((item, visible_parent))

    rows = []
    pending = list(reversed(children.get(None, ())))
    while pending:
        pair = pending.pop()
        rows.append(pair)
        pending.extend(reversed(children.get(pair[0]["id"], ())))
    return rows


def project_rows(projects, by_id):
    """! Return project folders and descendant work in hierarchy order.

    @param projects Project records used as starting points, including nested projects.
    @param by_id Complete workspace records in saved order.
    """
    children = {}
    for item in by_id.values():
        children.setdefault(item["parentId"], []).append(item["id"])
    included = set()
    pending = [project["id"] for project in projects]
    while pending:
        item_id = pending.pop()
        if item_id not in included:
            included.add(item_id)
            pending.extend(children.get(item_id, ()))
    return arranged_rows([item for item in by_id.values() if item["id"] in included], by_id)


def drop_destination(source_id, target_id, mode, by_id):
    """Resolve a drop against the full hierarchy and reject self or descendant destinations.

    @return The destination parent and optional sibling reference, or None for an invalid drop.
    """
    if source_id not in by_id:
        return None
    if mode == "root":
        return (None, None)
    if target_id not in by_id or target_id == source_id:
        return None

    parent_id = by_id[target_id].get("parentId") if mode in ("before", "after") else target_id
    if any(parent["id"] == source_id for parent in ancestors(parent_id, by_id)):
        return None
    before_id = target_id if mode == "before" else None
    if mode == "after":
        siblings = [item_id for item_id in _sibling_ids(parent_id, by_id) if item_id != source_id]
        after_index = siblings.index(target_id) + 1
        if after_index < len(siblings):
            before_id = siblings[after_index]
    return parent_id, before_id


def tree_drop(source_id, target_id, by_id, *, force_nest=False, insert_before=False):
    """! Resolve a tree row drop to a move destination and matching preview mode.

    @param by_id Complete workspace records in saved order.
    @param force_nest Nest directly under the target.
    @param insert_before Use an explicit top-edge insertion unless nesting was requested.
    @return ((parent ID, before ID), mode) or (None, None) for an invalid drop.
    """
    if source_id not in by_id or target_id not in by_id or source_id == target_id:
        return None, None

    if force_nest:
        mode = "inside"
    elif insert_before:
        mode = "before"
    elif by_id[source_id].get("parentId") == by_id[target_id].get("parentId"):
        first_id = next(item_id for item_id in by_id if item_id in (source_id, target_id))
        mode = "after" if first_id == source_id else "before"
    else:
        mode = "inside"

    destination = drop_destination(source_id, target_id, mode, by_id)
    return (destination, mode) if destination is not None else (None, None)


def _sibling_ids(parent_id, by_id):
    return [item_id for item_id, item in by_id.items() if item.get("parentId") == parent_id]


def sibling_moves(item_id, by_id, *, visible_ids=None):
    """! Resolve the one-position up and down moves within an item's parent.

    @param item_id Work item whose position may change.
    @param by_id Complete workspace records in saved order.
    @param visible_ids Optional IDs of displayed items to use as neighboring rows.
    @return Up and down destinations as (parent_id, before_id) pairs, or None
            for an unavailable move. A None before_id means append.
    """
    if item_id not in by_id:
        return None, None

    parent_id = by_id[item_id].get("parentId")
    siblings = _sibling_ids(parent_id, by_id)
    position = siblings.index(item_id)
    visible = by_id if visible_ids is None else visible_ids
    previous_id = next((sibling_id for sibling_id in reversed(siblings[:position]) if sibling_id in visible), None)
    next_position = next((index for index in range(position + 1, len(siblings)) if siblings[index] in visible), None)
    up = (parent_id, previous_id) if previous_id is not None else None
    down = None
    if next_position is not None:
        after_position = next_position + 1
        before_id = siblings[after_position] if after_position < len(siblings) else None
        down = (parent_id, before_id)
    return up, down


def parse_day(value):
    """Interpret a stored ISO date as a calendar day without timezone conversion."""
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def day_label(value):
    """Show a short and unambiguous calendar label for a saved date."""
    day = parse_day(value)
    return day.strftime("%d %b %Y") if day else ""


def scheduled_rows(items):
    """Compute inclusive schedule spans, accepting items with either date endpoint.

    @return Scheduled rows in start-date order and undated items in workspace order.
    """
    scheduled, unscheduled = [], []
    for item in items:
        start = parse_day(item.get("startDate"))
        end = parse_day(item.get("dueDate"))
        if not (start or end):
            unscheduled.append(item)
            continue
        first = start or end
        last = max(first, end) if end else first
        scheduled.append((item, first, last))
    scheduled.sort(key=lambda row: row[1])
    return scheduled, unscheduled
