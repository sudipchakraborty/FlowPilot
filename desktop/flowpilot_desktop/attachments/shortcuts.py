"""! Convert a multi-file selection to portable document links without opening any files."""

import json
import os
from pathlib import Path

from ..core.document_links import path_key, validate_document_name, validate_document_path
from ..core.errors import WorkspaceError


def selected_links(paths, existing):
    """! Return unique name/path pairs, the duplicate count and any selection errors.

    @param paths Local filenames returned by a multi-select picker or drop.
    @param existing Existing project shortcuts. Stored attachments have independent identities.
    """
    seen = {path_key(link["path"]) for link in existing}
    links, duplicates, errors = [], 0, []
    for selected in paths:
        path = os.path.normpath(selected)
        try:
            key = path_key(path)
            name = validate_document_name(Path(path).name)
        except WorkspaceError as error:
            errors.append(f"{Path(path).name} · {error}")
            continue
        if key in seen:
            duplicates += 1
        else:
            links.append({"name": name, "path": path})
            seen.add(key)
    return links, duplicates, errors


def link_batches(links, *, max_bytes=120 * 1024):
    """! Keep a large Ctrl+A selection within the LAN command size, including JSON escapes."""
    batch, size = [], 0
    for link in links:
        length = len(json.dumps(link, ensure_ascii=True)) + 2
        if length > max_bytes:
            raise WorkspaceError("A shortcut path is too long for this workspace. Choose a shorter path.")
        if size + length > max_bytes:
            yield batch
            batch, size = [], 0
        batch.append(link)
        size += length
    if batch:
        yield batch


def locate_document(path):
    """! Check availability only after a user asks to open the original, on a worker thread."""
    target = Path(validate_document_path(path))
    if not target.is_absolute() or not target.is_file():
        raise WorkspaceError("File unavailable. Check the drive or shared folder, or use Relink if the file moved.")
    return str(target)
