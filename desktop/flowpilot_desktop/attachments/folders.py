"""! Local, per-account folder choices and read-only discovery of document shortcuts."""

import json
import os
import stat
from hashlib import sha256
from pathlib import Path

from ..core.document_links import validate_document_path
from ..core.errors import WorkspaceError
from .shortcuts import selected_links


def folder_path(value):
    """! Check a native absolute folder without contacting a potentially offline drive."""
    if not isinstance(value, str) or not Path(value).is_absolute():
        raise ValueError("Choose an absolute folder path.")
    folder = os.path.normpath(value)
    validate_document_path(os.path.join(folder, "file"))
    return folder


class FolderSettings:
    """! Remember folder choices outside the shared project and portable preferences.

    @param settings Workspace-scoped QSettings, or None for session-only choices.
    @param account_id Account within the selected workspace.
    @details A project's creation time prevents reusing a folder if its ID is recycled.
    Remember previously linked names so removing or relinking a shortcut sticks.
    """

    def __init__(self, settings, account_id):
        self._settings = settings
        self._account = account_id.casefold()
        self._memory = {}

    def _key(self, project):
        identity = json.dumps([self._account, *project]).encode("utf-8")
        return "documentFolders/" + sha256(identity).hexdigest()

    def read(self, project):
        """! Ignore incomplete preferences. A workspace document path never opts into tracking."""
        key = self._key(project)
        try:
            value = (self._memory.get(key, "") if self._settings is None
                     else self._settings.value(key, "", type=str))
            if value:
                data = json.loads(value)
                names = data["known"]
                if isinstance(names, list) and all(isinstance(name, str) for name in names):
                    return folder_path(data["folder"]), set(names)
        except (KeyError, OSError, RecursionError, TypeError, ValueError, WorkspaceError):
            pass
        return "", set()

    def write(self, project, folder, known):
        """! Commit one selection. An empty folder forgets the choice without touching files."""
        key = self._key(project)
        value = json.dumps({"folder": folder, "known": sorted(known)}) if folder else ""
        settings = self._settings
        if settings is None:
            self._memory[key] = value
            return
        previous = settings.value(key)
        if value:
            settings.setValue(key, value)
        else:
            settings.remove(key)
        settings.sync()
        if settings.status() != settings.Status.NoError:
            if previous is None:
                settings.remove(key)
            else:
                settings.setValue(key, previous)
            settings.sync()
            raise OSError("Could not save folder tracking preferences on this device.")


def linked_names(folder, links):
    """! Compare only paths directly inside the chosen folder, using native case rules."""
    directory = os.path.normcase(folder)
    for record in links:
        parent, name = os.path.split(os.path.normcase(os.path.normpath(record["path"])))
        if parent == directory:
            yield name


def discover_files(folder, known, protected_paths=()):
    """! Find new direct children by name, without opening any document or following links.

    @param folder Explicitly selected local or shared directory.
    @param known Snapshot of previously linked names in that directory.
    @param protected_paths Resolved application files and directories to exclude.
    @returns Validated shortcuts and a count of skipped unreadable or invalid names.
    """
    root = Path(folder).resolve(strict=True)
    if root in protected_paths or any(parent in protected_paths for parent in root.parents):
        raise WorkspaceError("Choose a folder outside FlowPilot’s workspace files.")
    choices = []
    skipped = 0
    with os.scandir(folder) as entries:
        for entry in entries:
            name = entry.name
            if (os.path.normcase(name) in known or name.startswith((".", "~$"))
                    or name.casefold() in ("desktop.ini", "thumbs.db")
                    or name.casefold().endswith((".tmp", ".part", ".crdownload"))
                    or root / name in protected_paths):
                continue
            try:
                if not entry.is_file(follow_symlinks=False):
                    continue
                if os.name == "nt":
                    flags = entry.stat(follow_symlinks=False).st_file_attributes
                    if flags & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM | stat.FILE_ATTRIBUTE_REPARSE_POINT):
                        continue
            except FileNotFoundError:
                continue
            except OSError:
                skipped += 1
                continue
            choices.append(entry.path)
    links, _, errors = selected_links(sorted(choices, key=os.path.normcase), [])
    return links, skipped + len(errors)
