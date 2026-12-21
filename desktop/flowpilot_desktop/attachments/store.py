"""! @file Workspace-local attachment storage independent of Qt and LAN transport."""

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from ..core.errors import WorkspaceError
from ..core.filenames import validate_document_name as validate_attachment_name
from ..core.json_file import write_json_atomically


MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024
_ATTACHMENT_ID = re.compile(r"[0-9a-f]{32}")
_RECORD_FILE = "metadata.json"
_CONTENT_FILE = "content"


def attachment_root(workspace_path: Path | str) -> Path:
    """! Return the local attachment directory associated with a workspace file."""
    workspace = Path(workspace_path).expanduser().resolve()
    return workspace.with_name(f"{workspace.name}.attachments")


def validated_metadata(record: object, max_bytes: int = MAX_ATTACHMENT_BYTES) -> dict:
    """! Accept only portable attachment fields, including a safe record directory ID."""
    if (not isinstance(record, dict) or not isinstance(record.get("id"), str)
            or not _ATTACHMENT_ID.fullmatch(record["id"]) or type(record.get("size")) is not int
            or not 0 <= record["size"] <= max_bytes):
        raise WorkspaceError("Invalid attachment identifier or size.")
    validate_attachment_name(record.get("name"))
    try:
        created = datetime.fromisoformat(record.get("createdAt", ""))
        if created.utcoffset() != timezone.utc.utcoffset(None):
            raise ValueError
    except (ValueError, TypeError) as error:
        raise WorkspaceError("Invalid attachment timestamp.") from error
    return {key: record[key] for key in ("id", "size", "name", "createdAt")}


def _missing(label: str) -> WorkspaceError:
    return WorkspaceError(f"{label} was not found.", code="not_found", status=404)


def _storage_error() -> WorkspaceError:
    return WorkspaceError(
        "Could not read or save the attachment in this workspace.",
        code="attachment_storage_error", status=500,
    )


def _check_link(path: Path) -> Path:
    if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
        raise _storage_error()
    return path


def _cleanup(directory: Path) -> None:
    try:
        (directory / _RECORD_FILE).unlink(missing_ok=True)
        (directory / _CONTENT_FILE).unlink(missing_ok=True)
        directory.rmdir()
    except OSError:
        # An interrupted cleanup leaves a hidden staging directory outside the index.
        pass


