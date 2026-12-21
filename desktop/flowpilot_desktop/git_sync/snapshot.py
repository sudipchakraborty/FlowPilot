"""! Portable sync content and recoverable local workspace replacement."""

import hashlib
import json
import os
import re
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4

from ..attachments.store import AttachmentStore, _check_link, attachment_root
from ..core import JsonWorkspaceRepository, WorkspaceError, validate_snapshot
from ..core.json_file import write_json_atomically
from ..workspace_package import _read_member, export_package, open_workspace_package


def _changed():
    return WorkspaceError("Local work changed during sync. Check for changes again.",
                          code="sync_local_changed", status=409)


def _file_record(item, metadata, content):
    """! Bind attachment bytes, portable metadata and the owning item together."""
    if len(content) != metadata["size"]:
        raise WorkspaceError("A synchronized attachment has the wrong size.", code="invalid_export")
    return item, metadata["id"], metadata, hashlib.sha256(content).hexdigest()


def _digest(snapshot, records):
    # Keep list order within project data. ZIP timestamps, member ordering,
    # per-computer preferences and local optimistic-lock counters can differ.
    data = {"snapshot": {k: v for k, v in snapshot.items() if k != "revision"},
            "files": sorted(records, key=lambda row: row[:2])}
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("ascii")).hexdigest()


@contextmanager
def _package(path):
    with open_workspace_package(Path(path)) as package:
        if package.archive is None:
            raise WorkspaceError("Project sync requires a complete FlowPilot package.", code="invalid_export")
        yield package


def digest_package(path: Path) -> str:
    """! Validate the entire received archive, including attachment CRCs, and hash its logical data."""
    with _package(path) as package:
        records = (_file_record(item, metadata, _read_member(package.archive, f"files/{index}"))
                   for index, (item, metadata) in enumerate(package.files))
        return _digest(package.snapshot, records)


class LocalAttachments(AttachmentStore):
    """! Serialize attachment access with workspace changes.

    @param repository Local JSON repository whose lock also protects project sync.
    """

    def __init__(self, repository: JsonWorkspaceRepository):
        super().__init__(attachment_root(repository.data_path), repository.read)
        self._repository = repository

    def _locked_store(self):
        # The caller holds the repository lock throughout the attachment operation.
        return AttachmentStore(self.root, self._repository._load, max_bytes=self.max_bytes)

    def list(self, item_id):
        """! Keep the workspace and its file tree consistent during enumeration."""
        with self._repository._locked():
            return self._locked_store().list(item_id)

    def download(self, item_id, attachment_id):
        """! Read metadata and content from the same workspace version."""
        with self._repository._locked():
            return self._locked_store().download(item_id, attachment_id)

    def restore(self, item_id, metadata, content):
        """! Includes add(), which creates metadata and delegates to restore()."""
        with self._repository._locked():
            return self._locked_store().restore(item_id, metadata, content)

    def rename(self, item_id, attachment_id, name):
        """! Keep metadata updates serialized with package capture and replacement."""
        with self._repository._locked():
            return self._locked_store().rename(item_id, attachment_id, name)

    def remove(self, item_id, attachment_id):
        """! Recheck item membership under the same lock as retirement."""
        with self._repository._locked():
            self._locked_store().remove(item_id, attachment_id)


class _LiveFiles(AttachmentStore):
    """! Hash only live attachments while the normal package exporter reads them."""

    def __init__(self, root, snapshot):
        super().__init__(root, lambda: snapshot)
        self.records = []
        self.folders = {p.name for p in _check_link(root).iterdir()} if root.exists() else set()

    def list(self, item_id):
        # Sparse workspaces need no disk access per item without files.
        if not self.folders or hashlib.sha256(item_id.encode("utf8", "surrogatepass")).hexdigest() not in self.folders:
            return []
        return super().list(item_id)

    def download(self, item_id, attachment_id):
        metadata, content = super().download(item_id, attachment_id)
        self.records.append(_file_record(item_id, metadata, content))
        return metadata, content


