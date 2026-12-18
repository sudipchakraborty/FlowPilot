"""! Portable plain-text checklist markers shared by the editor and storage layer."""

from .errors import WorkspaceError


MAX_COMMENT_UNITS = 4_000
UNCHECKED = "- [ ] "
CHECKED = "- [x] "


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
