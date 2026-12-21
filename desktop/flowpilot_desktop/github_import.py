"""! Convert reviewed GitHub entries to dated, portable FlowPilot comments."""

import json
from datetime import datetime

from .core.comment_text import MAX_COMMENT_UNITS
from .github_comments import GitHubComment, GitHubError, fetch_comments, is_github_id, parse_repository


def fetch_page(repository, source, number, access, token, page):
    """! Resolve credentials only on an explicit fetch, in the background worker."""
    parse_repository(repository)
    if access == "git":
        from .git_sync.credentials import git_login
        token = git_login()
        if not token:
            raise GitHubError("No saved GitHub sign-in was found. Use an access token or choose public access.")
    elif access != "token":
        token = ""
    elif not token:
        raise GitHubError("Enter a GitHub access token.")
    return fetch_comments(repository, source, number=number, token=token, page=page)


def last_repository(comments):
    """! Suggest only a repository that was previously imported into this item."""
    for comment in reversed(comments):
        source = comment.get("sourceId")
        if is_github_id(source):
            return source.split(":")[1]
    return ""


def _parts(text, limit):
    """! Split at paragraph or word boundaries where possible, respecting Qt's UTF-16 limit."""
    if limit < 2:
        raise GitHubError("The GitHub author or source link is too long to include in a note.")
    while text:
        prefix = text[:limit].encode("utf-16-le")[:limit * 2].decode("utf-16-le", errors="ignore")
        length = len(prefix)
        if length < len(text):
            split = prefix.rfind("\n")
            if split < length // 2:
                split = prefix.rfind(" ")
            if split >= length // 2:
                length = split + 1
        # Preserve source indentation, including code blocks split across notes.
        yield text[:length]
        text = text[length:]


def dated_notes(entry: GitHubComment):
    """! Return the notes in display order. Every part keeps its author, day and permalink."""
    day = datetime.fromisoformat(entry.created_at).astimezone().date().isoformat()
    header = f"GitHub · {entry.author[:120]}"
    overhead = len((header + "\n\n" + entry.url).encode("utf-16-le")) // 2
    parts = list(_parts(entry.text.strip(), MAX_COMMENT_UNITS - overhead - 20))
    for index, part in enumerate(parts, 1):
        label = f" · {index}/{len(parts)}" if len(parts) > 1 else ""
        yield {
            "sourceId": entry.id if index == 1 else f"{entry.id}:part:{index}",
            "body": f"{header}{label}\n{part}\n{entry.url}",
            "noteDate": day,
        }


def import_action(item_id, selected):
    """! Build a single portable write with no login details or network responses."""
    # The history displays same-day records in reverse insertion order.
    comments = []
    for entry in sorted(selected, key=lambda row: row.created_at):
        comments.extend(reversed(list(dated_notes(entry))))
    action = {"type": "importComments", "id": item_id, "comments": comments}
    # Leave room for the revision and protocol envelope on the 128 KiB LAN command route.
    if len(comments) > 120 or len(json.dumps(action, ensure_ascii=True)) > 124 * 1024:
        raise GitHubError("The selection is too large to add at once. Choose fewer or shorter comments.")
    return action
