"""Atomic, revision-checked storage for desktop workspace JSON."""

import errno
import json
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep
from typing import BinaryIO

from .errors import RevisionConflict, WorkspaceError
from .json_file import write_json_atomically
from .schema import Snapshot, is_safe_integer, validate_snapshot


if os.name == "nt":
    import msvcrt
else:
    import fcntl


_LOCK_TIMEOUT_SECONDS = 5
_LOCK_RETRY_SECONDS = 0.025
_LOCK_CONTENTION_ERRORS = {errno.EACCES, errno.EAGAIN, errno.EDEADLK}


def _acquire_lock(stream: BinaryIO) -> None:
    descriptor = stream.fileno()
    deadline = monotonic() + _LOCK_TIMEOUT_SECONDS
    while True:
        try:
            if os.name == "nt":
                stream.seek(0)
                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError as error:
            if error.errno not in _LOCK_CONTENTION_ERRORS:
                raise
            if monotonic() >= deadline:
                raise WorkspaceError(
                    "The workspace file is busy. Try again in a moment.", code="workspace_busy", status=503,
                ) from error
            sleep(_LOCK_RETRY_SECONDS)


def _release_lock(stream: BinaryIO) -> None:
    if os.name == "nt":
        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"{value} is not valid JSON.")


def _read_json(path: Path) -> Snapshot:
    try:
        with path.open("r", encoding="utf-8-sig") as stream:
            snapshot = json.load(stream, parse_constant=_reject_json_constant)
        validate_snapshot(snapshot)
    except (ValueError, WorkspaceError) as error:
        raise WorkspaceError(
            f"Invalid workspace JSON in {path.name}. {error}", code="invalid_snapshot", status=500,
        ) from error
    return snapshot


def _write_json(path: Path, snapshot: Snapshot) -> None:
    try:
        write_json_atomically(path, snapshot)
    except (TypeError, ValueError) as error:
        raise WorkspaceError("Workspace data is not JSON-serializable.", code="invalid_snapshot", status=500) from error


class JsonWorkspaceRepository:
    """! Store one JSON workspace with advisory interprocess locking.

    @param data_path Mutable JSON path owned by the desktop application.
    @param seed_path Read-only initial snapshot, or None to require an existing workspace.
    """

    def __init__(self, data_path: str | Path, seed_path: str | Path | None):
        self.data_path = Path(data_path).resolve()
        self.seed_path = Path(seed_path).resolve() if seed_path is not None else None
        self._lock_path = self.data_path.with_name(f"{self.data_path.name}.lock")
        self._last_read = None  # (file stamp, revision) of the latest validated read.

    @contextmanager
    def _locked(self) -> Iterator[None]:
        try:
            self.data_path.parent.mkdir(parents=True, exist_ok=True)
            # Keep this file at a stable path so all desktop processes lock the same inode.
            with self._lock_path.open("a+b") as stream:
                _acquire_lock(stream)
                try:
                    yield
                finally:
                    _release_lock(stream)
        except OSError as error:
            raise WorkspaceError(
                f"Could not read or save the workspace at {self.data_path}. {error.strerror or error}",
                code="storage_error", status=500,
            ) from error

    def _stamp(self) -> tuple[int, int, int]:
        info = self.data_path.stat()
        return info.st_mtime_ns, info.st_size, info.st_ino

    def _load(self) -> Snapshot:
        try:
            # Stamp first. A replacement during the read can then only cause an extra read.
            stamp = self._stamp()
            snapshot = _read_json(self.data_path)
            self._last_read = stamp, snapshot["revision"]
            return snapshot
        except FileNotFoundError:
            if self.seed_path is None:
                raise WorkspaceError("This workspace file is missing. Choose another workspace.") from None
            snapshot = _read_json(self.seed_path)
            _write_json(self.data_path, snapshot)
            return snapshot

    def read(self) -> Snapshot:
        """! Read the latest committed snapshot, initializing it once if absent.

        @return An independent copy decoded from the saved JSON or seed.
        """
        with self._locked():
            return self._load()

    def read_if_changed(self, revision: int) -> Snapshot | None:
        """! Return None if the supplied revision is current, without decoding an unchanged file."""
        try:
            if self._last_read == (self._stamp(), revision):
                return None
        except OSError:
            # The full read reports a missing or inaccessible file.
            pass
        snapshot = self.read()
        return None if snapshot["revision"] == revision else snapshot

    def transact(self, expected_revision: int, transform: Callable[[Snapshot], Snapshot]) -> Snapshot:
        """! Compare the revision and commit a validated snapshot as one operation.

        @param expected_revision The revision the caller is editing.
        @param transform A function returning the proposed next workspace snapshot.
        @return The committed snapshot with an incremented revision.
        @throws RevisionConflict The expected revision is stale.
        """
        if not is_safe_integer(expected_revision):
            raise WorkspaceError("Include the workspace revision you are editing.")
        with self._locked():
            current = self._load()
            revision = current["revision"]
            if revision != expected_revision:
                raise RevisionConflict(expected_revision, revision)
            updated = transform(current)
            if not isinstance(updated, dict):
                raise WorkspaceError("Expected an updated workspace snapshot.")
            snapshot = {**updated, "revision": revision + 1}
            validate_snapshot(snapshot)
            _write_json(self.data_path, snapshot)
            return snapshot
