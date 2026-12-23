"""! Publish workspace sign-ins conditionally from the computer managing the accounts."""

import hashlib
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from ..core import WorkspaceError
from ..core.json_file import write_json_atomically
from .grants import build_directory, empty_directory
from .remote import RemoteConflict


def _valid_digest(value):
    return isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value) is not None


def _history(engine):
    """! Keep the last accepted file revision separate from the project's sync history."""
    path = engine.state.with_suffix(".signins.json")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or ("pending" in data and not _valid_digest(data["pending"])):
            raise ValueError
        if set(data) != {"pending"} and (type(data.get("enabled")) is not bool
                or not isinstance(data.get("head"), str) or not data["head"] or not _valid_digest(data.get("digest"))):
            raise ValueError
        return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError):
        raise WorkspaceError("Cannot read this computer's sign-in sync history. Check the local settings.") from None


def owns_publication(engine) -> bool:
    """! Block retargeting while sign-ins are active or an upload still needs confirmation."""
    prior = _history(engine)
    return "pending" in prior or prior.get("enabled", False)


def _restore(state, prior):
    """! Discard the intent only after a confirmed rejection or an unstarted first upload."""
    if prior:
        write_json_atomically(state, prior)
    else:
        state.unlink(missing_ok=True)


def publish_signins(engine, store, *, enabled):
    """! Publish only the original host's authorized changes, under the project's sync lock.

    @param engine Project sync engine for the authorized repository and key.
    @param store Original workspace account store. Replicas must not call this function.
    @param enabled Whether the administrator opted in to cross-computer sign-in.
    @throws WorkspaceError Local history is unreadable or another host changed the remote file.
    """
    prior = _history(engine)
    pending = prior.pop("pending", None)
    if not enabled and not pending and not prior.get("enabled"):
        return
    try:
        repository, key = engine.config.repository, engine.config.key
        empty = empty_directory(repository, key)
        content = build_directory(store, repository, key) if enabled else empty
        digest = hashlib.sha256(content).hexdigest()
        remote = engine.remote.signins()
        head = remote.head()
        remote_changed = head != prior.get("head")
        if not pending and not remote_changed and digest == prior.get("digest") and enabled == prior.get("enabled"):
            return

        state = engine.state.with_suffix(".signins.json")
        with TemporaryDirectory(dir=state.parent, prefix=".signins-") as temporary:
            file = Path(temporary) / "directory.json"
            if remote_changed:
                # A pending write may have succeeded before the connection or local
                # receipt failed. Verify it before applying any later local change.
                conflict = "Workspace sign-ins changed elsewhere. Sync from the original computer."
                if head is None:
                    raise RemoteConflict(conflict)
                remote.fetch(head, file)
                incoming = file.read_bytes()
                # With no accepted history, an empty directory proves no ownership.
                if (incoming == empty and not prior) or (pending and hashlib.sha256(incoming).hexdigest() != pending):
                    raise RemoteConflict(conflict)
                if not pending and (not enabled or incoming == empty or incoming != content):
                    raise RemoteConflict(conflict)
                prior = {"head": head, "digest": pending or digest, "enabled": incoming != empty}
            if not enabled and not prior:
                return _restore(state, prior)
            if digest != prior.get("digest"):
                file.write_bytes(content)
                write_json_atomically(state, {**prior, "pending": digest})
                try:
                    head = remote.push(file, head)
                except RemoteConflict:
                    _restore(state, prior)
                    raise
        # Retain the empty revision so only its publisher can re-enable it later.
        write_json_atomically(state, {"head": head, "digest": digest, "enabled": enabled})
    except (OSError, ValueError, RecursionError):
        raise WorkspaceError("Could not complete sign-in sync. Check local storage and retry.") from None
