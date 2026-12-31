"""! Check signed FlowPilot releases and stage a verified Windows executable."""

import base64
import hashlib
import json
import os
import re
import time
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import HTTPRedirectHandler, Request, build_opener

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .release import PUBLIC_KEY


_REPOSITORY = "sudipchakraborty/FlowPilot"
_MAX_MANIFEST = 4096
_MAX_EXECUTABLE = 100 * 1024 * 1024


def update_folder() -> Path:
    """! Per-user staging folder. It survives application exit."""
    local = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    return Path(local) / "FlowPilot" / "Updates"


class UpdateError(RuntimeError):
    """! A user-facing update failure. The current installation can still run."""


class _RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise UpdateError("The update server redirected the request. The update was cancelled.")


def _open(ref: str, filename: str, timeout: int):
    """! Read public bytes without credentials. Some networks cannot reach the raw CDN."""
    headers = {"User-Agent": "FlowPilot-Desktop", "Cache-Control": "no-cache",
               "Accept": "application/vnd.github.raw+json", "Accept-Encoding": "identity"}
    opener = build_opener(_RejectRedirects())
    api = f"https://api.github.com/repos/{_REPOSITORY}/contents/{filename}?ref={ref}"
    try:
        response = opener.open(Request(api, headers=headers), timeout=timeout)
    except (OSError, HTTPException):
        address = f"https://raw.githubusercontent.com/{_REPOSITORY}/{ref}/{filename}"
        response = opener.open(Request(address, headers=headers), timeout=timeout)
    if response.status != 200:
        response.close()
        raise UpdateError("The update server did not return a complete file.")
    return response


def _version(text):
    if not isinstance(text, str) or not re.fullmatch(r"(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2}", text):
        raise UpdateError("The desktop version must have three numeric parts.")
    return tuple(map(int, text.split(".")))


@dataclass(frozen=True, slots=True)
class Release:
    """! Only the pinned repository and a signed, immutable commit may supply an EXE."""

    version: str
    size: int
    sha256: str
    commit: str
    signature: str

    def verify(self):
        """! Verify the four signed fields against the public key bundled with this app."""
        _version(self.version)
        if (type(self.size) is not int or not 0 < self.size <= _MAX_EXECUTABLE
                or not isinstance(self.commit, str) or not re.fullmatch("[a-f0-9]{40}", self.commit)
                or not isinstance(self.sha256, str) or not re.fullmatch("[a-f0-9]{64}", self.sha256)
                or not isinstance(self.signature, str)):
            raise UpdateError("The release information is invalid.")
        fields = {"version": self.version, "size": self.size, "sha256": self.sha256, "commit": self.commit}
        content = json.dumps(fields, sort_keys=True, separators=(",", ":")).encode("ascii")
        try:
            key = Ed25519PublicKey.from_public_bytes(base64.b64decode(PUBLIC_KEY, validate=True))
            key.verify(base64.b64decode(self.signature, validate=True), content)
        except (InvalidSignature, ValueError, TypeError) as error:
            raise UpdateError("The publisher signature could not be verified. No update was installed.") from error


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise UpdateError("The release information contains duplicate fields.")
    return fields


def check_update(current: str) -> Release | None:
    """! Return a newer verified release, or None for the same version or a downgrade.

    @param current Installed three-part version, e.g. 0.1.4.
    @throws UpdateError The release metadata could not be fetched or verified.
    """
    installed = _version(current)
    try:
        with _open("desktop-updates", "manifest.json", 8) as response:
            data = response.read(_MAX_MANIFEST + 1)
        if len(data) > _MAX_MANIFEST:
            raise UpdateError("The release information is too large.")
        release = Release(**json.loads(data.decode("utf-8"), object_pairs_hook=_unique_fields))
    except (OSError, HTTPException) as error:
        raise UpdateError("Could not check for updates. Check your internet connection and try again.") from error
    except (TypeError, ValueError, RecursionError) as error:
        raise UpdateError("The update server returned invalid release information.") from error
    release.verify()
    return release if _version(release.version) > installed else None


def download_update(release: Release, folder: Path) -> Path:
    """! Download a signed release into a unique staging file, never over the running app.

    @param release Verified release returned by check_update.
    @param folder Writable staging directory that survives application exit.
    @return Absolute path of the size- and SHA-256-verified Windows executable.
    @throws UpdateError The download could not be verified or saved.
    """
    release.verify()
    digest = hashlib.sha256()
    target = None
    deadline = time.monotonic() + 300
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with _open(release.commit, "FlowPilot.exe", 20) as response, NamedTemporaryFile(
                dir=folder, prefix="FlowPilot-", suffix=".exe", delete=False) as output:
            target = Path(output.name)
            remaining = release.size
            while remaining > 0:
                if time.monotonic() > deadline:
                    raise UpdateError("The update download timed out. Please try again.")
                block = response.read(min(1024 * 1024, remaining))
                if not block:
                    break
                remaining -= len(block)
                digest.update(block)
                output.write(block)
            if remaining or response.read(1) or digest.hexdigest() != release.sha256:
                raise UpdateError("The downloaded update is incomplete or damaged. No update was installed.")
            output.flush()
            os.fsync(output.fileno())
        result, target = target.resolve(), None
        return result
    except (OSError, HTTPException) as error:
        raise UpdateError("Unable to download the update. Check the network and available disk space.") from error
    finally:
        if target:
            target.unlink(missing_ok=True)
