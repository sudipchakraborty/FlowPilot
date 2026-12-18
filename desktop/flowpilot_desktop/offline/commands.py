"""! Parse a restricted command language into existing workspace operations."""

from dataclasses import dataclass
import shlex

from ..core.schema import KINDS


COMMAND_HELP = """Commands
  list projects
  create project "Panel upgrade"
  create task "Check wiring" under FP-1
  open FP-1
  rename FP-1 "Panel upgrade phase 2"
  status FP-1 "In progress"
  move FP-2 under FP-1
  move FP-2 root
  delete FP-1

Use an item key or quote an exact title. Commands run inside FlowPilot."""


@dataclass(frozen=True)
class Command:
    """! Parsed result. The caller handles navigation and confirms deletions."""

    output: str = ""
    action: dict | None = None
    open_id: str | None = None
    delete_id: str | None = None


def _item(snapshot, target):
    needle = target.casefold()
    match = next((item for item in snapshot["items"] if item["key"].casefold() == needle), None)
    if match:
        return match
    matches = [item for item in snapshot["items"] if item["title"].casefold() == needle]
    if len(matches) != 1:
        raise ValueError("Use an existing item key or a unique exact title.")
    return matches[0]


def _create(snapshot, args):
    if len(args) not in (2, 4) or args[0].lower() not in KINDS or (len(args) == 4 and args[2].lower() != "under"):
        raise ValueError('Use create project "Name" or create task "Name" under FP-1.')
    kind, title = args[0].lower(), args[1]
    parent = _item(snapshot, args[3])["id"] if len(args) == 4 else None
    return Command(action={"type": "createItem", "item": {"title": title, "kind": kind, "parentId": parent}})


def parse_command(text, snapshot):
    """! Resolve one workspace command against the supplied snapshot.

    @return A message, navigation target, delete target, or workspace action.
    """
    try:
        words = shlex.split(text)
    except ValueError as error:
        raise ValueError("Check the quotes in your command.") from error
    if not words:
        return Command()
    verb, *args = words
    verb = verb.lower()
    if verb == "help" and not args:
        return Command(output=COMMAND_HELP)
    if verb == "list" and [word.lower() for word in args] in (["projects"], ["items"]):
        rows = snapshot["items"]
        if args[0].lower() == "projects":
            rows = [item for item in rows if item["kind"] == "project"]
        return Command(output="\n".join(f"{item['key']}  {item['title']}" for item in rows[:100]) or "No matches.")
    if verb == "create":
        return _create(snapshot, args)
    if verb in ("open", "delete") and len(args) == 1:
        identifier = _item(snapshot, args[0])["id"]
        return Command(open_id=identifier) if verb == "open" else Command(delete_id=identifier)
    if verb in ("rename", "status") and len(args) == 2:
        identifier = _item(snapshot, args[0])["id"]
        patch = {"title": args[1]}
        if verb == "status":
            status = next((row for row in snapshot["statuses"]
                           if args[1].casefold() in (row["id"].casefold(), row["name"].casefold())), None)
            if status is None:
                raise ValueError("Use a status from Workspace settings.")
            patch = {"statusId": status["id"]}
        return Command(action={"type": "updateItem", "id": identifier, "patch": patch})
    if verb == "move" and ((len(args) == 3 and args[1].lower() == "under")
                           or (len(args) == 2 and args[1].lower() == "root")):
        identifier = _item(snapshot, args[0])["id"]
        parent = _item(snapshot, args[2])["id"] if len(args) == 3 else None
        return Command(action={"type": "moveItem", "id": identifier, "parentId": parent})
    raise ValueError("Unknown command or arguments. Type help for supported commands.")
