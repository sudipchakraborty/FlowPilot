"""! Private GitHub workspace packages with optimistic concurrency and verified downloads."""

import base64
import hashlib
import json
import os
import re
from collections.abc import Callable
from contextlib import contextmanager
from http.client import HTTPException, HTTPSConnection
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import time
from urllib.parse import quote

from ..core import WorkspaceError


MAX_PACKAGE_BYTES = 100 * 1024 * 1024
MAX_SIGNIN_BYTES = 256 * 1024
_BLOCK = 3 * 256 * 1024  # No intermediate padding when streaming Base64.
_METADATA_LIMIT = 8 * 1024 * 1024
_REPOSITORY = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9._-]{1,100}")
_KEY = re.compile(r"[A-Za-z0-9_-]{1,64}")
_WORKSPACE_FILE = re.compile(rf"workspaces/({_KEY.pattern})\.(flowpilot|signin\.json)")
_REVISION = re.compile(r"[0-9a-f]{40}")


class RemoteError(WorkspaceError):
    """! Actionable sync failure safe to display without server or credential details."""


class RemoteConflict(RemoteError):
    """! Another writer changed the remote file before the conditional update."""


def validate_target(repository: str, key: str) -> None:
    """! Validate a sync destination without network access or credentials.

    @throws ValueError The repository slug or workspace key is invalid.
    """
    if (not isinstance(repository, str) or not _REPOSITORY.fullmatch(repository)
            or repository.endswith(("/.", "/..")) or repository.lower().endswith(".git")):
        raise ValueError("Enter the GitHub repository as owner/name.")
    if not isinstance(key, str) or not _KEY.fullmatch(key):
        raise ValueError("Use 1–64 letters, digits, underscores or hyphens for the workspace key.")


def _check_size(size, signin=False):
    if type(size) is not int or size < 1:
        raise RemoteError("The workspace file size is invalid.")
    if signin and size > MAX_SIGNIN_BYTES:
        raise RemoteError("The workspace sign-in file exceeds the 256 KiB limit.")
    if not signin and size > MAX_PACKAGE_BYTES:
        raise RemoteError("The workspace package exceeds the 100 MiB GitHub sync limit.")


def _revision(value):
    if not isinstance(value, str) or not _REVISION.fullmatch(value):
        raise RemoteError("The GitHub file revision is invalid.")
    return value


def _file_revision(entry, signin):
    """! Validate an individual tree entry before trusting its immutable blob ID."""
    if entry.get("type") != "blob" or entry.get("mode") not in ("100644", "100755"):
        raise RemoteError("The sync destination must be a regular file.")
    _check_size(entry.get("size"), signin)
    return _revision(entry.get("sha"))


def _blob_hash(size):
    # Git identifies a blob by hashing its canonical header and exact contents.
    return hashlib.sha1(b"blob %d\0" % size, usedforsecurity=False)


def _json(response):
    raw = response.read(_METADATA_LIMIT + 1)
    if len(raw) <= _METADATA_LIMIT:
        try:
            result = json.loads(raw)
            if isinstance(result, dict):
                return result
        except (ValueError, RecursionError):
            pass
    raise RemoteError("GitHub returned invalid repository metadata.")


def _upload(prefix, stream, size, digest):
    """! Stream a JSON string without keeping a second, encoded package in memory."""
    yield prefix
    remaining = size
    while remaining:
        length = min(remaining, _BLOCK)
        block = stream.read(length)
        if len(block) != length:
            raise RemoteError("The local workspace package changed during upload.")
        digest.update(block)
        remaining -= length
        yield base64.b64encode(block)
    if stream.read(1):
        raise RemoteError("The local workspace package changed during upload.")
    yield b'"}'


