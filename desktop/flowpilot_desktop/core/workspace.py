"""Storage-independent commands for work items and workspace settings."""

import re
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, timezone
from uuid import uuid4

from .comment_changes import change_comments
from .comment_text import MAX_COMMENT_UNITS, edit_line, reorder_line, set_checkbox, take_line
from .document_links import DOCUMENT_LINK_ACTIONS, change_document_links
from .errors import WorkspaceError
from .list_outline import _branch_end, branch_destination
from .note_styles import validate_styles, with_body, with_line_styles
from .schema import (
    KINDS, MAX_SAFE_INTEGER, MEMBER_DETAIL_FIELDS, PRIORITIES, Snapshot,
    is_bounded_text, is_color, is_date, is_note_date, validate_scheduling,
)


_SCHEDULE_FIELDS = ("predecessorIds", "pertEstimate")
_EDITABLE = ("title", "kind", "description", "statusId", "priority", "assigneeId", "startDate", "dueDate", "isIssue", *_SCHEDULE_FIELDS)
_ITEM_KEY = re.compile(r"FP-([0-9]+)")


def _require_record(value: object, label: str) -> dict:
    if not isinstance(value, dict):
        raise WorkspaceError(f"{label} must be an object.")
    return value


def _read_text(value: object, label: str, max_length: int, *, allow_blank: bool = False) -> str:
    if not is_bounded_text(value, max_length) or (not allow_blank and not value.strip()):
        required = "text" if allow_blank else "non-empty text"
        raise WorkspaceError(f"{label} must be {required} up to {max_length} characters.")
    return value.strip()


def _read_color(value: object) -> str:
    if not is_color(value):
        raise WorkspaceError("Color must be a hex value such as #6d55d1.")
    return value.lower()


def _find_record(records: list, record_id: str | None) -> dict | None:
    return next((record for record in records if record["id"] == record_id), None)


def _get_record(records: list, record_id: object, label: str) -> dict:
    if not isinstance(record_id, str) or not record_id:
        raise WorkspaceError(f"{label} ID is required.")
    record = _find_record(records, record_id)
    if record is None:
        raise WorkspaceError(f"{label} was not found.", code="not_found", status=404)
    return record


def _validate_item_fields(state: Snapshot, item: dict) -> None:
    item["title"] = _read_text(item.get("title"), "Title", 160)
    if item.get("kind") not in KINDS:
        raise WorkspaceError("Choose a valid work item type.")
    item["description"] = _read_text(item["description"], "Description", 12_000, allow_blank=True)
    if not _find_record(state["statuses"], item["statusId"]):
        raise WorkspaceError("Choose a workspace status.")
    if item["priority"] not in PRIORITIES:
        raise WorkspaceError("Choose a valid priority.")
    if not isinstance(item.get("isIssue", False), bool):
        raise WorkspaceError("The issue flag must be on or off.")
    assignee_id = item["assigneeId"]
    if assignee_id is not None and not _find_record(state["members"], assignee_id):
        raise WorkspaceError("Choose a workspace member or leave the item unassigned.")
    for field, label in (("startDate", "Start date"), ("dueDate", "Due date")):
        if item[field] is not None and not is_date(item[field]):
            raise WorkspaceError(f"{label} must be a valid date in YYYY-MM-DD format or null.")
    start, due = item["startDate"], item["dueDate"]
    if start and due and start > due:
        raise WorkspaceError("Due date must be on or after the start date.")


def _next_number(state: Snapshot) -> int:
    next_number = state.get("nextItemNumber", 1)
    for item in state["items"]:
        match = _ITEM_KEY.fullmatch(item["key"])
        if match:
            digits = match[1].lstrip("0") or "0"
            if len(digits) <= 16 and (number := int(digits)) <= MAX_SAFE_INTEGER:
                next_number = max(next_number, number + 1)
    return min(next_number, MAX_SAFE_INTEGER)


