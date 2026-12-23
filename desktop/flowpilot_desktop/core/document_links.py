"""! Portable project shortcuts. Validation and edits never access the target filesystem."""

import ntpath
import posixpath
import re

from .errors import WorkspaceError
from .filenames import validate_document_name


DOCUMENT_LINK_ACTIONS = ("addDocumentLinks", "removeDocumentLink", "removeDocumentLinks",
                         "renameDocumentLink", "relinkDocument")
_DRIVE = re.compile(r"[A-Za-z]:/")


def validate_document_path(path: object) -> str:
    """! Accept absolute drive, UNC and POSIX file paths, retaining the supplied spelling.

    @details A workspace can be read on a different machine or without the drive mounted.
    Check syntax only, excluding URI, device and alternate data stream paths.
    """
    if (not isinstance(path, str) or not path or len(path) > 32767
            or len(path.encode("utf-16-le", errors="surrogatepass")) > 65534):
        raise WorkspaceError("Choose a valid absolute file path.")
    value = path.replace("\\", "/")
    if _DRIVE.match(value):
        parts = value[3:].split("/")
    elif path.startswith(("\\\\", "//")):
        parts = value[2:].split("/")
        if len(parts) < 3 or parts[1].casefold() in ("pipe", "mailslot", "ipc$"):
            raise WorkspaceError("Choose a file inside a shared folder.")
        validate_document_name(parts[0])
        validate_document_name(parts[1])
        parts = parts[2:]
    elif path.startswith("/") and "\\" not in path:
        parts = path[1:].split("/")
    else:
        raise WorkspaceError("Choose an absolute local or shared file path.")
    if parts[-1] in ("", ".", ".."):
        raise WorkspaceError("Choose a file inside the folder.")
    for part in parts:
        if part not in ("", ".", ".."):
            validate_document_name(part)
    return path


def _key(path: str) -> str:
    if path.startswith("/") and not path.startswith("//"):
        return posixpath.normpath(path)
    return ntpath.normcase(ntpath.normpath(path))


def path_key(path: str) -> str:
    """! Compare absolute shortcut targets with Windows case folding or POSIX case sensitivity."""
    return _key(validate_document_path(path))


def validate_document_link(record: object) -> dict:
    """! Copy only the two supported string fields, rejecting embedded data and unknown metadata."""
    if not isinstance(record, dict) or record.keys() != {"name", "path"}:
        raise WorkspaceError("Provide a document name and file path for each shortcut.")
    return {"name": validate_document_name(record["name"]), "path": validate_document_path(record["path"])}


def validate_document_links(records: object) -> None:
    """! Validate the persisted shortcut list, including target uniqueness within the item."""
    if not isinstance(records, list):
        raise WorkspaceError("Document shortcuts must be a list.")
    seen = set()
    for record in records:
        key = _key(validate_document_link(record)["path"])
        if key in seen:
            raise WorkspaceError("A file is linked more than once.")
        seen.add(key)


def change_document_links(item: dict, action: dict) -> str:
    """! Edit an item's shortcut metadata and return the activity description or an empty string.

    @param item Validated item from the pending transaction. A converted project keeps its links.
    @param action One of DOCUMENT_LINK_ACTIONS. Bulk removal takes a list of original paths.
    """
    records = item.get("documentLinks", [])
    if item["kind"] != "project" and not records:
        raise WorkspaceError("Choose a project to link documents.")
    by_path = {_key(record["path"]): record for record in records}
    command = action["type"]
    if command == "addDocumentLinks":
        links = action.get("links")
        if not isinstance(links, list) or not links:
            raise WorkspaceError("Choose one or more files to link.")
        for link in links:
            entry = validate_document_link(link)
            by_path.setdefault(_key(entry["path"]), entry)
        added = len(by_path) - len(records)
        if not added:
            return ""
        item["documentLinks"] = list(by_path.values())
        return f"Added {added} document {'shortcut' if added == 1 else 'shortcuts'}."

    if command == "removeDocumentLinks":
        paths = action.get("paths")
        if not isinstance(paths, list) or not paths:
            raise WorkspaceError("Choose one or more shortcuts to remove.")
        # Validate the entire selection before changing metadata. Never access the files.
        keys = {path_key(path) for path in paths}
        if len(keys) != len(paths):
            raise WorkspaceError("A document shortcut was selected more than once.")
        if not keys.issubset(by_path):
            raise WorkspaceError("A selected shortcut was not found. Refresh and try again.",
                                 code="not_found", status=404)
        item["documentLinks"] = [entry for key, entry in by_path.items() if key not in keys]
        return f"Removed {len(keys)} document {'shortcut' if len(keys) == 1 else 'shortcuts'}."

    key = path_key(action.get("path"))
    current = by_path.get(key)
    if current is None:
        raise WorkspaceError("The document shortcut was not found.", code="not_found", status=404)
    if command == "removeDocumentLink":
        records.remove(current)
        return "Removed a document shortcut."
    if command == "renameDocumentLink":
        name = validate_document_name(action.get("name"))
        if name == current["name"]:
            return ""
        current["name"] = name
        return "Renamed a document shortcut."
    if command == "relinkDocument":
        path = validate_document_path(action.get("newPath"))
        if path == current["path"]:
            return ""
        target_key = _key(path)
        if target_key != key and target_key in by_path:
            raise WorkspaceError("This file is already linked to the project.")
        current["path"] = path
        return "Changed a document shortcut's location."
    raise WorkspaceError("Choose a supported document action.")
