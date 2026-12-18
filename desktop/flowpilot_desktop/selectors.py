"""Read-only workspace queries shared by desktop controls."""

from collections import defaultdict
from datetime import date, timedelta


def descendants(items, parent_id, *, stop_at_projects=False):
    """! Return descendant IDs, optionally excluding nested projects and their work.

    @param stop_at_projects Treat each nested project as the root of a separate scope.
    """
    children = defaultdict(list)
    for item in items:
        children[item["parentId"]].append(item)
    found = set()
    pending = list(children[parent_id])
    while pending:
        item = pending.pop()
        item_id = item["id"]
        if item_id in found or (stop_at_projects and item["kind"] == "project"):
            continue
        found.add(item_id)
        pending.extend(children[item_id])
    return found


def scoped_records(snapshot, project_id):
    """! Return the selected project's own work and its recorded activity.

    @details New activity keeps its recorded scope after an item moves or is deleted.
    """
    if project_id is None:
        return snapshot["items"], snapshot["activity"]
    scope = descendants(snapshot["items"], project_id, stop_at_projects=True)
    event_scope = descendants(snapshot["items"], project_id) | {project_id}
    return (
        [item for item in snapshot["items"] if item["id"] in scope],
        [event for event in snapshot["activity"]
         if (project_id in event["projectIds"] if "projectIds" in event else event["itemId"] in event_scope)],
    )


def due_soon(item, today=None):
    """Check whether an open item is due in the next seven calendar days."""
    start = today or date.today()
    end = start + timedelta(days=6)
    deadline = item.get("dueDate")
    return bool(deadline and item["statusId"] != "done" and start.isoformat() <= deadline <= end.isoformat())


def filter_items(items, status_id, assignee, priority, upcoming):
    """Return items matching each active desktop filter."""
    today = date.today()
    return [
        item for item in items
        if (status_id is None or item["statusId"] == status_id)
        and (assignee == "any" or item["assigneeId"] == assignee)
        and (priority is None or item["priority"] == priority)
        and (not upcoming or due_soon(item, today))
    ]


def search_items(items, query):
    """Return items whose names, keys, types, or descriptions contain every search term."""
    terms = query.casefold().split()
    if not terms:
        return []
    results = []
    for item in items:
        text = " ".join(item[key] for key in ("key", "title", "kind", "description")).casefold()
        if all(term in text for term in terms):
            results.append(item)
    return results


def parent_path(item, by_id):
    """Describe the item's ancestors from the workspace root down."""
    names = []
    parent = by_id.get(item["parentId"])
    while parent is not None:
        names.append(parent["title"])
        parent = by_id.get(parent["parentId"])
    return " / ".join(reversed(names))
