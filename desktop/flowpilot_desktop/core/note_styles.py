"""! Validate and carry plain-text note styling independently of any GUI toolkit."""

from collections import defaultdict
from difflib import SequenceMatcher

from .comment_text import editable_line_text
from .errors import WorkspaceError
from .schema import is_color


_KEYS = {"line", "start", "end", "bold", "italic", "color"}


def validate_styles(body: str, styles: object) -> None:
    """! Require ordered, disjoint ranges within editable text, excluding list markers.

    @param body Saved note text.
    @param styles Array of ranges. Offsets count Unicode characters, with an exclusive end.
    @throws WorkspaceError A range is malformed or does not refer to the supplied text.
    """
    if not isinstance(styles, list) or len(styles) > len(body):
        raise WorkspaceError("Provide text formatting as a list of ranges.")
    lengths = [len(editable_line_text(line)) for line in body.split("\n")]
    previous = (0, 0)
    for span in styles:
        if not isinstance(span, dict) or span.keys() - _KEYS:
            raise WorkspaceError("Choose bold, italic or a text colour for this range.")
        line, start, end = span.get("line"), span.get("start"), span.get("end")
        if (any(type(value) is not int for value in (line, start, end))
                or not 0 <= line < len(lengths) or not 0 <= start < end <= lengths[line]
                or (line, start) < previous):
            raise WorkspaceError("Choose non-overlapping ranges within the saved text in order.")
        if (not span.keys() & {"bold", "italic", "color"}
                or any(key in span and span[key] is not True for key in ("bold", "italic"))
                or "color" in span and not is_color(span["color"])):
            raise WorkspaceError("Select bold, italic or a text colour such as #6d55d1.")
        previous = line, end


def style_runs(line, values):
    """! Coalesce adjacent characters with identical non-default formatting properties."""
    start = 0
    for end in range(1, len(values) + 1):
        if end == len(values) or values[end] != values[start]:
            if values[start]:
                yield {"line": line, "start": start, "end": end, **values[start]}
            start = end


def edited_ranges(original, updated, spans, line):
    """! Yield formatting on unchanged text and edits contained in a single style.

    @param original Original editable text, excluding its list marker.
    @param updated Revised editable text.
    @param spans Validated formatting ranges for this single source row.
    @param line Zero-based output row number.
    """
    if not original or not updated or not spans:
        return
    if original == updated:
        for span in spans:
            yield {**span, "line": line}
        return
    before = [None] * len(original)
    for span in spans:
        fmt = {key: value for key, value in span.items() if key not in ("line", "start", "end")}
        before[span["start"]:span["end"]] = [fmt] * (span["end"] - span["start"])
    # Match common ends before diffing the middle. Long, repetitive rows can
    # otherwise lose all formatting after a single insertion at the beginning.
    prefix = 0
    end_old, end_new = len(original), len(updated)
    while prefix < min(end_old, end_new) and original[prefix] == updated[prefix]:
        prefix += 1
    while end_old > prefix and end_new > prefix and original[end_old - 1] == updated[end_new - 1]:
        end_old -= 1
        end_new -= 1
    after = before[:prefix] + [None] * (end_new - prefix) + before[end_old:]
    middle = SequenceMatcher(None, original[prefix:end_old], updated[prefix:end_new])
    for kind, i, j, a, b in middle.get_opcodes():
        start, end = prefix + i, prefix + j
        new_start, new_end = prefix + a, prefix + b
        if kind == "equal":
            after[new_start:new_end] = before[start:end]
        elif kind == "replace" and all(value == before[start] for value in before[start:end]):
            after[new_start:new_end] = [before[start]] * (new_end - new_start)
        elif kind == "insert":
            # Match a text editor's insertion point, inheriting the preceding character.
            after[new_start:new_end] = [before[max(0, start - 1)]] * (new_end - new_start)
    yield from style_runs(line, after)


def with_body(note: dict, body: str, rows=None) -> dict:
    """! Return a fresh note with styles following its text through a plain edit.

    @param note Original note with optional validated style ranges.
    @param body Revised plain text with any new indentation or list markers.
    @param rows For each new line, the old zero-based row or None for inserted text.
        Omitting this mapping keeps existing lines in order.
    """
    result = {**note, "body": body}
    if not note.get("styles"):
        if "styles" in note:
            result["styles"] = []
        return result
    original = note["body"].split("\n")
    updated = body.split("\n")
    per_line = defaultdict(list)
    for span in note["styles"]:
        per_line[span["line"]].append(span)
    styles = []
    for line, old in enumerate(range(len(updated)) if rows is None else rows):
        if old in per_line:
            styles.extend(edited_ranges(editable_line_text(original[old]), editable_line_text(updated[line]),
                                        per_line[old], line))
    if styles:
        result["styles"] = styles
    else:
        result.pop("styles")
    return result


def with_line_styles(note: dict, line: int, styles: list) -> dict:
    """! Replace only the specified row's formatting after validating its new text.

    @param note Saved note containing the updated body.
    @param line Edited zero-based row.
    @param styles Explicit formatting for that row only. An empty list clears it.
    """
    validate_styles(note["body"], styles)
    if any(span["line"] != line for span in styles):
        raise WorkspaceError("Only the line being edited can be formatted.")
    retained = [span for span in note.get("styles", []) if span["line"] != line]
    retained.extend(span.copy() for span in styles)
    result = note.copy()
    if retained:
        result["styles"] = sorted(retained, key=lambda span: span["line"])
    else:
        result.pop("styles", None)
    return result
