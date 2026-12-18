"""! Move a project between two local FlowPilot workspaces without a UI dependency."""

from contextlib import ExitStack, nullcontext, suppress
from datetime import UTC, datetime
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from uuid import uuid4

from ..attachments.store import AttachmentStore, attachment_root
from ..core.errors import RevisionConflict, WorkspaceError
from ..core.json_file import _replace_file, write_json_atomically
from ..core.repository import JsonWorkspaceRepository
from ..core.schema import MAX_SAFE_INTEGER, is_safe_integer, validate_snapshot
from ..core.workspace import _add_activity, _descendant_ids, _next_number


def _project_items(items, project_id):
    """! Collect the entire subtree, refusing to break scheduling links in either direction."""
    by_id = {item["id"]: item for item in items}
    if not isinstance(project_id, str) or by_id.get(project_id, {}).get("kind") != "project":
        raise WorkspaceError("Select an existing project to move.")
    selected = _descendant_ids(items, project_id)
    for item in items:
        for predecessor in item.get("predecessorIds", []):
            if (predecessor in selected) != (item["id"] in selected):
                raise WorkspaceError(
                    f"Remove the dependency between {item['key']} and {by_id[predecessor]['key']} "
                    "before moving this project. Both items must stay in the same workspace."
                )
    return [item for item in items if item["id"] in selected]


def check_project(snapshot, project_id, expected_revision):
    """! Check the selected subtree before allocating a new destination on disk.

    The move repeats these checks while holding both repository locks.
    """
    if snapshot["revision"] != expected_revision:
        raise RevisionConflict(expected_revision, snapshot["revision"])
    _project_items(snapshot["items"], project_id)


def _matching_setting(field, row, existing):
    if existing.get(row["id"]) == row:
        return row["id"]
    if field == "statuses":
        name = row["name"].strip().casefold()
        return next((key for key, value in existing.items() if value["name"].strip().casefold() == name), None)
    # Recognize an assignee copied under a different ID by an earlier move. Never
    # infer a person's identity from the name, initials and badge colour alone.
    if row.get("email", "").strip() or row.get("employeeCode", "").strip():
        return next((key for key, value in existing.items() if value == {**row, "id": key}), None)
    return None


def _merge_settings(source, target, field, required):
    """! Copy only referenced settings and preserve all existing destination values."""
    existing = {row["id"]: row for row in target[field]}
    mapping = {None: None}
    for row in source[field]:
        original = row["id"]
        if original not in required:
            continue
        new = _matching_setting(field, row, existing)
        if new is None:
            new = str(uuid4()) if original in existing else original
            existing[new] = {**row, "id": new}
            target[field].append(existing[new])
        mapping[original] = new
    return mapping


def _item_ids(moving, target, target_path):
    """! Avoid reactivating a retired item's private attachments or history in the target."""
    reserved = {item["id"] for item in target["items"]}
    for entry in target["activity"]:
        reserved.add(entry["itemId"])
        reserved.update(entry.get("projectIds", ()))
    # AttachmentStore checks membership. Check each candidate against the incoming
    # set while the target is locked, before making its ID visible there.
    files = AttachmentStore(attachment_root(target_path), lambda: {"items": moving})
    has_files = files.root.exists()
    mapping = {}
    for item in moving:
        old = item["id"]
        collision = old in reserved or (has_files and files.list(old))
        mapping[old] = str(uuid4()) if collision else old
    return mapping


def _prepare(source, target, project_id, target_path):
    """! Prepare two independent in-memory snapshots and the old-to-new item ID mapping."""
    moving = _project_items(source["items"], project_id)
    ids = _item_ids(moving, target, target_path)
    statuses = _merge_settings(source, target, "statuses", {item["statusId"] for item in moving})
    members = _merge_settings(source, target, "members", {item["assigneeId"] for item in moving})

    # Allocate collisions above both sets of keys, including yet-to-be-added rows.
    number = _next_number({**target, "items": target["items"] + moving})
    used = {item["key"].casefold() for item in target["items"]}
    for item in moving:
        new = dict(item)
        if item["key"].casefold() in used:
            while f"fp-{number}" in used:
                number += 1
            if number >= MAX_SAFE_INTEGER:
                raise WorkspaceError("The destination has reached its work item number limit.")
            new["key"] = f"FP-{number}"
            number += 1
        used.add(new["key"].casefold())
        new["id"] = ids[item["id"]]
        new["parentId"] = None if item["id"] == project_id else ids[item["parentId"]]
        new["statusId"] = statuses[item["statusId"]]
        new["assigneeId"] = members[item["assigneeId"]]
        if "predecessorIds" in item:
            new["predecessorIds"] = [ids[p] for p in item["predecessorIds"]]
        target["items"].append(new)

    title = next(item["title"] for item in moving if item["id"] == project_id)
    now = datetime.now(UTC).isoformat(timespec="milliseconds")
    # Each workspace keeps its own audit trail, including the old parent context.
    _add_activity(source, now, "moved", title, "Moved project to another workspace.", project_id)
    _add_activity(target, now, "moved", title, "Received project from another workspace.", ids[project_id])
    source["nextItemNumber"] = _next_number(source)
    source["items"] = [item for item in source["items"] if item["id"] not in ids]
    target["nextItemNumber"] = number
    for snapshot in (source, target):
        snapshot["revision"] += 1
        validate_snapshot(snapshot)
    return ids


