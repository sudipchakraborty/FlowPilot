"""Portable, versioned workspace backups for FlowPilot desktop."""

import json
from datetime import UTC, datetime
from math import isfinite
from pathlib import Path
from typing import Any
from uuid import uuid4

from .errors import WorkspaceError
from .json_file import write_json_atomically
from .schema import Snapshot, validate_snapshot


_FORMAT = "flowpilot-desktop-workspace"
_VERSION = 1


def _unique_fields(entries: list[tuple[str, Any]]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for key, value in entries:
        if key in fields:
            raise ValueError(f"Repeated JSON field: {key!r}.")
        fields[key] = value
    return fields


def _finite_float(value: str) -> float:
    number = float(value)
    if not isfinite(number):
        raise ValueError("JSON numbers must be finite.")
    return number


def workspace_document(snapshot: Snapshot, preferences: dict[str, Any]) -> dict:
    """! Build the common JSON payload for exports with or without file attachments."""
    validate_snapshot(snapshot)
    if not isinstance(preferences, dict):
        raise WorkspaceError("Desktop preferences must be a JSON object.")
    return {"format": _FORMAT, "version": _VERSION, "snapshot": snapshot, "preferences": preferences}


def read_workspace_document(stream) -> dict:
    """! Validate a portable document from an open JSON file or archive member."""
    try:
        bundle = json.load(
            stream, object_pairs_hook=_unique_fields, parse_float=_finite_float, parse_constant=_finite_float,
        )
        if not isinstance(bundle, dict) or bundle.get("format") != _FORMAT:
            raise ValueError("Choose a file created with FlowPilot desktop Export.")
        if type(bundle.get("version")) is not int or bundle["version"] != _VERSION:
            raise ValueError("This FlowPilot desktop export version is unsupported.")
        validate_snapshot(bundle.get("snapshot"))
        if not isinstance(bundle.get("preferences"), dict):
            raise ValueError("Desktop preferences must be a JSON object.")
        return bundle
    except (WorkspaceError, ValueError, RecursionError) as error:
        raise WorkspaceError(f"Could not open workspace export. {error}", code="invalid_export") from error


def export_workspace(path: str | Path, snapshot: Snapshot, preferences: dict[str, Any]) -> None:
    """! Write a portable export of one workspace and its desktop settings.

    @param path Destination JSON file in an existing directory.
    @param snapshot Complete workspace data and project configuration.
    @param preferences Portable desktop preferences supplied by the caller.
    @throws WorkspaceError The export is invalid or the destination cannot be written.
    """
    path = Path(path)
    try:
        write_json_atomically(path, workspace_document(snapshot, preferences))
    except (WorkspaceError, TypeError, ValueError, RecursionError) as error:
        raise WorkspaceError(f"Could not write workspace export. {error}", code="invalid_export") from error
    except OSError as error:
        raise WorkspaceError(
            f"Could not save {path.name}. {error.strerror or error}", code="transfer_io_error", status=500,
        ) from error


def read_workspace_export(path: str | Path) -> tuple[Snapshot, dict[str, Any]]:
    """! Read and validate an export before applying any changes to a workspace.

    @param path FlowPilot desktop export file to read.
    @return The workspace snapshot and the portable desktop preferences.
    @throws WorkspaceError The file is inaccessible, malformed, or incompatible.
    """
    path = Path(path)
    try:
        with path.open("r", encoding="utf-8-sig") as stream:
            bundle = read_workspace_document(stream)
    except OSError as error:
        raise WorkspaceError(
            f"Could not read {path.name}. {error.strerror or error}", code="transfer_io_error", status=500,
        ) from error
    return bundle["snapshot"], bundle["preferences"]


def create_workspace_backup(
    workspace_path: str | Path, snapshot: Snapshot, preferences: dict[str, Any],
) -> Path:
    """! Save a uniquely named portable recovery file beside the active workspace.

    @param workspace_path Active workspace file path used to name the recovery file.
    @param snapshot Exact workspace data being replaced.
    @param preferences Portable desktop settings to recover along with the data.
    @return Path to the export that can recover the previous workspace.
    @throws WorkspaceError The recovery file could not be written.
    """
    workspace_path = Path(workspace_path)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    destination = workspace_path.with_name(f"{workspace_path.name}.before-import-{stamp}-{uuid4().hex[:8]}.json")
    export_workspace(destination, snapshot, preferences)
    return destination
