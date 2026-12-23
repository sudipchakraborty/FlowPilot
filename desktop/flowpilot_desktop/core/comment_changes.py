"""! Validate and apply one reversible edit to a work item's saved notes."""

from copy import deepcopy

from .comment_text import MAX_COMMENT_UNITS
from .errors import WorkspaceError
from .note_styles import validate_styles
from .schema import _is_timestamp, is_bounded_text, is_nonempty_text, is_note_date, is_safe_integer


def _check_body(note):
    body = note.get("body")
    if not is_nonempty_text(body) or not is_bounded_text(body, MAX_COMMENT_UNITS):
        raise WorkspaceError(f"Each saved note must contain text and fit within {MAX_COMMENT_UNITS} characters.")
    if "styles" in note:
        validate_styles(body, note["styles"])


def _check_record(note):
    """! Accept only reusable saved-note fields on removal or restoration."""
    fields = {"id", "createdAt", "body", "noteDate", "author", "sourceId", "styles"}
    if not isinstance(note, dict) or note.keys() - fields:
        raise WorkspaceError("Choose a saved note with supported fields.")
    if not is_nonempty_text(note.get("id")) or not _is_timestamp(note.get("createdAt")):
        raise WorkspaceError("The saved note needs its original ID and timestamp.")
    if "noteDate" in note and not is_note_date(note["noteDate"]):
        raise WorkspaceError("The saved note has an invalid date.")
    for field in ("author", "sourceId"):
        if field in note and not (is_nonempty_text(note[field]) and is_bounded_text(note[field], 300)):
            raise WorkspaceError("The saved note has an invalid author or source.")
    _check_body(note)


def _metadata(note):
    return {key: value for key, value in note.items() if key not in ("body", "styles")}


def change_comments(comments: list[dict], changes: object) -> list[dict]:
    """! Apply a batch without writing through to the supplied comments or changes.

    @param comments Current notes in storage order, independent of the view's date sorting.
    @param changes Records containing index, before and after. Edits and removals address
        the original list. Restorations (before is null) address the final list.
    @return The new note list, keeping all unchanged records in their original order.
    @throws WorkspaceError A target is stale, invalid, duplicated or not reversible.
    """
    if not isinstance(changes, list) or not changes:
        raise WorkspaceError("Choose saved notes to change.")
    edits = {}
    restored = {}
    ids = {note["id"] for note in comments}
    sources = {note["sourceId"] for note in comments if "sourceId" in note}
    for change in changes:
        if not isinstance(change, dict) or change.keys() != {"index", "before", "after"}:
            raise WorkspaceError("Provide the position and old and new values of each saved note.")
        index, before, after = change["index"], change["before"], change["after"]
        if not is_safe_integer(index) or before == after:
            raise WorkspaceError("Choose a valid saved note and make a change.")
        if before is None:
            _check_record(after)
            if index in restored or after["id"] in ids or after.get("sourceId") in sources:
                raise WorkspaceError("The saved note, source or position is already in use.")
            ids.add(after["id"])
            if "sourceId" in after:
                sources.add(after["sourceId"])
            restored[index] = deepcopy(after)
            continue
        if index in edits or index >= len(comments) or comments[index] != before:
            raise WorkspaceError("The selected notes changed. Review the latest notes and try again.")
        if after is None:
            _check_record(before)  # A deleted record must be eligible for Undo.
            edits[index] = None
        else:
            if not isinstance(after, dict) or _metadata(after) != _metadata(before):
                raise WorkspaceError("Only the text and formatting of an existing note can change.")
            _check_body(after)
            edits[index] = deepcopy(after)

    # Merge into final positions in linear time, including when every note is restored.
    kept = [value for i, note in enumerate(comments) if (value := edits.get(i, note)) is not None]
    if not restored:
        return kept
    size = len(kept) + len(restored)
    if any(index >= size for index in restored):
        raise WorkspaceError("The original saved note position is unavailable.")
    remaining = iter(kept)
    return [restored[i] if i in restored else next(remaining) for i in range(size)]
