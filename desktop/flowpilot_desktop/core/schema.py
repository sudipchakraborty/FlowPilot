"""Validation for FlowPilot's version-one JSON document."""

import re
from collections import defaultdict, deque
from datetime import date, datetime
from typing import Any

from .document_links import validate_document_links
from .errors import WorkspaceError


Snapshot = dict[str, Any]
KINDS = ("project", "epic", "task", "subtask")
PRIORITIES = ("low", "medium", "high", "urgent")
MAX_SAFE_INTEGER = (1 << 53) - 1
PERT_ESTIMATE_FIELDS = ("optimistic", "mostLikely", "pessimistic")
MEMBER_DETAIL_FIELDS = (
    ("employeeCode", "EMP Code", 80),
    ("mobile", "Mobile No.", 80),
    ("email", "Email ID", 320),
)

_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_TIME = re.compile(r"T([0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.([0-9]{1,3}))?(?:Z|[+-][0-9]{2}:[0-9]{2})")
_COLOR = re.compile(r"#[0-9a-fA-F]{6}")


def is_safe_integer(value: object, minimum: int = 0) -> bool:
    return type(value) is int and minimum <= value <= MAX_SAFE_INTEGER


def is_nonempty_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def is_bounded_text(value: object, max_length: int) -> bool:
    """! Check a text limit in UTF-16 units, matching desktop input controls."""
    return isinstance(value, str) and len(value.encode("utf-16-le", errors="surrogatepass")) // 2 <= max_length


def is_color(value: object) -> bool:
    return isinstance(value, str) and _COLOR.fullmatch(value) is not None


def is_date(value: object) -> bool:
    if not isinstance(value, str) or not _DATE.fullmatch(value):
        return False
    try:
        # JSON's ISO 8601 year 0000 has the same leap-day rules as 2000.
        date.fromisoformat("2000" + value[4:] if value.startswith("0000-") else value)
    except ValueError:
        return False
    return True


def is_note_date(value: object) -> bool:
    """! Accept YYYY-MM-DD dates representable by the calendar picker and Python date."""
    return is_date(value) and not value.startswith("0000-")


def _is_timestamp(value: object) -> bool:
    if not isinstance(value, str) or not is_date(value[:10]):
        return False
    time = _TIME.fullmatch(value[10:])
    if not time:
        return False
    canonical = "2000" + value[4:] if value.startswith("0000-") else value
    if time[1] == "24:00:00" and not (time[2] or "").strip("0"):
        # ISO timestamps may refer to midnight at the end of the given date.
        canonical = canonical[:11] + "00" + canonical[13:]
    try:
        datetime.fromisoformat(canonical)
    except ValueError:
        return False
    return True


def _invalid_snapshot(message: str) -> WorkspaceError:
    return WorkspaceError(message, code="invalid_snapshot", status=500)


def _require_unique_record_ids(records: list) -> None:
    seen = set()
    for record in records:
        if not isinstance(record, dict) or not is_nonempty_text(record.get("id")) or record["id"] in seen:
            raise _invalid_snapshot("The workspace file contains a missing or duplicate record ID.")
        seen.add(record["id"])


def _validate_activity(records: list) -> None:
    for entry in records:
        item_id = entry.get("itemId", False)
        if ((item_id is not None and not is_nonempty_text(item_id))
                or not is_nonempty_text(entry.get("itemTitle"))
                or not is_nonempty_text(entry.get("action"))
                or not isinstance(entry.get("detail"), str)
                or not _is_timestamp(entry.get("createdAt"))):
            raise _invalid_snapshot("The workspace file contains an invalid activity entry.")
        if "projectIds" in entry:
            ids = entry["projectIds"]
            if not isinstance(ids, list) or not all(map(is_nonempty_text, ids)) or len(set(ids)) != len(ids):
                raise _invalid_snapshot("The workspace file contains invalid project IDs in its activity history.")
        if "actor" in entry and not (is_nonempty_text(entry["actor"]) and is_bounded_text(entry["actor"], 80)):
            raise _invalid_snapshot("The workspace file contains an invalid activity author.")


def _validate_notes(notes: object, key: str) -> None:
    """! Validate old plain comments and both independently addressed project lists."""
    # The marker parser used to count editable characters relies on the schema's text checks.
    from .note_styles import validate_styles

    if not isinstance(notes, list):
        raise _invalid_snapshot(f"The workspace file contains invalid comments for {key}.")
    _require_unique_record_ids(notes)
    for note in notes:
        if (not is_nonempty_text(note.get("body")) or not _is_timestamp(note.get("createdAt"))
                or ("noteDate" in note and not is_note_date(note["noteDate"]))
                or ("sourceId" in note and not (is_nonempty_text(note["sourceId"])
                                                and is_bounded_text(note["sourceId"], 300)))):
            raise _invalid_snapshot(f"The workspace file contains an invalid comment for {key}.")
        if "styles" in note:
            try:
                validate_styles(note["body"], note["styles"])
            except WorkspaceError as error:
                raise _invalid_snapshot(f"Invalid note formatting for {key}. {error}") from error