def _discard_copy(store, item_id, attachment_id):
    # Any file that cannot be retired is unreferenced. Future moves will avoid
    # its item ID. Keep the original cause of the failed transaction visible.
    with suppress(WorkspaceError):
        store.remove(item_id, attachment_id)


def _publish(source_path, target_path, source, target, original_items, ids):
    """! Publish files, then target, then source. Keep a byte-exact rollback copy on disk."""
    original = AttachmentStore(attachment_root(source_path), lambda: {"items": original_items})
    received = AttachmentStore(attachment_root(target_path), lambda: target)
    with TemporaryDirectory(dir=target_path.parent, prefix=".move-", ignore_cleanup_errors=True) as directory:
        # Reserve the original destination before copying files in case the disk fills up.
        backup = Path(directory) / "previous.json"
        copyfile(target_path, backup)
        with ExitStack() as undo:
            if original.root.exists():
                for old, new in ids.items():
                    for record in original.list(old):
                        metadata, content = original.download(old, record["id"])
                        received.restore(new, metadata, content)
                        undo.callback(_discard_copy, received, new, metadata["id"])
            write_json_atomically(target_path, target)
            try:
                write_json_atomically(source_path, source)
            except Exception:
                try:
                    _replace_file(backup, target_path)
                except OSError as error:
                    # Both snapshots contain the project. Preserve both sets of files.
                    undo.pop_all()
                    raise WorkspaceError(
                        "The source is unchanged, but a copy remains in the destination. "
                        "Review both workspaces before trying again.", code="move_rollback_failed", status=500,
                    ) from error
                raise
            # As for item deletion, retired source files remain available to a restored backup.
            undo.pop_all()


def move_project(source: Path, destination: Path, project_id: str, *, source_revision: int,
                 destination_revision: int, authorize=None) -> int:
    """! Move a project and its descendants to the root of another local workspace.

    @param source Source workspace JSON file selected by the host.
    @param destination Receiving workspace JSON file selected by the host.
    @param project_id ID of the project to detach, including a nested project.
    @param source_revision Source revision approved by the operator.
    @param destination_revision Destination revision approved by the operator.
    @param authorize Optional factory for a context manager that verifies and holds
        permissions. The host must authorize access to both paths. This guard runs
        under both repository locks, following the existing edit lock order.
    @return Number of items moved, including the project.
    @throws WorkspaceError A selection, permission, dependency or storage check failed.
    """
    left = JsonWorkspaceRepository(source, None)
    right = JsonWorkspaceRepository(destination, None)
    if left.data_path == right.data_path:
        raise WorkspaceError("Choose a different destination workspace.")
    if not is_safe_integer(source_revision) or not is_safe_integer(destination_revision):
        raise WorkspaceError("Refresh both workspaces before moving the project.")
    with ExitStack() as locks:
        for repository in sorted((left, right), key=lambda repo: repo.data_path):
            locks.enter_context(repository._locked())
        locks.enter_context(authorize() if authorize is not None else nullcontext())
        if left.data_path.samefile(right.data_path):
            raise WorkspaceError("Choose a different destination workspace.")
        old, new = left._load(), right._load()
        for snapshot, revision in ((old, source_revision), (new, destination_revision)):
            if snapshot["revision"] != revision:
                raise RevisionConflict(revision, snapshot["revision"])
        original_items = old["items"]
        ids = _prepare(old, new, project_id, right.data_path)
        _publish(left.data_path, right.data_path, old, new, original_items, ids)
        return len(ids)