class GitHubRemote:
    """! One private workspace file on the repository's default branch.

    @param repository GitHub owner/name, without URL or .git suffix.
    @param key Stable sharing key identifying workspaces/<key>.flowpilot.
    @param token Provider returning a GitHub credential for the current Windows user.
    @param signin Select the bounded sign-in file associated with this key.
    @note Use serially from a worker thread. Packages are limited to 100 MiB.
    """

    def __init__(self, repository: str, key: str, token: Callable[[], str], *, signin=False):
        try:
            validate_target(repository, key)
        except ValueError as error:
            raise RemoteError(str(error)) from None
        self.repository = repository
        self.key = key
        self._signin = signin
        self.path = f"workspaces/{key}." + ("signin.json" if signin else "flowpilot")
        self._token = token
        self._cached = None
        self._retry_after = 0

    def signins(self):
        """! Address this key's sign-in file without changing the package client or its cache."""
        return GitHubRemote(self.repository, self.key, self._token, signin=True)

    @contextmanager
    def _api(self, *, transfer=False):
        """! Bind the operation to a verified private repo on a single TLS connection."""
        if time() < self._retry_after:
            raise RemoteError("GitHub requested a pause. Sync will retry later.")
        try:
            secret = self._token()
        except (OSError, ValueError, RuntimeError, WorkspaceError):
            secret = None
        if not isinstance(secret, str) or not re.fullmatch(r"[!-~]{1,4096}", secret):
            raise RemoteError("Sign in to GitHub or save a token for this private repository.")
        headers = {"Authorization": f"Bearer {secret}", "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "FlowPilot-Desktop"}
        # http.client uses the OS trust store and does not automatically follow redirects.
        connection = HTTPSConnection("api.github.com", timeout=45 if transfer else 8)

        def request(suffix="", *, extra=None, body=None, allowed=(200,)):
            method = "GET" if body is None else "PUT"
            connection.request(method, f"/repos/{self.repository}{suffix}", body=body,
                               headers={**headers, **(extra or {})})
            response = connection.getresponse()
            if response.status in allowed:
                return response
            if response.status in (403, 429):
                delay = response.getheader("Retry-After") or ""
                reset = response.getheader("X-RateLimit-Reset") or ""
                if response.status == 429 or delay or response.getheader("X-RateLimit-Remaining") == "0":
                    self._retry_after = time() + (int(delay) if delay.isdigit() else 60)
                    if reset.isdigit() and response.getheader("X-RateLimit-Remaining") == "0":
                        self._retry_after = max(self._retry_after, int(reset))
                    raise RemoteError("GitHub requested a pause. Sync will retry later.")
            if method == "PUT" and response.status in (409, 422):
                raise RemoteConflict("GitHub rejected the update. Check for newer remote changes.", status=409)
            if response.status in (401, 403, 404):
                raise RemoteError("Check your private repository name and GitHub Contents permissions.")
            if response.status == 413:
                raise RemoteError("GitHub rejected the package size. Reduce the attached files.")
            if 300 <= response.status < 400:
                raise RemoteError("GitHub redirected the request. Check the repository name.")
            raise RemoteError("The GitHub request failed. Try syncing again later.")

        try:
            repo = _json(request())
            branch = repo.get("default_branch")
            if (repo.get("private") is not True or repo.get("visibility") != "private"
                    or not isinstance(repo.get("full_name"), str)
                    or repo["full_name"].casefold() != self.repository.casefold()):
                raise RemoteError("Sync requires a verified private GitHub repository.")
            if not isinstance(branch, str) or not branch or ".." in branch:
                raise RemoteError("GitHub did not provide a valid default branch.")
            yield request, branch
        except (HTTPException, OSError, ValueError):
            raise RemoteError("Could not transfer the workspace. Check the connection and local storage.") from None
        finally:
            connection.close()

    def _tree(self):
        """! Read just the recognized workspace entries from one complete, verified Git tree."""
        with self._api() as (request, branch):
            conditional = self._cached and self._cached[0] == branch
            response = request(f"/git/trees/{quote(branch, safe='')}?recursive=1",
                               extra={"If-None-Match": self._cached[1]} if conditional else {},
                               allowed=(200, 304, 409))
            if response.status == 304:
                if conditional:
                    return self._cached[2]
                raise RemoteError("GitHub returned invalid repository metadata.")
            data = _json(response)
            self._cached = None
            if response.status == 409:
                if str(data.get("message", "")).lower().rstrip(".") == "git repository is empty":
                    return {}
                raise RemoteError("GitHub could not read the repository's default branch.")
            if data.get("truncated") is not False or not isinstance(data.get("tree"), list):
                raise RemoteError("GitHub returned an incomplete workspace listing.")
            files = {}
            for entry in data["tree"]:
                if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
                    raise RemoteError("GitHub returned invalid file metadata.")
                match = _WORKSPACE_FILE.fullmatch(entry["path"])
                if match:
                    target = (match[1], match[2] == "signin.json")
                    if target in files:
                        raise RemoteError("GitHub returned duplicate workspace entries.")
                    files[target] = entry
            etag = response.getheader("ETag")
            if etag and re.fullmatch(r'(?:W/)?"[!#-~]{1,512}"', etag):
                self._cached = branch, etag, files
            return files

    def head(self) -> str | None:
        """! Return the configured file's revision or None for an absent file or empty repo."""
        entry = self._tree().get((self.key, self._signin))
        return _file_revision(entry, self._signin) if entry is not None else None

    def catalog(self) -> dict[str, tuple[str, str | None]]:
        """! List package and optional sign-in blob IDs together, never orphaned sign-ins.

        @return Workspace keys mapped to (project revision, sign-in revision or None).
        """
        files = self._tree()
        result = {}
        for (key, signin), entry in files.items():
            if not signin:
                companion = files.get((key, True))
                result[key] = (_file_revision(entry, False),
                               _file_revision(companion, True) if companion is not None else None)
        return result

    def fetch(self, revision: str, destination: Path) -> None:
        """! Fetch the exact immutable blob and publish it only after verifying its Git ID."""
        revision = _revision(revision)
        with self._api(transfer=True) as (request, _):
            response = request(f"/git/blobs/{revision}", extra={"Accept": "application/vnd.github.raw+json"})
            if response.length is not None:
                _check_size(response.length, self._signin)
            limit = MAX_SIGNIN_BYTES if self._signin else MAX_PACKAGE_BYTES
            temporary = None
            try:
                with NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
                    temporary = Path(stream.name)
                    size = 0
                    while block := response.read(min(_BLOCK, limit - size + 1)):
                        size += len(block)
                        _check_size(size, self._signin)
                        stream.write(block)
                    _check_size(size, self._signin)
                    digest = _blob_hash(size)
                    stream.seek(0)
                    while block := stream.read(_BLOCK):
                        digest.update(block)
                    if digest.hexdigest() != revision:
                        raise RemoteError("The downloaded package does not match its GitHub revision.")
                    os.fsync(stream.fileno())
                os.replace(temporary, destination)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)

    def push(self, source: Path, expected: str | None) -> str:
        """! Create or conditionally replace one file, returning its verified blob SHA.

        @param source Complete local package, stable for the duration of the request.
        @param expected Existing blob SHA or None to create a new file only.
        @throws RemoteConflict A concurrent change prevented publication.
        """
        metadata = {"message": "Sync FlowPilot workspace sign-ins" if self._signin else "Sync FlowPilot workspace"}
        if expected is not None:
            metadata["sha"] = _revision(expected)
        try:
            stream = source.open("rb")
        except OSError:
            raise RemoteError("Cannot open the local workspace package.") from None
        with stream:
            size = os.fstat(stream.fileno()).st_size
            _check_size(size, self._signin)
            digest = _blob_hash(size)
            with self._api(transfer=True) as (request, branch):
                prefix = json.dumps({**metadata, "branch": branch}).encode()[:-1] + b',"content":"'
                length = len(prefix) + 4 * ((size + 2) // 3) + 2
                self._cached = None
                response = request(f"/contents/{self.path}", body=_upload(prefix, stream, size, digest),
                                   extra={"Content-Type": "application/json", "Content-Length": str(length)},
                                   allowed=(200, 201))
                entry = _json(response).get("content")
                if (not isinstance(entry, dict) or entry.get("path") != self.path
                        or entry.get("sha") != digest.hexdigest()):
                    raise RemoteError("Could not verify the uploaded workspace. Check GitHub before retrying.")
                return entry["sha"]