def _descendant_ids(items: list, item_id: str) -> set[str]:
    """! Collect a work item and all descendants without recursion."""
    children = defaultdict(list)
    for item in items:
        children[item["parentId"]].append(item["id"])
    found = {item_id}
    pending = [item_id]
    while pending:
        for child_id in children.get(pending.pop(), ()):
            if child_id not in found:
                found.add(child_id)
                pending.append(child_id)
    return found


def _project_ids(items: list, item_id: str) -> list[str]:
    by_id = {item["id"]: item for item in items}
    projects = []
    while item_id is not None:
        item = by_id[item_id]
        if item["kind"] == "project":
            projects.append(item_id)
        item_id = item["parentId"]
    return projects


def _add_activity(state: Snapshot, now: str, action: str, title: str, detail: str,
                  item_id: str | None = None, project_ids: list[str] | None = None) -> None:
    entry = {"id": str(uuid4()), "itemId": item_id, "itemTitle": title,
             "action": action, "detail": detail, "createdAt": now}
    if item_id is not None:
        entry["projectIds"] = _project_ids(state["items"], item_id) if project_ids is None else project_ids
    state["activity"].insert(0, entry)


def _create_item(state: Snapshot, action: dict, now: str) -> None:
    source = _require_record(action.get("item"), "Work item")
    parent_id = source.get("parentId")
    if parent_id is not None:
        _get_record(state["items"], parent_id, "Parent item")
    number = _next_number(state)
    if number >= MAX_SAFE_INTEGER:
        raise WorkspaceError("This workspace has reached its work item number limit.")
    item = {
        "id": str(uuid4()), "key": f"FP-{number}", "parentId": parent_id, "description": "",
        "statusId": state["statuses"][0]["id"], "priority": "medium", "assigneeId": None,
        "startDate": None, "dueDate": None, "createdAt": now, "updatedAt": now, "comments": [],
    }
    item.update({field: deepcopy(source[field]) for field in _EDITABLE if field in source})
    _validate_item_fields(state, item)
    state["nextItemNumber"] = number + 1
    state["items"].append(item)
    if any(field in source for field in _SCHEDULE_FIELDS):
        validate_scheduling(state["items"])
        if item.get("pertEstimate") is None:
            item.pop("pertEstimate", None)
    _add_activity(state, now, "created", item["title"], f"Created {item['key']}.", item["id"])


def _update_item(state: Snapshot, action: dict, now: str) -> None:
    item = _get_record(state["items"], action.get("id"), "Work item")
    patch = _require_record(action.get("patch"), "Changes")
    if "parentId" in patch:
        raise WorkspaceError("Use Move to change the parent of a work item.")
    changes = {field: patch[field] for field in _EDITABLE if field in patch}
    if not changes:
        raise WorkspaceError("Provide at least one editable field.")
    previous_status = _get_record(state["statuses"], item["statusId"], "Status")
    item.update(deepcopy(changes))
    _validate_item_fields(state, item)
    if any(field in changes for field in _SCHEDULE_FIELDS):
        validate_scheduling(state["items"])
        if item.get("pertEstimate") is None:
            item.pop("pertEstimate", None)
    item["updatedAt"] = now
    status = _get_record(state["statuses"], item["statusId"], "Status")
    detail = f"Updated {item['key']}."
    if previous_status["id"] != status["id"]:
        detail = f"Changed status from {previous_status['name']} to {status['name']}."
    _add_activity(state, now, "updated", item["title"], detail, item["id"])


