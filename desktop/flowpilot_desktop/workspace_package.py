"""! Transfer a single signed-in workspace and its live files without host credentials."""

import json
import os
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile, ZIP_STORED, ZipFile

from .attachments.store import AttachmentStore, attachment_root, validated_metadata
from .collaboration.accounts import authorize
from .core import WorkspaceError
from .core.transfer import read_workspace_document, read_workspace_export, workspace_document


_MANIFEST = "workspace.json"
_MAX_MANIFEST_BYTES = 128 * 1024 * 1024


def export_package(path: Path, repository, preferences: dict) -> int:
    """! Atomically export the authorized snapshot and accessible item attachments.

    @param path Destination on the local filesystem.
    @param repository Authenticated adapter with read() and an optional attachment service.
    @param preferences Portable display settings for this workspace.
    @return Number of attachments in the package.
    """
    account = getattr(repository, "account", None)
    if account is not None:
        # A workspace with no attachments must still require export permission.
        authorize(account.role, "export")
    snapshot = repository.read()
    document = workspace_document(snapshot, preferences)
    attachments = getattr(repository, "attachments", None)
    records = []
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            with ZipFile(stream, "w") as archive:
                if attachments is not None:
                    for item in snapshot["items"]:
                        item_id = item["id"]
                        for entry in attachments.list(item_id):
                            metadata, content = attachments.download(item_id, entry["id"])
                            record = validated_metadata(metadata)
                            if record["id"] != entry["id"] or record["size"] != len(content):
                                raise WorkspaceError("An attachment changed during export. Please retry.")
                            archive.writestr(f"files/{len(records)}", content)
                            records.append({"itemId": item_id, **record})
                document.update(packageVersion=1, attachments=records)
                manifest = json.dumps(document, allow_nan=False, ensure_ascii=False).encode("utf-8", "backslashreplace")
                if len(manifest) > _MAX_MANIFEST_BYTES:
                    raise WorkspaceError("Workspace metadata exceeds 128 MiB. Choose a JSON export instead.")
                archive.writestr(_MANIFEST, manifest)
            stream.flush()
            os.fsync(stream.fileno())
        # Recheck authentication and the revision after a potentially long file transfer.
        if repository.read()["revision"] != snapshot["revision"]:
            raise WorkspaceError("The workspace changed during export. Please retry.")
        os.replace(temporary, path)
        return len(records)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _invalid_package() -> WorkspaceError:
    return WorkspaceError("Choose a valid FlowPilot workspace package or JSON export.", code="invalid_export")


def _read_member(archive, name):
    try:
        return archive.read(name)
    except (BadZipFile, EOFError, RuntimeError, KeyError) as error:
        raise _invalid_package() from error


@dataclass
class WorkspacePackage:
    """! A validated import source. The archive stays open while the user names the copy."""

    snapshot: dict
    preferences: dict
    files: list[tuple[str, dict]]
    archive: ZipFile | None = None

    def restore_attachments(self, workspace_path: Path) -> None:
        """! Restore files through the normal store in a private staging folder."""
        store = AttachmentStore(attachment_root(workspace_path), lambda: self.snapshot)
        for index, (item_id, metadata) in enumerate(self.files):
            store.restore(item_id, metadata, _read_member(self.archive, f"files/{index}"))


def _read_package(archive: ZipFile) -> WorkspacePackage:
    # Never extract paths or use filenames from the input as filesystem destinations.
    # Only the exact, uncompressed member layout produced by export_package is valid.
    members = archive.infolist()
    names = set(archive.namelist())
    if (len(names) != len(members) or _MANIFEST not in names
            or archive.getinfo(_MANIFEST).file_size > _MAX_MANIFEST_BYTES
            or any(m.compress_type != ZIP_STORED or m.file_size != m.compress_size or m.flag_bits & 1
                   for m in members)):
        raise _invalid_package()
    with archive.open(_MANIFEST) as stream:
        document = read_workspace_document(stream)
    records = document.get("attachments")
    if (type(document.get("packageVersion")) is not int or document["packageVersion"] != 1
            or not isinstance(records, list) or len(records) + 1 != len(names)):
        raise _invalid_package()
    snapshot = document["snapshot"]
    valid_items = {item["id"] for item in snapshot["items"]}
    seen = set()
    files = []
    for index, entry in enumerate(records):
        record = validated_metadata(entry)
        item_id = entry.get("itemId")
        name = f"files/{index}"
        if (not isinstance(item_id, str) or item_id not in valid_items or (item_id, record["id"]) in seen
                or name not in names or archive.getinfo(name).file_size != record["size"]):
            raise _invalid_package()
        seen.add((item_id, record["id"]))
        files.append((item_id, record))
    return WorkspacePackage(snapshot, document["preferences"], files, archive)


@contextmanager
def open_workspace_package(path: Path):
    """! Open a .flowpilot package or a previous JSON export for an independent import."""
    if path.suffix.lower() == ".json":
        snapshot, preferences = read_workspace_export(path)
        yield WorkspacePackage(snapshot, preferences, [])
        return
    try:
        with ZipFile(path) as archive:
            yield _read_package(archive)
    except (BadZipFile, EOFError, NotImplementedError) as error:
        raise _invalid_package() from error