class WorkspaceSnapshot:
    """! Capture the complete project file and apply an approved remote package.

    @param path Existing JSON file in a locally authorized workspace. Account
        stores, notification credentials and other host settings stay outside it.
    """

    def __init__(self, path: Path):
        self.repository = JsonWorkspaceRepository(path, None)
        self.path = self.repository.data_path
        self.root = attachment_root(self.path)
        self.backups = self.path.with_name(self.path.name + ".sync-backups")

    def signature(self) -> str:
        """! Cheap polling hint from file identities, sizes and times. Never used to authorize a download."""
        state = hashlib.sha256()

        def include(path):
            info = _check_link(path).stat()
            state.update(str((info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)).encode("ascii"))

        try:
            include(self.path)
            if _check_link(self.root).exists():
                for bucket in sorted(self.root.iterdir()):
                    if not re.fullmatch(r"[0-9a-f]{64}", bucket.name):
                        continue
                    for folder in sorted(_check_link(bucket).iterdir()):
                        if not re.fullmatch(r"[0-9a-f]{32}", folder.name):
                            continue
                        state.update((bucket.name + folder.name).encode("ascii"))
                        include(_check_link(folder) / "metadata.json")
                        include(folder / "content")
        except FileNotFoundError as error:
            raise _changed() from error
        return state.hexdigest()

    def capture(self, destination: Path) -> str:
        """! Publish a complete .flowpilot archive and return its logical SHA-256 digest.

        @param destination Scratch output outside the active workspace stores.
        """
        destination = Path(destination)
        resolved = destination.resolve()
        if (resolved.suffix.lower() == ".json" or resolved == self.path
                or resolved.is_relative_to(self.root) or resolved.is_relative_to(self.backups)):
            raise WorkspaceError("Choose a separate package destination.")
        with TemporaryDirectory(dir=destination.parent, prefix=".capture-") as folder:
            output = Path(folder) / "outgoing.flowpilot"
            with self.repository._locked():
                before = self.signature()
                snapshot = self.repository._load()
                files = _LiveFiles(self.root, snapshot)
                export_package(output, SimpleNamespace(read=lambda: snapshot, attachments=files), {})
                if self.signature() != before:
                    raise _changed()
            digest = _digest(snapshot, files.records)
            os.replace(output, destination)
        return digest

    def apply(self, package: Path, *, expected_digest: str) -> None:
        """! Validate and stage all incoming data, then replace only an unchanged workspace.

        @param package Downloaded FlowPilot archive. Archive member names never become local paths.
        @param expected_digest Local logical digest approved when the download started.
        @throws WorkspaceError A package, local concurrency check or filesystem operation failed.
        """
        with TemporaryDirectory(dir=self.path.parent, prefix=".incoming-", ignore_cleanup_errors=True) as folder:
            staged = Path(folder) / "workspace.json"
            with _package(package) as incoming:
                incoming.restore_attachments(staged)
                replacement = incoming.snapshot
            with self.repository._locked():
                before = self.signature()
                current = self.repository._load()
                files = _LiveFiles(self.root, current)
                for item in current["items"]:
                    for entry in files.list(item["id"]):
                        files.download(item["id"], entry["id"])
                if _digest(current, files.records) != expected_digest or before != self.signature():
                    raise _changed()
                replacement["revision"] = current["revision"] + 1
                validate_snapshot(replacement)
                self._publish(attachment_root(staged), replacement)

    def _publish(self, staged, replacement):
        """! Keep the complete previous JSON and attachment tree, including retired records."""
        _check_link(self.backups).mkdir(exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        backup = self.backups / f"{stamp}-{uuid4().hex[:8]}" / "workspace.json"
        backup.parent.mkdir()
        copyfile(self.path, backup)
        previous = attachment_root(backup)
        installed = False
        if self.root.exists():
            self.root.rename(previous)
        try:
            if staged.exists():
                staged.rename(self.root)
                installed = True
            write_json_atomically(self.path, replacement)
        except Exception:
            try:
                if installed:
                    self.root.rename(staged)
                if previous.exists():
                    previous.rename(self.root)
            except OSError as error:
                raise WorkspaceError(f"Restore the previous project from {backup.parent} before syncing again.",
                                     code="sync_rollback_failed", status=500) from error
            raise
