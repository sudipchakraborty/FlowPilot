"""! Saved note dates, ordering and filtering shared by history views and reports."""

from datetime import datetime

from .comment_text import display_numbering


def note_title(field="comments"):
    """! Use the same project tab name in the desktop, PDF and outgoing email."""
    return "Pending Teask" if field == "pendingTasks" else "Progress Info"


def note_date(comment):
    """! Return the ISO day and display label, using local time for older undated notes."""
    if day := comment.get("noteDate"):
        year, month, number = day.split("-")
        return day, f"{number}.{month}.{year}:"
    stamp = comment["createdAt"]
    try:
        local = datetime.fromisoformat(stamp).astimezone()
        return local.date().isoformat(), local.strftime("%d %b %Y, %H:%M")
    except (OSError, OverflowError, ValueError):
        return stamp[:10], stamp


def note_entries(item, *, selected=None, date_range=None, include_styles=False):
    """! Yield saved note IDs, display labels and original formatted text in history order.

    @param item Work item whose saved comments supply the report.
    @param selected Optional set of (note ID, zero-based line) pairs. An empty set yields nothing.
    @param date_range Optional inclusive pair of ISO calendar days.
    @param include_styles Append the saved style ranges as a fourth tuple element.
        Their line numbers refer to the returned body, including for partial selections.
    """
    comments = item["comments"]
    entries = [(note_date(comment), comment) for comment in reversed(comments)]
    if any("noteDate" in comment for comment in comments):
        # Keep reverse storage order for ordinary histories and same-day ties.
        entries.sort(key=lambda pair: pair[0][0], reverse=True)
    for (day, stamp), comment in entries:
        if date_range is not None and not date_range[0] <= day <= date_range[1]:
            continue
        key, body = comment["id"], display_numbering(comment["body"])
        styles = comment.get("styles", []) if include_styles else []
        if selected is not None:
            # Match the history's LF row addresses, keeping checkbox and list markers intact.
            lines = {i: line.removesuffix("\r") for i, line in enumerate(body.split("\n")) if (key, i) in selected}
            body = "\n".join(lines.values())
            if not body.strip():
                continue
            if styles:
                positions = {old: new for new, old in enumerate(lines)}
                styles = [{**span, "line": positions[span["line"]]} for span in styles if span["line"] in positions]
        if include_styles:
            yield key, stamp, body, styles
        else:
            yield key, stamp, body