def _move_item(state: Snapshot, action: dict, now: str) -> None:
    items = state["items"]
    item = _get_record(items, action.get("id"), "Work item")
    if "parentId" not in action:
        raise WorkspaceError("Destination item ID is required.")
    parent_id = action["parentId"]
    if parent_id is not None:
        destination = _get_record(items, parent_id, "Destination item")
        if parent_id in _descendant_ids(items, item["id"]):
            raise WorkspaceError("Choose a destination outside this work item and its descendants.")
    else:
        destination = None
    before_id = action.get("beforeId")
    before = None if before_id is None else _get_record(items, before_id, "Item to place before")
    if before is not None and (before["parentId"] != parent_id or before is item):
        raise WorkspaceError("The insertion point must be another item in the destination.")

    original_parent = item["parentId"]
    source = _find_record(items, original_parent)
    previous_projects = _project_ids(items, item["id"])
    items.remove(item)
    item.update(parentId=parent_id, updatedAt=now)
    if before is not None:
        index = items.index(before)
    else:
        index = next((position + 1 for position in range(len(items) - 1, -1, -1)
                      if items[position]["parentId"] == parent_id), len(items))
    items.insert(index, item)
    destination_name = destination["title"] if destination else "the workspace root"
    if original_parent == parent_id:
        detail = f"Reordered within {destination_name}."
    else:
        source_name = source["title"] if source else "the workspace root"
        detail = f"Moved from {source_name} to {destination_name}."
    project_ids = list(dict.fromkeys(previous_projects + _project_ids(items, item["id"])))
    _add_activity(state, now, "moved", item["title"], detail, item["id"], project_ids)


def _delete_item(state: Snapshot, action: dict, now: str) -> None:
    item = _get_record(state["items"], action.get("id"), "Work item")
    ids = _descendant_ids(state["items"], item["id"])
    project_ids = _project_ids(state["items"], item["id"])
    state["nextItemNumber"] = _next_number(state)
    state["items"] = [entry for entry in state["items"] if entry["id"] not in ids]
    for entry in state["items"]:
        previous = entry.get("predecessorIds", [])
        kept = [predecessor for predecessor in previous if predecessor not in ids]
        if kept != previous:
            entry.update(predecessorIds=kept, updatedAt=now)
    nested_count = len(ids) - 1
    detail = f"Deleted {item['key']}"
    if nested_count:
        label = "nested item" if nested_count == 1 else "nested items"
        detail += f" and {nested_count} {label}"
    _add_activity(state, now, "deleted", item["title"], detail + ".", item["id"], project_ids)


def _note_list(item: dict, action: dict) -> list[dict]:
    """! Route every note command, including Undo and move, to one permitted list."""
    field = action.get("noteField", "comments")
    if field == "comments":
        return item["comments"]
    if field != "pendingTasks" or item["kind"] != "project":
        raise WorkspaceError("Choose a valid note list. Pending tasks belong to a project.")
    return item.setdefault("pendingTasks", [])


def _comment_record(action: dict, now: str) -> dict:
    """! Store an optional calendar date separately from the actual posting time."""
    body = _read_text(action.get("body"), "Comment", MAX_COMMENT_UNITS)
    comment = {"id": str(uuid4()), "body": body, "createdAt": now}
    if "styles" in action:
        validate_styles(body, action["styles"])
        if action["styles"]:
            comment["styles"] = deepcopy(action["styles"])
    if "noteDate" in action:
        if not is_note_date(action["noteDate"]):
            raise WorkspaceError("Note date must be a valid date in YYYY-MM-DD format.")
        comment["noteDate"] = action["noteDate"]
    return comment


def _add_comment(state: Snapshot, action: dict, now: str) -> None:
    item = _get_record(state["items"], action.get("id"), "Work item")
    _note_list(item, action).append(_comment_record(action, now))
    item["updatedAt"] = now
    label = "Added a pending task to" if action.get("noteField") == "pendingTasks" else "Commented on"
    _add_activity(state, now, "commented", item["title"], f"{label} {item['key']}.", item["id"])


def _import_comments(state: Snapshot, action: dict, now: str) -> None:
    """! Add a reviewed selection in one revision. Recheck source IDs at commit time per item."""
    item = _get_record(state["items"], action.get("id"), "Work item")
    entries = action.get("comments")
    if not isinstance(entries, list) or not 1 <= len(entries) <= 120:
        raise WorkspaceError("Choose between 1 and 120 notes to import at once.")
    notes = _note_list(item, action)
    seen = {record.get("sourceId") for record in notes}
    for entry in entries:
        _require_record(entry, "Imported comment")
        source = _read_text(entry.get("sourceId"), "Comment source", 300)
        if source in seen:
            raise WorkspaceError("A selected comment has already been added. Fetch the latest list and try again.")
        seen.add(source)
        notes.append({**_comment_record(entry, now), "sourceId": source})
    item["updatedAt"] = now
    detail = f"Imported {len(entries)} {'note' if len(entries) == 1 else 'notes'} on {item['key']}."
    _add_activity(state, now, "commented", item["title"], detail, item["id"])