class AttachmentStore:
    """! Store portable metadata and immutable file bytes under a stable item directory.

    @param root Directory beside the owning workspace JSON.
    @param read_workspace Callable supplying the latest snapshot for item checks.
    @param max_bytes Accepted size for a single attachment.
    @details The host must authenticate and authorize requests before calling this
    service. Deleted item IDs are inaccessible while absent from the workspace.
    Their folders remain available if a backup restores the corresponding IDs.
    """

    def __init__(
        self,
        root: Path | str,
        read_workspace: Callable[[], dict],
        *,
        max_bytes: int = MAX_ATTACHMENT_BYTES,
    ):
        path = Path(root).expanduser()
        self.root = path.parent.resolve() / path.name
        self._read_workspace = read_workspace
        self.max_bytes = max_bytes

    def _item_directory(self, item_id: str) -> Path:
        if not isinstance(item_id, str) or not item_id.strip():
            raise WorkspaceError("Select an item first.")
        if not any(item["id"] == item_id for item in self._read_workspace()["items"]):
            raise _missing("The work item")
        # The digest preserves legacy IDs with separators without using them as paths.
        digest = hashlib.sha256(item_id.encode("utf-8", errors="surrogatepass")).hexdigest()
        return _check_link(_check_link(self.root) / digest)

    def _record_directory(self, item_id: str, attachment_id: str) -> Path:
        if not isinstance(attachment_id, str) or not _ATTACHMENT_ID.fullmatch(attachment_id):
            raise WorkspaceError("Choose a valid attachment.")
        return _check_link(self._item_directory(item_id) / attachment_id)

    def _read_record(self, directory: Path) -> dict:
        try:
            with _check_link(directory / _RECORD_FILE).open(encoding="utf-8") as stream:
                metadata = json.loads(stream.read(8193))
            metadata = validated_metadata(metadata, self.max_bytes)
            if metadata["id"] != directory.name:
                raise ValueError("Invalid attachment metadata")
        except FileNotFoundError:
            raise
        except (OSError, ValueError, TypeError, WorkspaceError) as error:
            raise _storage_error() from error
        return metadata

    def list(self, item_id: str) -> list[dict]:
        """! List attachments for an existing item, with newest additions first."""
        try:
            directory = self._item_directory(item_id)
            paths = list(directory.iterdir())
        except FileNotFoundError:
            return []
        except OSError as error:
            raise _storage_error() from error
        records = []
        for path in paths:
            if not _ATTACHMENT_ID.fullmatch(path.name):
                continue
            try:
                records.append(self._read_record(_check_link(path)))
            except FileNotFoundError:
                # A parallel remove may retire the attachment after directory listing.
                continue
        return sorted(records, reverse=True, key=lambda record: (record["createdAt"], record["id"]))

    def add(self, item_id: str, name: str, content: bytes) -> dict:
        """! Publish one complete attachment and return its display metadata."""
        validate_attachment_name(name)
        if not isinstance(content, bytes):
            raise WorkspaceError("Send the attachment as file bytes.")
        if len(content) > self.max_bytes:
            raise WorkspaceError(
                f"An attachment can contain up to {self.max_bytes:,} bytes.",
                code="attachment_too_large", status=413,
            )
        metadata = {
            "id": uuid4().hex, "name": name, "size": len(content),
            "createdAt": datetime.now(timezone.utc).isoformat(),
        }
        return self.restore(item_id, metadata, content)

    def restore(self, item_id: str, metadata: dict, content: bytes) -> dict:
        """! Restore a record, keeping its ID and UTC timestamp during import."""
        metadata = validated_metadata(metadata, self.max_bytes)
        if not isinstance(content, bytes) or len(content) != metadata["size"]:
            raise WorkspaceError("The attachment content does not match its declared size.")
        staging = None
        try:
            directory = self._item_directory(item_id)
            directory.mkdir(parents=True, exist_ok=True)
            staging = Path(tempfile.mkdtemp(prefix=".upload-", dir=directory))
            with (staging / _CONTENT_FILE).open("xb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            write_json_atomically(staging / _RECORD_FILE, metadata)
            staging.rename(directory / metadata["id"])
        except OSError as error:
            raise _storage_error() from error
        finally:
            if staging is not None:
                _cleanup(staging)
        return metadata

    def download(self, item_id: str, attachment_id: str) -> tuple[dict, bytes]:
        """! Return the metadata and verified byte count of an attachment."""
        try:
            directory = self._record_directory(item_id, attachment_id)
            metadata = self._read_record(directory)
            with _check_link(directory / _CONTENT_FILE).open("rb") as stream:
                content = stream.read(metadata["size"] + 1)
        except FileNotFoundError as error:
            raise _missing("The attachment") from error
        except OSError as error:
            raise _storage_error() from error
        if len(content) != metadata["size"]:
            raise _storage_error()
        return metadata, content

    def rename(self, item_id: str, attachment_id: str, name: str) -> dict:
        """! Atomically replace only the display name of an existing item attachment.

        @param name Complete filename including any extension. It never becomes a storage path.
        @return Updated metadata with the original ID, size and creation time.
        """
        validate_attachment_name(name)
        try:
            directory = self._record_directory(item_id, attachment_id)
            metadata = self._read_record(directory)
            if metadata["name"] != name:
                metadata["name"] = name
                write_json_atomically(directory / _RECORD_FILE, metadata)
        except FileNotFoundError as error:
            raise _missing("The attachment") from error
        except OSError as error:
            raise _storage_error() from error
        return metadata

    def remove(self, item_id: str, attachment_id: str) -> None:
        """! Retire an attachment atomically, then reclaim its known files."""
        try:
            directory = self._record_directory(item_id, attachment_id)
            retired = directory.with_name(f".removed-{uuid4().hex}")
            directory.rename(retired)
        except FileNotFoundError as error:
            raise _missing("The attachment") from error
        except OSError as error:
            raise _storage_error() from error
        _cleanup(retired)
