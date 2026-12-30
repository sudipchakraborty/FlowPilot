"""! Translate a local model's constrained answers into reviewed FlowPilot operations."""

from datetime import date, timedelta
import re

from ..core.schema import KINDS, PRIORITIES, is_bounded_text, is_date
from ..selectors import descendants
from .commands import COMMAND_HELP, Command, parse_command, resolve_item

_CREATE = {f"create_{kind}": kind for kind in KINDS}
_LISTS = ("list_projects", "list_items", "list_tasks")
_ACTIONS = (*_CREATE, *_LISTS, "rename", "open", "status", "move", "delete", "priority", "assign",
            "due", "comment", "progress", "pending", "help", "unknown")
_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": list(_ACTIONS)},
        "target": {"type": "string"},
        "value": {"type": "string"},
    },
    "required": ["action", "target", "value"],
    "additionalProperties": False,
}
_INSTRUCTIONS = """Translate a single FlowPilot command to JSON. action: create_project, create_task, create_epic, \
create_subtask, list_projects, list_items, list_tasks, rename, open, status, priority, assign, due, comment, \
progress, pending, move, delete, help or unknown.
target = existing item key or exact name. For CREATE target is the parent project or item if specified, \
otherwise "". For create and rename value is the new title. For move value is destination or root. \
For updates value is the new status, priority, person, date or note text. Copy names exactly. \
Use "" for unused fields. Unrelated or multiple actions = unknown.
Examples (action, target, value):
Create a project named Metro -> create_project, "", Metro
Add task Read plans to project Metro -> create_task, Metro, Read plans
Set FP-6 to done -> status, FP-6, Done
Rename FP-2 to Draft -> rename, FP-2, Draft
Add a progress update on FP-3: tested -> progress, FP-3, tested
Move FP-8 under FP-2 -> move, FP-8, FP-2
Add a pending task to FP-7: Fix door -> pending, FP-7, Fix door
Add a progress update to FP-8: Paint ready -> progress, FP-8, Paint ready
Add a comment on FP-9: Delivery complete -> comment, FP-9, Delivery complete
Run a shell command -> unknown, "", ""
"""
_RETRY = "I couldn't match one FlowPilot command. Include an exact title or FP key, or type help."


def interpret(runtime, request):
    """! Run in a background job. Only the request and static instructions reach the model."""
    return runtime.complete(_INSTRUCTIONS, request, _SCHEMA)


def _literal(text, request):
    """! Require names, notes and item keys to come from the user's own words."""
    if not text or not re.search(r"(?<!\w)" + re.escape(text.casefold()) + r"(?!\w)", request.casefold()):
        raise ValueError("Qwen could not identify the exact name or text. Try quoting it or use an FP key.")
    return text


def _label(item):
    return f"{item['key']} · {item['title']}" if item else "the workspace root"


def _check_references(request, action, target, value):
    """! Reject omitted or reversed FP keys instead of substituting the open project."""
    keys = re.findall(r"\bFP-\d+\b", request, re.IGNORECASE)
    if not keys:
        return
    references = [target, value] if action == "move" else [target]
    # New titles and quoted notes can themselves contain an item key.
    if action in (*_CREATE, "rename", "progress", "pending", "comment"):
        references.append(value)
    expected = re.findall(r"\bFP-\d+\b", " ".join(references), re.IGNORECASE)
    if [key.upper() for key in keys] != [key.upper() for key in expected]:
        raise ValueError("The item keys did not match the request. Check the keys and try again.")


def _due(value, today):
    relative = {"today": today, "tomorrow": today + timedelta(days=1)}
    if value.casefold() in relative:
        return relative[value.casefold()].isoformat()
    if not is_date(value):
        raise ValueError("Use today, tomorrow or a date in YYYY-MM-DD format.")
    return value


def _patch(action, value, request, snapshot, today):
    """! Map a single proposed change to known fields and resolve names on this PC."""
    if action == "rename":
        return "title", _literal(value, request), value
    if action == "status":
        matches = [row for row in snapshot["statuses"]
                   if value.casefold() in (row["id"].casefold(), row["name"].casefold())]
        if len(matches) != 1:
            raise ValueError("Use a status from Workspace settings.")
        return "statusId", matches[0]["id"], matches[0]["name"]
    if action == "priority":
        if value.casefold() not in PRIORITIES:
            raise ValueError("Choose low, medium, high or urgent priority.")
        return "priority", value.casefold(), value.casefold()
    if action == "due":
        # Prefer the actual date in the request over a model's guessed calendar date.
        dates = re.findall(r"\b(?:today|tomorrow|\d{4}-\d{2}-\d{2})\b", request, re.IGNORECASE)
        if len(dates) != 1:
            raise ValueError("Give one due date as today, tomorrow or YYYY-MM-DD.")
        day = _due(dates[0], today)
        return "dueDate", day, day
    if action == "assign":
        if value.casefold() == "unassigned" and "unassign" in request.casefold():
            return "assigneeId", None, "Unassigned"
        _literal(value, request)
        members = [row for row in snapshot["members"] if row["name"].casefold() == value.casefold()]
        if len(members) != 1:
            raise ValueError("Use a unique assignee name from Workspace settings.")
        return "assigneeId", members[0]["id"], members[0]["name"]
    raise ValueError(_RETRY)