def _set_comment_check(state: Snapshot, action: dict, now: str) -> None:
    item = _get_record(state["items"], action.get("id"), "Work item")
    comment = _get_record(_note_list(item, action), action.get("commentId"), "Comment")
    checked = action.get("checked")
    comment["body"] = set_checkbox(comment["body"], action.get("line"), checked)
    item["updatedAt"] = now
    verb = "Completed" if checked else "Reopened"
    _add_activity(state, now, "updated", item["title"], f"{verb} a checklist item on {item['key']}.", item["id"])


def _change_comments(state: Snapshot, action: dict, now: str) -> None:
    """! Save all selected note edits in one revision without logging private text."""
    item = _get_record(state["items"], action.get("id"), "Work item")
    notes = _note_list(item, action)
    notes[:] = change_comments(notes, action.get("changes"))
    item["updatedAt"] = now
    _add_activity(state, now, "updated", item["title"], f"Edited saved notes on {item['key']}.", item["id"])


def _edit_comment_line(state: Snapshot, action: dict, now: str) -> None:
    """! Change one saved line without changing the note's date, author or identity."""
    item = _get_record(state["items"], action.get("id"), "Work item")
    notes = _note_list(item, action)
    comment = _get_record(notes, action.get("commentId"), "Comment")
    line = action.get("line")
    body = edit_line(comment["body"], line, action.get("text"))
    if "lineStyles" in action:
        updated = with_line_styles({**comment, "body": body}, line, action["lineStyles"])
    else:
        updated = with_body(comment, body)
    notes[notes.index(comment)] = updated
    item["updatedAt"] = now
    _add_activity(state, now, "updated", item["title"], f"Edited a comment line on {item['key']}.", item["id"])


def _reorder_comment_line(state: Snapshot, action: dict, now: str) -> None:
    """! Reorder lines in one saved comment without changing its identity or timestamp."""
    item = _get_record(state["items"], action.get("id"), "Work item")
    notes = _note_list(item, action)
    comment = _get_record(notes, action.get("commentId"), "Comment")
    source, target = action.get("line"), action.get("toLine")
    body = reorder_line(comment["body"], source, target)
    # Reorder by identity, even if several lines contain identical words.
    rows = None
    if comment.get("styles"):
        lines = comment["body"].split("\n")
        rows = list(range(len(lines)))
        end = _branch_end(lines, source)
        destination = branch_destination(lines, source, target)
        branch = rows[source:end]
        del rows[source:end]
        rows[destination:destination] = branch
    notes[notes.index(comment)] = with_body(comment, body, rows)
    item["updatedAt"] = now
    _add_activity(state, now, "updated", item["title"], f"Reordered comment lines on {item['key']}.", item["id"])


def _move_comment_line(state: Snapshot, action: dict, now: str) -> None:
    """Move a saved row into a project's comments in the same revision."""
    items = state["items"]
    source = _get_record(items, action.get("id"), "Work item")
    target = _get_record(items, action.get("projectId"), "Destination project")
    if target is source or target["kind"] != "project":
        raise WorkspaceError("Choose a different project as the destination.")
    notes, destination = _note_list(source, action), _note_list(target, action)
    comment = _get_record(notes, action.get("commentId"), "Comment")
    line = action.get("line")
    selected, remaining = take_line(comment["body"], line)
    moved = with_body(comment, selected, [line])
    if remaining.strip():
        moved["id"] = str(uuid4())
        # A single moved line is not the complete source comment in the target.
        moved.pop("sourceId", None)
        rows = list(range(comment["body"].count("\n") + 1))
        del rows[line]
        notes[notes.index(comment)] = with_body(comment, remaining, rows)
    else:
        if comment.get("sourceId") and any(record.get("sourceId") == comment["sourceId"]
                                           for record in destination):
            raise WorkspaceError("This imported comment is already in the destination project.")
        notes.remove(comment)
        if _find_record(destination, moved["id"]):
            moved["id"] = str(uuid4())
    destination.append(moved)
    source["updatedAt"] = target["updatedAt"] = now
    scopes = _project_ids(items, source["id"]) + _project_ids(items, target["id"])
    detail = f"Moved a comment line from {source['title']} ({source['key']}) to {target['title']} ({target['key']})."
    _add_activity(state, now, "moved", target["title"], detail, target["id"], list(dict.fromkeys(scopes)))


