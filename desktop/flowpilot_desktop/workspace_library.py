"""! Discover and provision independent local workspaces without a UI dependency."""

import json
import re
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .collaboration.accounts import Account, AccountStore
from .core import WorkspaceError, validate_snapshot
from .core.json_file import write_json_atomically
from .core.schema import is_bounded_text


def account_file(path: Path) -> Path:
    """! Locate the account store for a local workspace file."""
    return path.with_name(f"{path.name}.collaboration") / "accounts.json"


class WorkspaceLibrary:
    """! Keep an existing workspace and the new workspaces created alongside it.

    @param home Original desktop JSON file, including an explicit launcher destination.
    @param seed Template supplying only the workflow statuses for empty workspaces.
    """

    def __init__(self, home: Path, seed: Path):
        self.home = home.resolve()
        self.seed = seed.resolve()
        self.directory = self.home.with_name(f"{self.home.name}.workspaces")
        self._labels = {}

    def identifier(self, path: Path) -> str:
        """! Return a stable selection independent of the editable display name."""
        return "" if path == self.home else path.parent.name

    def restore(self, identifier: str) -> Path:
        """! Fall back to the original file for a stale or invalid saved choice."""
        if isinstance(identifier, str) and re.fullmatch(r"[0-9a-f]{32}", identifier):
            path = self.directory / identifier / "workspace.json"
            if path.is_file() and account_file(path).is_file() and path.resolve() == path:
                return path
        return self.home

    def _names(self):
        # Read labels without initializing missing files, acquiring sessions or
        # treating user exports, backups and partial creations as workspaces.
        names = {self.home: "Original workspace"}
        for folder in self.directory.glob("*"):
            path = self.restore(folder.name)
            if path != self.home:
                names[path] = folder.name[:8]
        for path in names:
            try:
                info = path.stat()
                stamp = info.st_mtime_ns, info.st_size, info.st_ino
                if path in self._labels and self._labels[path][0] == stamp:
                    names[path] = self._labels[path][1]
                    continue
                with path.open(encoding="utf-8-sig") as stream:
                    name = json.load(stream)["workspace"]["name"]
                if isinstance(name, str) and name.strip():
                    names[path] = name.strip()
                    self._labels[path] = stamp, names[path]
            except (OSError, ValueError, KeyError, TypeError, RecursionError):
                # A broken file must not prevent switching to a healthy workspace.
                continue
        return names

    def choices(self, selected: Path) -> list[tuple[Path, str]]:
        """! List local choices with the selected one first, including after renames."""
        names = self._names()
        counts = Counter(name.casefold() for name in names.values())
        choices = []
        for path, name in names.items():
            if counts[name.casefold()] > 1:
                name += f" ({self.identifier(path)[:8] or 'original'})"
            choices.append((path, name))
        return sorted(choices, key=lambda pair: (pair[0] != selected, pair[1].casefold()))

    def available_name(self, suggestion: str) -> str:
        """! Suggest a distinct, editable import name within the native input limit."""
        names = {name.casefold() for name in self._names().values()}
        suffix = ""
        number = 1
        while True:
            encoded = suggestion.strip().encode("utf-16-le", errors="replace")
            prefix = encoded[:2 * (80 - len(suffix))].decode("utf-16-le", errors="ignore").rstrip()
            if (prefix + suffix).casefold() not in names:
                return prefix + suffix
            suffix = " (copy)" if number == 1 else f" (copy {number})"
            number += 1

    def create(self, name: str, username: str, password: str, email: str = "", *, source=None) -> tuple[Path, Account]:
        """! Publish an empty or imported workspace and its new administrator together.

        @param source Optional open WorkspacePackage supplying a snapshot and live attachments.
        @return Final workspace path and the newly authenticated administrator.
        @throws WorkspaceError Invalid name, credentials, template or imported data.
        """
        name = name.strip()
        if not name or not is_bounded_text(name, 80):
            raise WorkspaceError("Enter a workspace name of up to 80 characters.")
        if any(name.casefold() == other.casefold() for other in self._names().values()):
            raise WorkspaceError("A workspace with this name already exists. Choose a different name.")
        if source is None:
            with self.seed.open(encoding="utf-8-sig") as stream:
                template = json.load(stream)
            validate_snapshot(template)
            snapshot = {
                "version": 1, "revision": 0, "workspace": {"name": name},
                "statuses": template["statuses"], "members": [], "items": [], "activity": [], "nextItemNumber": 1,
            }
        else:
            original = source.snapshot
            snapshot = {**original, "workspace": {**original["workspace"], "name": name}}
        validate_snapshot(snapshot)
        self.directory.mkdir(parents=True, exist_ok=True)
        destination = self.directory / uuid4().hex
        # The staging area and final folder share a filesystem. A failed write
        # cannot leave a visible workspace without its administrator.
        with TemporaryDirectory(dir=self.directory, prefix=".creating-") as temporary:
            staged = Path(temporary) / "new" / "workspace.json"
            account = AccountStore(account_file(staged)).bootstrap(username, password, email)
            write_json_atomically(staged, snapshot)
            if source is not None:
                source.restore_attachments(staged)
            staged.parent.rename(destination)
        return destination / staged.name, account
