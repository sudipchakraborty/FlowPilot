"""! Transform saved lines in display order without changing unrelated note metadata."""

import re

from .comment_text import _line_marker, display_numbering, editable_line_text
from .list_outline import change_level, number_outline, prepare_removal
from .note_styles import with_body


def note_changes(before, after):
    """! Build reversible changes using storage indices, even after whole notes disappear."""
    old = {note["id"]: note for note in before}
    new = {note["id"]: note for note in after}
    changes = [{"index": i, "before": note, "after": new.get(note["id"])}
               for i, note in enumerate(before) if new.get(note["id"]) != note]
    changes.extend({"index": i, "before": None, "after": note}
                   for i, note in enumerate(after) if note["id"] not in old)
    return changes


def selected_text(notes, locations, *, markers=False):
    """! Read only the selected lines, in the order shown by the host."""
    by_id = {note["id"]: display_numbering(note["body"]).split("\n") for note in notes}
    lines = [by_id[key][line].removesuffix("\r") for key, line in locations]
    return "\n".join(lines if markers else map(editable_line_text, lines))


def selected_styles(notes, locations):
    """! Map the selection's ranges to the row order of its local plain-text copy."""
    positions = {tuple(location): i for i, location in enumerate(locations)}
    result = []
    for note in notes:
        for span in note.get("styles", ()):
            line = positions.get((note["id"], span["line"]))
            if line is not None:
                result.append({**span, "line": line})
    return sorted(result, key=lambda span: span["line"])


def pasted_note(text, styles):
    """! Match the trim applied when a selection becomes an entirely new note."""
    if not styles:
        return {"body": text}
    body = text.strip()
    offset = text.count("\n", 0, len(text) - len(text.lstrip()))
    rows = range(offset, offset + body.count("\n") + 1)
    return with_body({"body": text, "styles": styles}, body, rows)


def level_change(notes, locations, *, outdent=False):
    """! Build one reversible change, never attaching a line to a different update."""
    keys = {key for key, _ in locations}
    if len(keys) != 1:
        return []
    for index, note in enumerate(notes):
        if note["id"] in keys:
            body = change_level(display_numbering(note["body"]), [row for _, row in locations], outdent=outdent)
            if body is not None:
                return [{"index": index, "before": note, "after": with_body(note, body)}]
            break
    return []


def revise_lines(notes, locations, replacement="", *, insert=False, styles=()):
    """! Replace or delete selected lines, or paste below the last selected line.

    @param notes Original records in storage order.
    @param locations Pairs of note ID and zero-based line number in visual order.
    @param replacement Plain text. An empty value removes the selected rows.
    @param insert Insert without overwriting selected text, keeping pasted markers.
    @param styles Optional formatting of a locally copied selection, relative to the inserted rows.
    @return A new list of notes with existing metadata and line separators preserved.
    """
    lines = replacement.replace("\r\n", "\n").replace("\r", "\n").split("\n") if replacement else []
    changes = {}
    for position, (key, number) in enumerate(locations):
        if not insert or position == len(locations) - 1:
            changes.setdefault(key, {})[number] = position
    revised = []
    for note in notes:
        affected = changes.get(note["id"])
        if not affected:
            revised.append(note)
            continue
        parts = re.split(r"(\r?\n)", note["body"])
        ending = parts[1] if len(parts) > 1 else "\n"
        original = parts[::2]
        if not insert and "\n\t" in note["body"]:
            removed = {row for row, position in affected.items() if position >= len(lines)}
            if removed:
                prepare_removal(original, removed)
        kept = []
        origins = []
        for number, raw in enumerate(original):
            separator = parts[2 * number + 1] if 2 * number + 1 < len(parts) else ending
            if number in affected:
                position = affected[number]
                if insert:
                    raw += separator + separator.join(lines)
                else:
                    if position >= len(lines):
                        continue
                    text = lines[position]
                    raw = _line_marker(raw) + text if text.strip() else text
                    if position == len(locations) - 1 and len(lines) > len(locations):
                        raw += separator + separator.join(lines[len(locations):])
            kept.extend((raw, separator))
            origins.append(number)
            origins.extend([None] * raw.count("\n"))
        body = "".join(kept[:-1])
        if body.strip():
            if body != note["body"] and ("\n\t" in note["body"] or "\n\t" in body):
                parts = re.split(r"(\r?\n)", body)
                rows = parts[::2]
                number_outline(rows, affected)
                parts[::2] = rows
                body = "".join(parts)
            result = with_body(note, body, origins)
            if insert and styles:
                offset = origins.index(None)
                merged = result.setdefault("styles", [])
                merged.extend({**span, "line": offset + span["line"]} for span in styles)
                merged.sort(key=lambda span: span["line"])
            revised.append(result)
    return revised