def _edit_document_links(state: Snapshot, action: dict, now: str) -> None:
    """! Record a single activity entry per change, without retaining old file paths."""
    item = _get_record(state["items"], action.get("id"), "Work item")
    detail = change_document_links(item, action)
    if detail:
        item["updatedAt"] = now
        _add_activity(state, now, "updated", item["title"], detail, item["id"])


def _update_workspace(state: Snapshot, action: dict, now: str) -> None:
    name = _read_text(action.get("name"), "Workspace name", 80)
    state["workspace"]["name"] = name
    _add_activity(state, now, "workspaceUpdated", name, "Updated the workspace name.")


def _save_status(state: Snapshot, action: dict, now: str) -> None:
    record_id = action.get("id")
    existing = None if record_id is None else _get_record(state["statuses"], record_id, "Status")
    name = _read_text(action.get("name"), "Status name", 40)
    color = _read_color(action.get("color"))
    if any(other is not existing and other["name"].lower() == name.lower() for other in state["statuses"]):
        raise WorkspaceError("Choose a unique status name.")
    if existing is None:
        state["statuses"].append({"id": str(uuid4()), "name": name, "color": color})
        _add_activity(state, now, "statusCreated", name, "Added a workflow status.")
    else:
        existing.update(name=name, color=color)
        _add_activity(state, now, "statusUpdated", name, "Updated a workflow status.")


def _save_member(state: Snapshot, action: dict, now: str) -> None:
    record_id = action.get("id")
    existing = None if record_id is None else _get_record(state["members"], record_id, "Member")
    name = _read_text(action.get("name"), "Member name", 80)
    color = _read_color(action.get("color"))
    words = name.split()
    initials = words[0][:2] if len(words) == 1 else words[0][0] + words[-1][0]
    values = {"name": name, "initials": initials.upper(), "color": color}
    for key, label, maximum in MEMBER_DETAIL_FIELDS:
        if key in action:
            values[key] = _read_text(action[key], label, maximum, allow_blank=True)
    if existing is None:
        state["members"].append({"id": str(uuid4()), **values})
        _add_activity(state, now, "memberCreated", name, "Added a workspace member.")
    else:
        existing.update(values)
        _add_activity(state, now, "memberUpdated", name, "Updated a workspace member.")


_COMMANDS = {
    **dict.fromkeys(DOCUMENT_LINK_ACTIONS, _edit_document_links),
    "createItem": _create_item, "updateItem": _update_item, "moveItem": _move_item,
    "deleteItem": _delete_item, "addComment": _add_comment, "setCommentCheck": _set_comment_check,
    "importComments": _import_comments, "editCommentLine": _edit_comment_line, "changeComments": _change_comments,
    "moveCommentLine": _move_comment_line, "reorderCommentLine": _reorder_comment_line,
    "updateWorkspace": _update_workspace, "saveStatus": _save_status, "saveMember": _save_member,
}


def apply_action(snapshot: Snapshot, action: dict) -> Snapshot:
    """! Apply a command to a validated snapshot without modifying the input.

    @param snapshot Current validated workspace snapshot.
    @param action Command using the same keys as the FlowPilot workspace JSON API.
    @return The updated snapshot with its original revision.
    @throws WorkspaceError The action is unsupported or invalid.
    """
    command = _require_record(action, "Action").get("type")
    if not isinstance(command, str) or command not in _COMMANDS:
        raise WorkspaceError("Choose a supported workspace action.")
    next_snapshot = deepcopy(snapshot)
    now = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    _COMMANDS[command](next_snapshot, action, now)
    return next_snapshot