def _validate_items(items: list, status_ids: set, member_ids: set) -> None:
    item_ids = {item["id"] for item in items}
    keys = set()
    parents = {}
    for item in items:
        key = item.get("key")
        parent_id = item.get("parentId", False)
        assignee_id = item.get("assigneeId", False)
        status_id = item.get("statusId")
        start = item.get("startDate", False)
        due = item.get("dueDate", False)
        if (not is_nonempty_text(key) or key in keys
                or not is_nonempty_text(item.get("title")) or not isinstance(item.get("description"), str)
                or item.get("kind") not in KINDS or item.get("priority") not in PRIORITIES
                or not isinstance(item.get("isIssue", False), bool)
                or not _is_timestamp(item.get("createdAt")) or not _is_timestamp(item.get("updatedAt"))
                or (start is not None and not is_date(start)) or (due is not None and not is_date(due))
                or (start is not None and due is not None and start > due)
                or (parent_id is not None and (not isinstance(parent_id, str) or parent_id not in item_ids))
                or (assignee_id is not None and (not isinstance(assignee_id, str) or assignee_id not in member_ids))
                or not isinstance(status_id, str) or status_id not in status_ids):
            raise _invalid_snapshot("The workspace file contains an invalid work item or item reference.")
        if "documentLinks" in item:
            try:
                validate_document_links(item["documentLinks"])
            except WorkspaceError as error:
                raise _invalid_snapshot(f"Invalid document shortcuts for {key}. {error}") from error
        _validate_notes(item.get("comments"), key)
        if "pendingTasks" in item:
            _validate_notes(item["pendingTasks"], key)
        keys.add(key)
        parents[item["id"]] = parent_id

    checked = set()
    for item_id in parents:
        path = set()
        while item_id is not None and item_id not in checked:
            if item_id in path:
                raise _invalid_snapshot("The workspace file contains an item hierarchy cycle.")
            path.add(item_id)
            item_id = parents[item_id]
        checked.update(path)


def validate_scheduling(items: list) -> None:
    """! Validate optional estimates and the workspace's predecessor graph.

    @param items Work items with valid, unique identifiers.
    @throws WorkspaceError An estimate, dependency reference, or dependency cycle is invalid.
    """
    item_ids = {item["id"] for item in items}
    incoming = {}
    successors = defaultdict(list)
    for item in items:
        item_id = item["id"]
        predecessors = item.get("predecessorIds", [])
        if not isinstance(predecessors, list) or any(
            not is_nonempty_text(parent) or parent not in item_ids for parent in predecessors
        ):
            raise WorkspaceError(f"Predecessors for {item['key']} must be existing work items.")
        if item_id in predecessors or len(set(predecessors)) != len(predecessors):
            raise WorkspaceError(f"Choose distinct predecessors other than {item['key']} itself.")
        incoming[item_id] = len(predecessors)
        for predecessor in predecessors:
            successors[predecessor].append(item_id)

        estimate = item.get("pertEstimate")
        if estimate is not None:
            if not isinstance(estimate, dict) or not all(
                is_safe_integer(estimate.get(field)) for field in PERT_ESTIMATE_FIELDS
            ):
                raise WorkspaceError(f"Enter all three PERT estimates for {item['key']} as whole days of zero or more.")
            optimistic, most_likely, pessimistic = (estimate[field] for field in PERT_ESTIMATE_FIELDS)
            if not optimistic <= most_likely <= pessimistic:
                raise WorkspaceError(f"PERT estimates for {item['key']} must follow optimistic ≤ most likely ≤ pessimistic.")

    ready = deque(item_id for item_id, count in incoming.items() if count == 0)
    visited = 0
    while ready:
        item_id = ready.popleft()
        visited += 1
        for successor in successors.get(item_id, ()):
            incoming[successor] -= 1
            if incoming[successor] == 0:
                ready.append(successor)
    if visited != len(items):
        raise WorkspaceError("Predecessors would create a dependency cycle.")


def validate_snapshot(snapshot: object) -> None:
    """! Validate a version-one snapshot, including hierarchy and record references.

    @param snapshot Decoded JSON document to validate without modification.
    @throws WorkspaceError The document cannot be used as a workspace snapshot.
    """
    if not isinstance(snapshot, dict) or type(snapshot.get("version")) is not int or snapshot["version"] != 1:
        raise _invalid_snapshot("The workspace file does not match schema version 1.")
    settings = snapshot.get("workspace")
    if (not is_safe_integer(snapshot.get("revision")) or not isinstance(settings, dict)
            or not is_nonempty_text(settings.get("name"))
            or ("nextItemNumber" in snapshot and not is_safe_integer(snapshot["nextItemNumber"], 1))):
        raise _invalid_snapshot("The workspace file does not match schema version 1.")

    for key in ("statuses", "members", "items", "activity"):
        records = snapshot.get(key)
        if not isinstance(records, list):
            raise _invalid_snapshot(f"The workspace file must contain a {key} list.")
        _require_unique_record_ids(records)
    statuses = snapshot["statuses"]
    members = snapshot["members"]
    if not statuses or any(not is_nonempty_text(entry.get("name")) or not is_color(entry.get("color")) for entry in statuses):
        raise _invalid_snapshot("The workspace file contains invalid status settings.")
    if any(not is_nonempty_text(entry.get("name")) or not is_color(entry.get("color"))
           or not isinstance(entry.get("initials"), str) for entry in members):
        raise _invalid_snapshot("The workspace file contains invalid member settings.")
    for member in members:
        for key, label, maximum in MEMBER_DETAIL_FIELDS:
            if key in member and not is_bounded_text(member[key], maximum):
                raise _invalid_snapshot(f"The workspace file contains an invalid {label} for an assignee.")
    _validate_items(snapshot["items"], {entry["id"] for entry in statuses}, {entry["id"] for entry in members})
    try:
        validate_scheduling(snapshot["items"])
    except WorkspaceError as error:
        raise _invalid_snapshot(str(error)) from error
    _validate_activity(snapshot["activity"])