def resolve_intent(data, request, snapshot, project_id=None, *, today=None):
    """! Validate one proposal without mutating or sending the workspace.

    @param data Untrusted action, target and value strings returned by the model.
    @param request Original command, used to verify references and literal text.
    @param snapshot Current workspace used to resolve names and keys.
    @param project_id Project used when no parent was specified for a new task.
    @param today Local calendar date, injectable for relative dates.
    @return Command with plain preview text and a locally constructed operation.
    """
    if not isinstance(data, dict) or set(data) != set(_SCHEMA["required"]) or any(
            not is_bounded_text(field, 1000) or any(ord(c) < 32 for c in field) for field in data.values()):
        raise ValueError(_RETRY)
    action, target, value = (data[key].strip() for key in _SCHEMA["required"])
    if action not in _ACTIONS or action == "unknown":
        raise ValueError(_RETRY)
    if action == "help":
        return Command(output=COMMAND_HELP)
    # Explicit note headings take precedence over a model confusing a note with a status.
    heading, separator, body = request.partition(":")
    if separator and action in ("status", "progress", "pending", "comment", "create_task"):
        for phrase, note in (("progress update", "progress"), ("pending task", "pending"), ("comment", "comment")):
            if re.search(rf"\b{phrase}\b", heading, re.IGNORECASE):
                _literal(value, body)
                action, value = note, body.strip()
                break
    _check_references(request, action, target, value)
    current = next((row for row in snapshot["items"] if row["id"] == project_id), None)

    def existing(name):
        if name.casefold() in ("current project", "this project") and current:
            _literal(name, request)
            return current
        return resolve_item(snapshot, _literal(name, request))

    if action in _LISTS:
        if not target:
            return parse_command(action.replace("_", " "), snapshot)
        parent = existing(target)
        scope = descendants(snapshot["items"], parent["id"])
        rows = [row for row in snapshot["items"] if row["id"] in scope]
        return parse_command(action.replace("_", " "), {"items": rows})
    if action in _CREATE:
        kind = _CREATE[action]
        _literal(value, request)
        parent = existing(target) if target else (None if kind == "project" else current)
        fields = {"kind": kind, "title": value, "parentId": parent["id"] if parent else None}
        return Command(output=f"Create {kind} “{value}” under {_label(parent)}.",
                       action={"type": "createItem", "item": fields})

    item = existing(target) if target else current if action in ("progress", "pending") else None
    if not item:
        raise ValueError("Specify an existing item key or a unique exact title.")
    identifier, name = item["id"], _label(item)
    if action == "open":
        return Command(project_id=identifier) if item["kind"] == "project" else Command(open_id=identifier)
    if action == "delete":
        return Command(output=f"Delete {name} and its children.", delete_id=identifier)
    if not value:
        raise ValueError(_RETRY)
    if action == "move":
        parent = None if value.casefold() == "root" and "root" in request.casefold() else existing(value)
        return Command(output=f"Move {name} under {_label(parent)}.",
                       action={"type": "moveItem", "id": identifier, "parentId": parent["id"] if parent else None})
    if action in ("comment", "progress", "pending"):
        if action != "comment" and item["kind"] != "project":
            raise ValueError("Choose a project for progress updates and pending tasks.")
        change = {"type": "addComment", "id": identifier, "body": _literal(value, request)}
        if action == "pending":
            change["noteField"] = "pendingTasks"
        label = {"comment": "comment", "progress": "progress update", "pending": "pending task"}[action]
        return Command(output=f"Add {label} to {name} — “{value}”", action=change)
    key, saved, shown = _patch(action, value, request, snapshot, today or date.today())
    field = {"rename": "title", "assign": "assignee", "due": "due date"}.get(action, action)
    return Command(output=f"Set {field} of {name} to “{shown}”.",
                   action={"type": "updateItem", "id": identifier, "patch": {key: saved}})
