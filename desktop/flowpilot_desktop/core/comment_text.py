"""! Portable plain-text checklist markers shared by the editor and storage layer."""

import re

from .errors import WorkspaceError


MAX_COMMENT_UNITS = 4_000
UNCHECKED = "- [ ] "
CHECKED = "- [x] "


def is_dated_stamp(stamp: str) -> bool:
    """! Identify a chosen calendar date in the shared screen and PDF display format."""
    return re.fullmatch(r"[0-9]{2}\.[0-9]{2}\.[0-9]{4}:", stamp) is not None


def checkbox_state(line: str) -> bool | None:
    """! Return True for a checked item, False for an open item and None for ordinary text."""
    prefix = line[:len(CHECKED)].lower()
    if prefix in (UNCHECKED, CHECKED) and line[len(CHECKED):].strip():
        return prefix == CHECKED
    return None


def set_checkbox(body: str, line: int, checked: bool) -> str:
    """! Change only an existing checkbox marker, preserving all other text and newlines.

    @param body Original stored comment.
    @param line Zero-based line number within that comment.
    @param checked Requested completion state.
    @throws WorkspaceError The request does not target a checkbox or omits its state.
    """
    if type(line) is not int or type(checked) is not bool:
        raise WorkspaceError("Choose a checklist item and its completion state.")
    lines = body.split("\n")
    if not 0 <= line < len(lines) or checkbox_state(lines[line]) is None:
        raise WorkspaceError("This line is not a checklist item.")
    lines[line] = (CHECKED if checked else UNCHECKED) + lines[line][len(CHECKED):]
    return "\n".join(lines)


def reorder_line(body: str, line: int, to_line: int) -> str:
    """! Move a saved line while keeping each LF or CRLF separator in place.

    @param body Stored plain text of a single comment.
    @param line Zero-based source index.
    @param to_line Final zero-based index of the moved line.
    @return The reordered comment with literal list markers and whitespace intact.
    @throws WorkspaceError The indices must identify two distinct nonblank lines.
    """
    parts = re.split(r"(\r?\n)", body)
    lines = parts[::2]  # Captured separators occupy the odd slots.
    for index in (line, to_line):
        if type(index) is not int or not 0 <= index < len(lines) or not lines[index].strip():
            raise WorkspaceError("Choose a non-empty saved comment line.")
    if line == to_line:
        raise WorkspaceError("Choose a different line in this comment.")
    lines.insert(to_line, lines.pop(line))
    parts[::2] = lines
    return "".join(parts)


def take_line(body: str, line: int) -> tuple[str, str]:
    """Return the selected comment row and the remainder, preserving other line endings."""
    lines = body.split("\n")
    if type(line) is not int or not 0 <= line < len(lines) or not lines[line].strip():
        raise WorkspaceError("Choose a non-empty saved comment line.")
    selected = lines.pop(line).removesuffix("\r")
    if line == len(lines) and lines:
        # Removing the last row also removes the CR from its preceding CRLF.
        lines[-1] = lines[-1].removesuffix("\r")
    return selected, "\n".join(lines)
