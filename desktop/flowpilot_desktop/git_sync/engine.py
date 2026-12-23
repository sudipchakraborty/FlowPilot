"""! Compare a local workspace, its last common version and one private remote file."""

import hashlib
import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from ..core import WorkspaceError
from ..core.json_file import write_json_atomically
from ..core.repository import _acquire_lock, _release_lock
from ..workspace_package import open_workspace_package
from .remote import validate_target
from .snapshot import WorkspaceSnapshot, digest_package


def state_directory(path):
    """! Keep machine-specific preferences outside the workspace and source tree."""
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    name = os.path.normcase(str(Path(path).resolve())).encode()
    return base / "FlowPilot" / "Sync" / hashlib.sha256(name).hexdigest()


@dataclass(frozen=True)
class SyncConfig:
    """! A private repository and a unique portable workspace key shared across devices."""

    repository: str
    key: str
    interval: int = 60
    enabled: bool = True
    share_signins: bool = False

    def __post_init__(self):
        validate_target(self.repository, self.key)
        if type(self.interval) is not int or self.interval not in (10, 60) or type(self.enabled) is not bool:
            raise ValueError("Choose a sync interval of 10 seconds or 1 minute.")
        if type(self.share_signins) is not bool or (self.share_signins and not self.enabled):
            raise ValueError("Turn off sign-in sharing and finish syncing before disabling project sync.")

    def save(self, directory):
        """! Store only non-secret options for the selected workspace on this computer."""
        directory.mkdir(parents=True, exist_ok=True)
        settings = asdict(self)
        if not self.share_signins:
            settings.pop("share_signins")  # Keep ordinary project settings readable on older installations.
        write_json_atomically(directory / "settings.json", settings)

    @classmethod
    def load(cls, directory):
        """! Unconfigured workspaces never contact the data repository."""
        try:
            return cls(**json.loads((directory / "settings.json").read_text(encoding="utf-8")))
        except FileNotFoundError:
            return None


@dataclass(frozen=True)
class Conflict:
    """! Bind a manual decision to exactly the two versions the user reviewed."""

    local: str
    remote: str | None


@dataclass(frozen=True)
class Outcome:
    action: str
    conflict: Conflict | None = None


class SyncEngine:
    """! Sync a complete private package with optimistic writes and a local baseline.

    @param path Workspace JSON file.
    @param config Validated repository configuration.
    @param remote Provider implementing head, fetch and compare-and-swap push.
    @param directory Optional per-device state location for embedded hosts or tests.
    """

    def __init__(self, path, config, remote, directory=None):
        self.snapshot = WorkspaceSnapshot(path)
        self.config = config
        self.remote = remote
        self.directory = directory or state_directory(path)
        target = f"{config.repository.casefold()}/{config.key}"
        self.state = self.directory / (hashlib.sha256(target.encode()).hexdigest() + ".json")

    def _base(self):
        try:
            data = json.loads(self.state.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        if (not isinstance(data, dict) or not isinstance(data.get("digest"), str)
                or not isinstance(data.get("head"), str)):
            raise WorkspaceError("Sync history is unreadable. Check the local sync settings.")
        return data

    def _commit(self, digest, revision, signature, action):
        write_json_atomically(self.state, {"digest": digest, "head": revision, "signature": signature})
        return Outcome(action)

    def run(self, notify=lambda message: None, *, resolution=None, reviewed=None, verify=False,
            before_transfer=None, after_transfer=None, before_upload=None):
        """! Perform one serialized comparison. A failed transfer leaves the previous baseline intact.

        @param notify Background-safe progress callback.
        @param resolution Optional explicit choice of local or remote during conflict resolution.
        @param reviewed Conflict pair accompanying the user's choice.
        @param verify Recompute the content hash even when metadata suggests the file is unchanged.
        @param before_transfer Optional authorization check under the workspace sync lock.
        @param after_transfer Optional publisher called after a successful comparison.
        @param before_upload Optional live write permission check after preparing the package.
        """
        if not self.config.enabled:
            return Outcome("disabled")
        self.directory.mkdir(parents=True, exist_ok=True)
        with (self.directory / "sync.lock").open("a+b") as lock:
            _acquire_lock(lock)
            try:
                with TemporaryDirectory(dir=self.directory, prefix=".transfer-") as temporary:
                    if before_transfer:
                        before_transfer()
                    result = self._compare(Path(temporary), notify, resolution, reviewed, verify, before_upload)
                    if after_transfer and not result.conflict:
                        after_transfer()
                    return result
            finally:
                _release_lock(lock)

    def _compare(self, folder, notify, resolution, reviewed, verify, before_upload):
        notify("Checking remote project…")
        base = self._base()
        head = self.remote.head()
        notify("Checking local project and attachments…")
        stamp = self.snapshot.signature()
        if not verify and not resolution and base.get("signature") == stamp and base["head"] == head:
            return Outcome("current")
        outgoing = folder / "local.flowpilot"
        local = self.snapshot.capture(outgoing)
        if stamp != self.snapshot.signature():
            raise WorkspaceError("Local changes detected. Sync will retry.")
        pair = Conflict(local, head)
        if resolution and reviewed != pair:
            raise WorkspaceError("The project changed again. Check both versions before choosing.")

        if head is not None and (head != base.get("head") or resolution == "remote"):
            notify("Downloading project and attachments…")
            incoming = folder / "remote.flowpilot"
            self.remote.fetch(head, incoming)
            notify("Verifying downloaded project…")
            remote = digest_package(incoming)
            if local == remote:
                return self._commit(local, head, stamp, "current")
            # A brand-new empty device can immediately take the remote project.
            blank = False
            if not base:
                with open_workspace_package(outgoing) as package:
                    blank = not any(package.snapshot[k] for k in ("items", "members", "activity"))
            if resolution == "remote" or (not resolution and (local == base.get("digest") or blank)):
                notify("Applying downloaded project…")
                self.snapshot.apply(incoming, expected_digest=local)
                # Capture again next time. An edit may follow the swap immediately.
                return self._commit(remote, head, None, "downloaded")
            if resolution != "local" and remote != base.get("digest"):
                return Outcome("conflict", pair)
        elif head is None and base and resolution != "local":
            return Outcome("conflict", pair)
        elif head and local == base.get("digest") and not resolution:
            return self._commit(local, head, stamp, "current")

        if before_upload:
            before_upload()
        notify("Uploading project and attachments…")
        uploaded = self.remote.push(outgoing, head)
        # A later local edit remains dirty because we commit the pre-upload stamp.
        return self._commit(local, uploaded, stamp, "uploaded")
