"""! Portable plain-text note lines shared by the editor and storage layer."""

import re

from .errors import WorkspaceError
from .list_outline import NUMBER_MARKER, move_branch, number_outline, prepare_removal, split_indent
from .schema import is_bounded_text


MAX_COMMENT_UNITS = 4_000
UNCHECKED = "- [ ] "
CHECKED = "- [x] "
_NUMBERED = re.compile(r"([1-9][0-9]{0,3})\. ")


def is_dated_stamp(stamp: str) -> bool:
    """! Identify a chosen calendar date in the shared screen and PDF display format."""
    return re.fullmatch(r"[0-9]{2}\.[0-9]{2}\.[0-9]{4}:", stamp) is not None


def checkbox_state(line: str) -> bool | None:
    """! Return True for a checked item, False for an open item and None for ordinary text."""
    _, line = split_indent(line)
    prefix = line[:len(CHECKED)].lower()
    if prefix in (UNCHECKED, CHECKED) and line[len(CHECKED):].strip():
        return prefix == CHECKED
    return None


def _line_marker(line: str) -> str:
    """! Keep the exact saved list marker, including the case of a checked box."""
    depth, content = split_indent(line)
    if checkbox_state(content) is not None:
        return line[:depth + len(CHECKED)]
    if content.startswith("- "):
        return line[:depth + 2]
    match = NUMBER_MARKER.match(content)
    return line[:depth + (match.end() if match else 0)]


def editable_line_text(line: str) -> str:
    """! Return the literal text to edit without the list marker or CR from CRLF."""
    return line[len(_line_marker(line)):].removesuffix("\r")


def _saved_line(lines: list[str], line: int) -> str:
    """! Validate a row address shared by edits, reordering and moves."""
    if type(line) is not int or not 0 <= line < len(lines) or not lines[line].strip():
        raise WorkspaceError("Choose a non-empty saved comment line.")
    return lines[line]


def edit_line(body: str, line: int, text: str) -> str:
    """! Replace only the text of one saved line, retaining all other content.

    @param body Stored comment, including its original line separators.
    @param line Zero-based index of the nonblank row.
    @param text Single-line replacement without the original marker.
    @throws WorkspaceError Invalid row, invalid text or oversized resulting comment.
    """
    parts = re.split(r"(\r?\n)", body)
    original = _saved_line(parts[::2], line)
    if not isinstance(text, str) or not text.strip() or text.splitlines() != [text]:
        raise WorkspaceError("Enter one non-empty line of text.")
    parts[line * 2] = _line_marker(original) + text
    updated = "".join(parts)
    if not is_bounded_text(updated, MAX_COMMENT_UNITS):
        raise WorkspaceError(f"The complete comment cannot exceed {MAX_COMMENT_UNITS} characters.")
    return updated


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
    depth, content = split_indent(lines[line])
    lines[line] = "\t" * depth + (CHECKED if checked else UNCHECKED) + content[len(CHECKED):]
    return "\n".join(lines)


def _numbered_lists(lines):
    """! Yield each contiguous decimal list's start row and saved ordinals."""
    numbers = []
    for i, text in enumerate(lines):
        if match := _NUMBERED.match(text):
            numbers.append(int(match[1]))
        elif numbers:
            yield i - len(numbers), numbers
            numbers = []
    if numbers:
        yield len(lines) - len(numbers), numbers


def _number_rows(lines, start, count, first):
    """! Replace only the ordinal, preserving spaces and numbers inside the text."""
    if first + count - 1 > 9999:
        raise WorkspaceError("Numbered list markers can have at most four digits.")
    for index in range(start, start + count):
        number = first + index - start
        lines[index] = f"{number}. " + lines[index].partition(". ")[2]


def display_numbering(body: str) -> str:
    """! Correct old drag results for display without changing stored notes or partial lists."""
    if "1. " not in body or "\n" not in body:
        return body
    parts = re.split(r"(\r?\n)", body)
    lines = parts[::2]
    for start, numbers in _numbered_lists(lines):
        # Only a permutation of 1..N can be identified as a shuffled complete list.
        expected = list(range(1, len(numbers) + 1))
        if numbers != expected and sorted(numbers) == expected:
            _number_rows(lines, start, len(numbers), 1)
    parts[::2] = lines
    return "".join(parts)


def _list_at(lines, row):
    """! Locate the numbered list containing a known numbered row."""
    for start, numbers in _numbered_lists(lines):
        if start <= row < start + len(numbers):
            return start, numbers


def _move_numbered(lines, line, to_line):
    """! Keep ordinals with positions, including when moving between two lists."""
    start, numbers = _list_at(lines, line)
    moved = lines.pop(line)
    if start <= to_line < start + len(numbers):
        lines.insert(to_line, moved)
        _number_rows(lines, start, len(numbers), min(numbers))
        return
    # Close the source gap before insertion can shift the source indices.
    _number_rows(lines, start, len(numbers) - 1, min(numbers))
    lines.insert(to_line, moved)
    start, numbers = _list_at(lines, to_line)
    # The moved ordinal must not determine the starting number of its new list.
    del numbers[to_line - start]
    if numbers:
        _number_rows(lines, start, len(numbers) + 1, min(numbers))


def reorder_line(body: str, line: int, to_line: int) -> str:
    """! Move a saved line while keeping each LF or CRLF separator in place.

    @param body Stored plain text of a single comment.
    @param line Zero-based source index.
    @param to_line Final zero-based index of the moved line.
    @return The reordered comment with updated list numbers and original whitespace.
    @throws WorkspaceError Invalid move or renumbered text exceeding a saved note limit.
    """
    parts = re.split(r"(\r?\n)", body)
    lines = parts[::2]  # Captured separators occupy the odd slots.
    for index in (line, to_line):
        _saved_line(lines, index)
    if line == to_line:
        raise WorkspaceError("Choose a different line in this comment.")
    if "\n\t" in body:
        move_branch(lines, line, to_line)
    elif _NUMBERED.match(lines[line]):
        _move_numbered(lines, line, to_line)
    else:
        lines.insert(to_line, lines.pop(line))
    parts[::2] = lines
    updated = "".join(parts)
    if not is_bounded_text(updated, MAX_COMMENT_UNITS):
        raise WorkspaceError(f"The complete comment cannot exceed {MAX_COMMENT_UNITS} characters.")
    return updated


def take_line(body: str, line: int) -> tuple[str, str]:
    """Return the selected comment row and the remainder, preserving other line endings."""
    lines = body.split("\n")
    selected = _saved_line(lines, line).removesuffix("\r")
    if "\n\t" in body:
        prepare_removal(lines, {line})
        selected = selected.lstrip("\t")
    del lines[line]
    if line == len(lines) and lines:
        # Removing the last row also removes the CR from its preceding CRLF.
        lines[-1] = lines[-1].removesuffix("\r")
    if "\n\t" in body:
        number_outline(lines, {line})
    return selected, "\n".join(lines)
