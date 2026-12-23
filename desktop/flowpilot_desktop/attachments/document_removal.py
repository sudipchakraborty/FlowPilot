"""! Confirmation and stored-copy removal for a mixed selection of documents."""

from ..core.errors import WorkspaceError


def removal_question(shortcuts: int, copies: int) -> str:
    """! Explain which rows only lose a link and which copies are deleted for everyone."""
    lines = [f"Remove {shortcuts + copies} selected documents?"]
    if shortcuts:
        noun = "shortcut" if shortcuts == 1 else "shortcuts"
        lines.append(f"Remove {shortcuts} {noun}. Original files stay in their folders.")
    if copies:
        noun = "stored copy" if copies == 1 else "stored copies"
        lines.append(f"Delete {copies} {noun} for everyone. This cannot be undone.")
    return "\n\n".join(lines)


def remove_stored_copies(service, item_id, copies):
    """! Recheck each saved identity and stop on the first attachment failure.

    @param service Authorized local or LAN attachment adapter.
    @param item_id Item that owned the selection at confirmation.
    @param copies Stored attachment metadata only. External shortcuts never qualify.
    @return Number removed and an error message, empty on success.
    """
    count = 0
    try:
        current = {r["id"]: r for r in service.list(item_id)}
        if any("path" in r or current.get(r["id"]) != r for r in copies):
            return 0, "Stored copies changed. Review the documents and try again."
        for record in copies:
            service.remove(item_id, record["id"])
            count += 1
    except (OSError, ValueError, WorkspaceError) as error:
        return count, str(error)
    return count, ""
