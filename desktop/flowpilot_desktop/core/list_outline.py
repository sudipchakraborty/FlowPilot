"""! Portable outlines for indented saved note lines."""

import re

from .errors import WorkspaceError

NUMBER_MARKER = re.compile(r"((?:[0-9]{1,4}\.)+) ")


def split_indent(line: str) -> tuple[int, str]:
    """! Return the nesting depth and content. A leading tab represents one level."""
    content = line.lstrip("\t")
    return len(line) - len(content), content


def _branch_end(lines, start):
    """! Return the first row after a parent and all of its descendants."""
    depth, _ = split_indent(lines[start])
    end = start + 1
    while end < len(lines) and lines[end].strip() and split_indent(lines[end])[0] > depth:
        end += 1
    return end


def prepare_removal(lines, removed):
    """! Promote surviving children and carry the missing ordinal to the next sibling.

    @param lines Mutable rows before deletion, keeping the original row addresses.
    @param removed Indices that the caller will remove after this adjustment.
    """
    missing = []
    ordinal = None
    for i, raw in enumerate(lines):
        depth, text = split_indent(raw)
        while missing and missing[-1] >= depth:
            missing.pop()
        if i in removed:
            if depth == 0 and ordinal is None and (marker := NUMBER_MARKER.match(text)):
                ordinal = marker[1]
            missing.append(depth)
            continue
        depth -= len(missing)
        if depth == 0 and ordinal:
            if marker := NUMBER_MARKER.match(text):
                text = ordinal + " " + text[marker.end():]
            ordinal = None
        lines[i] = "\t" * depth + text


def number_outline(lines, changed=()):
    """! Update affected sibling lists in place, keeping labels on unrelated paragraphs.

    A parent and its next sibling share a counter even if many children lie between
    them. Each child list starts a new counter under the parent's full number.
    """
    stack = []
    groups = []
    parents = set()
    for row, raw in enumerate(lines):
        depth, text = split_indent(raw)
        if not text.strip():
            stack.clear()
            continue
        # A cut or deletion may have removed the previous parent.
        depth = min(depth, len(stack))
        lines[row] = "\t" * depth + text
        group = None
        if depth:
            parents.add(stack[depth - 1][0])
        if marker := NUMBER_MARKER.match(text):
            if depth < len(stack):
                group = stack[depth][1]
            if group is None:
                group = []
                groups.append((stack[depth - 1][0] if depth else None, group))
            group.append((row, marker))
        stack[depth:] = [(row, group)]

    labels = {}
    for parent, group in groups:
        if parent is None and not any(row in parents or row in changed for row, _ in group):
            continue
        first = 1
        if parent is None:
            # Preserve a list starting at e.g. 9 when one of its rows becomes a child.
            first = min((int(m[1][:-1]) for _, m in group if m[1].count(".") == 1), default=1)
        for number, (row, marker) in enumerate(group, first):
            if number > 9999:
                raise WorkspaceError("Numbered list markers can have at most four digits.")
            labels[row] = labels.get(parent, "") + f"{number}."
            depth, text = split_indent(lines[row])
            lines[row] = "\t" * depth + labels[row] + " " + text[marker.end():]


def shifted_rows(lines, selected, *, outdent=False) -> set[int]:
    """! Expand a level change to descendants, or return an empty set for an invalid selection."""
    changed = set()
    for row in sorted(selected):
        if row in changed:
            continue  # Already included with a selected ancestor.
        if not 0 <= row < len(lines) or not lines[row].strip():
            return set()
        depth, _ = split_indent(lines[row])
        if outdent:
            if not depth:
                return set()
        elif not row or not lines[row - 1].strip() or split_indent(lines[row - 1])[0] < depth:
            return set()
        changed.update(range(row, _branch_end(lines, row)))
    return changed


def change_level(body: str, selected, *, outdent=False) -> str | None:
    """! Shift selected branches one level, preserving line endings and relative depths.

    @param body One saved update, with a tab per level and visible list markers.
    @param selected Zero-based line numbers from this update.
    @param outdent Move one level toward the root instead of under the preceding sibling.
    @return Revised body, or None if the selection has no legal parent or level.
    """
    parts = re.split(r"(\r?\n)", body)
    lines = parts[::2]
    changed = shifted_rows(lines, selected, outdent=outdent)
    if not changed:
        return None
    for i in changed:
        lines[i] = lines[i][1:] if outdent else "\t" + lines[i]
    number_outline(lines, changed)
    parts[::2] = lines
    return "".join(parts)


def branch_destination(lines, source, target):
    """! Find the moved parent's final row after removing its original branch."""
    end = _branch_end(lines, source)
    if source <= target < end:
        raise WorkspaceError("Choose a destination outside the selected sublist.")
    return target if target < source else _branch_end(lines, target) - (end - source)


def move_branch(lines, source, target):
    """! Move a row and its descendants as siblings of the drop target."""
    destination = branch_destination(lines, source, target)
    end = _branch_end(lines, source)
    offset = split_indent(lines[target])[0] - split_indent(lines[source])[0]
    branch = []
    for raw in lines[source:end]:
        depth, text = split_indent(raw)
        branch.append("\t" * (depth + offset) + text)
    if offset > 0:
        prepare_removal(lines, range(source, end))
    del lines[source:end]
    lines[destination:destination] = branch
    number_outline(lines, range(min(source, destination), max(end, destination + len(branch))))
