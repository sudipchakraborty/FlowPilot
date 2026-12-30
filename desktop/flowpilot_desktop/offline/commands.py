"""! Parse a restricted command language into existing workspace operations."""

from dataclasses import dataclass
import shlex

from ..core.schema import KINDS


COMMAND_HELP = """Commands
  list projects
  list items
  list tasks
  create project "Panel upgrade"
  create task "Check wiring" under FP-1
  open FP-1
  rename FP-1 "Panel upgrade phase 2"
  status FP-1 "In progress"
  move FP-2 under FP-1
  move FP-2 root
  delete FP-1

Use a key or quote an exact title. Exact commands run immediately inside FlowPilot.

In Auto or Local Qwen, try one request at a time
  Please create a project called River Bridge
  Add a task called Review drawings under River Bridge
  Set FP-2 to high priority
  Assign FP-2 to Avery Park
  Make FP-2 due tomorrow
  Add a progress update to FP-1: Drawings approved

Review Qwen's proposed change before choosing Apply. Type help for these examples."""


class CommandSyntaxError(ValueError):
    """! The text did not use the exact grammar and may be a natural-language request."""


@dataclass(frozen=True)
class Command:
    """! Parsed result. The caller handles navigation and confirms deletions."""

    output: str = ""
    action: dict | None = None
    open_id: str | None = None
    delete_id: str | None = None
    project_id: str | None = None

    @property
    def changes_workspace(self):
        """! Identify both ordinary changes and a proposed deletion awaiting confirmation."""
        return self.action is not None or self.delete_id is not None


def resolve_item(snapshot, target):
    """! Look up an item by key or by an unambiguous exact title."""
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
        raise CommandSyntaxError('Use create project "Name" or create task "Name" under FP-1.')
    kind, title = args[0].lower(), args[1]
    parent = resolve_item(snapshot, args[3])["id"] if len(args) == 4 else None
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
    if verb == "list" and len(args) == 1 and args[0].lower() in ("projects", "items", "tasks"):
        rows = snapshot["items"]
        if args[0].lower() != "items":
            rows = [item for item in rows if item["kind"] == args[0].lower()[:-1]]
        return Command(output="\n".join(f"{item['key']}  {item['title']}" for item in rows[:100]) or "No matches.")
    if verb == "create":
        return _create(snapshot, args)
    if verb in ("open", "delete") and len(args) == 1:
        identifier = resolve_item(snapshot, args[0])["id"]
        return Command(open_id=identifier) if verb == "open" else Command(delete_id=identifier)
    if verb in ("rename", "status") and len(args) == 2:
        identifier = resolve_item(snapshot, args[0])["id"]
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
        identifier = resolve_item(snapshot, args[0])["id"]
        parent = resolve_item(snapshot, args[2])["id"] if len(args) == 3 else None
        return Command(action={"type": "moveItem", "id": identifier, "parentId": parent})
    raise CommandSyntaxError("Unknown command or arguments. Type help for supported commands.")
