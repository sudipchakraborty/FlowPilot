"""! Authenticated HTTPS service for one authoritative FlowPilot workspace."""

import base64
import hashlib
import json
import logging
import secrets
import socket
import threading
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Empty, Full, Queue
from socketserver import TCPServer
from time import monotonic

from ..attachments.store import MAX_ATTACHMENT_BYTES
from ..core.errors import RevisionConflict, WorkspaceError
from ..core.schema import is_safe_integer
from .accounts import Account, AccountStore, authorize, credentials_required
from .discovery import DEFAULT_PORT, DISCOVERY_PORT, DiscoveryResponder, local_ipv4_addresses
from .identity import load_identity
from .profile import MAX_AVATAR_TEXT, decode_avatar, encode_avatar
from .workspace import LocalWorkspace


_ACTION_LIMIT = 128 * 1024
_FILE_REQUEST_LIMIT = (MAX_ATTACHMENT_BYTES + 2) // 3 * 4 + _ACTION_LIMIT
_MAX_SESSIONS = 256
_SESSION_SECONDS = 12 * 60 * 60
_RESET_REQUEST = "/password-reset/request"
_RESET_COMPLETE = "/password-reset/complete"
_RESET_ROUTES = {_RESET_REQUEST, _RESET_COMPLETE}
_ATTACHMENT_OPERATIONS = {
    "list": "attachmentList", "add": "attachmentAdd", "download": "attachmentDownload",
    "rename": "attachmentRename", "remove": "attachmentRemove",
}
_LOGGER = logging.getLogger(__name__)


def _public(account: Account, *, include_email=False, include_profile=False) -> dict:
    result = {"username": account.username, "role": account.role}
    if include_email:
        result["email"] = account.email
    if include_profile:
        result.update(displayName=account.display_name, avatarPng=encode_avatar(account.avatar_png))
        if account.is_group_alias:
            result["groupAlias"] = True
        if account.separate_login:
            result["separateLogin"] = True
    return result


class _AttemptLimit:
    """! Limit requests per address or authenticated user within a rolling minute."""

    def __init__(self, operation, code):
        self._message = f"Too many {operation} attempts. Try again in one minute."
        self._code = code
        self._attempts = {}
        self._lock = threading.Lock()

    def check(self, key: str) -> None:
        now = monotonic()
        with self._lock:
            self._attempts = {
                address: attempts for address, attempts in self._attempts.items() if attempts[-1] > now - 60
            }
            if key not in self._attempts and len(self._attempts) >= 512:
                raise WorkspaceError(self._message, code=self._code, status=429)
            attempts = self._attempts.setdefault(key, deque())
            while attempts and attempts[0] <= now - 60:
                attempts.popleft()
            if len(attempts) >= 8:
                raise WorkspaceError(self._message, code=self._code, status=429)
            attempts.append(now)


class _Sessions:
    """! Bound the number and lifetime of active LAN sessions."""

    def __init__(self):
        self._tokens = {}
        self._lock = threading.Lock()

    def add(self, workspace: LocalWorkspace) -> str:
        now = monotonic()
        with self._lock:
            self._tokens = {token: session for token, session in self._tokens.items() if session[0] > now}
            if len(self._tokens) >= _MAX_SESSIONS:
                raise WorkspaceError("Too many active sessions. Sign out from another computer and retry.", code="session_limit", status=503)
            token = secrets.token_urlsafe(32)
            self._tokens[token] = (now + _SESSION_SECONDS, workspace)
            return token

    def get(self, token: str) -> LocalWorkspace:
        with self._lock:
            session = self._tokens.get(token)
            if session is None or session[0] <= monotonic():
                self._tokens.pop(token, None)
                raise credentials_required()
            return session[1]

    def remove(self, token: str) -> None:
        with self._lock:
            self._tokens.pop(token, None)


class _PasswordResetRequests:
    """! Process a bounded queue of recovery requests away from the HTTPS response."""

    def __init__(self, request):
        self._request = request
        self._queue = Queue(maxsize=16)
        self._stopped = threading.Event()
        threading.Thread(target=self._run, name="FlowPilot password recovery", daemon=True).start()

    def submit(self, username, email) -> None:
        try:
            self._queue.put_nowait((username, email))
        except Full as error:
            raise WorkspaceError("Password recovery is busy. Try again shortly.", code="recovery_busy", status=503) from error

    def stop(self) -> None:
        self._stopped.set()

    def _run(self):
        while not self._stopped.is_set():
            try:
                username, email = self._queue.get(timeout=0.25)
            except Empty:
                continue
            if self._stopped.is_set():
                break
            try:
                self._request(username, email)
            except Exception:
                # Do not write recovery addresses, codes, or mail responses to logs.
                _LOGGER.warning("FlowPilot could not process a password recovery email request")


class _WorkspaceHTTPServer(ThreadingHTTPServer):
    # Threaded TLS handshakes prevent a slow peer from blocking the listening socket.
    request_queue_size = 24
    allow_reuse_address = not hasattr(socket, "SO_EXCLUSIVEADDRUSE")

    def __init__(self, port, context, app):
        self.context = context
        self.app = app
        self.slots = threading.BoundedSemaphore(self.request_queue_size)
        self.file_slots = threading.BoundedSemaphore(2)
        super().__init__(("0.0.0.0", port), _RequestHandler)

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            # Reuse on Windows allows a second server to take over an active port.
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        TCPServer.server_bind(self)
        self.server_name = "FlowPilot"
        self.server_port = self.server_address[1]

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            request.settimeout(5)
            with self.context.wrap_socket(request, server_side=True) as encrypted:
                self.finish_request(encrypted, client_address)
        except OSError:
            pass  # Closed clients and rejected TLS connections need no application action.
        except Exception:
            self.handle_error(request, client_address)
        finally:
            self.shutdown_request(request)
            self.slots.release()


class _RequestHandler(BaseHTTPRequestHandler):
    server_version = "FlowPilotLAN/1"
    sys_version = ""

    def log_message(self, *_args):
        # Request logs must never include passwords or authenticated request bodies.
        pass

    def _json(self, status: int, result):
        content = json.dumps(result, ensure_ascii=True, allow_nan=False, separators=(",", ":")).encode("ascii")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(content)

    def _size(self) -> int:
        if self.headers.get_content_type() != "application/json" or self.headers.get("Transfer-Encoding"):
            raise WorkspaceError("Send a JSON request.", code="unsupported_media_type", status=415)
        sizes = self.headers.get_all("Content-Length") or []
        if len(sizes) != 1 or not sizes[0].isascii() or not sizes[0].isdecimal() or len(sizes[0]) > 9:
            raise WorkspaceError("A request size is required.")
        size = int(sizes[0])
        limit = _FILE_REQUEST_LIMIT if self.path == "/attachments/add" else _ACTION_LIMIT
        if self.path in _RESET_ROUTES:
            limit = 4 * 1024
        elif self.path == "/profile/save":
            limit = MAX_AVATAR_TEXT + 16 * 1024
        if size > limit:
            raise WorkspaceError("The request exceeds the file or workspace request limit.", code="payload_too_large", status=413)
        return size

    def _read(self):
        size = self._size()
        self._body_started = True
        try:
            body = json.loads(self.rfile.read(size))
        except (ValueError, RecursionError) as error:
            raise WorkspaceError("Send a valid JSON request.") from error
        if not isinstance(body, dict):
            raise WorkspaceError("Send a JSON request object.")
        return body

    def _discard_unread_body(self):
        if self._body_started:
            return
        try:
            remaining = self._size()
            # Read in small chunks so an unauthorized upload cannot allocate a large buffer.
            # On Windows, closing with an unread request can reset a response in flight.
            while remaining:
                chunk = self.rfile.read(min(remaining, 64 * 1024))
                if not chunk:
                    break
                remaining -= len(chunk)
        except (OSError, WorkspaceError):
            pass

    def do_POST(self):
        """! Dispatch a LAN operation and return JSON."""
        file_slot = False
        self._body_started = False
        try:
            app = self.server.app
            token = self.headers.get("Authorization", "").removeprefix("Bearer ")
            if self.path == "/login":
                result = app._login(self.client_address[0], self._read())
            elif self.path in _RESET_ROUTES:
                result = app._recover(self.client_address[0], self.path, self._read())
            else:
                workspace = app._workspace_for(token)
                # Reject unauthorized large requests before buffering their bodies.
                if self.path.startswith("/attachments/"):
                    operation = _ATTACHMENT_OPERATIONS.get(self.path.split("/")[-1])
                    if operation is not None:
                        authorize(workspace.account.role, operation)
                    if operation in {"attachmentAdd", "attachmentDownload"}:
                        file_slot = self.server.file_slots.acquire(blocking=False)
                        if not file_slot:
                            raise WorkspaceError("The host is transferring other files. Try again shortly.",
                                                 code="attachment_busy", status=503)
                result = app._dispatch(workspace, token, self.path, self._read())
            self._json(200, result)
        except RevisionConflict as error:
            self._json(409, {"error": str(error), "code": error.code,
                             "expectedRevision": error.expected_revision, "currentRevision": error.current_revision})
        except WorkspaceError as error:
            self._discard_unread_body()
            if error.status == 500:
                _LOGGER.warning("FlowPilot LAN storage failure: %s", error)
                self._json(500, {"error": "The FlowPilot host could not process the request.", "code": "host_error"})
            else:
                self._json(error.status, {"error": str(error), "code": error.code})
        except OSError:
            pass
        except Exception:
            _LOGGER.exception("FlowPilot LAN request failed")
            self._json(500, {"error": "The FlowPilot host could not process the request.", "code": "host_error"})
        finally:
            if file_slot:
                self.server.file_slots.release()


class LanWorkspaceHost:
    """! Share one repository over a pinned TLS connection while the host is running.

    @param workspace_repository Authoritative local workspace repository.
    @param accounts Host account database for this workspace.
    @param identity_directory Directory storing the TLS key and certificate.
    @param attachment_service Optional item attachment storage injected by the application.
    @param on_workspace_change Optional callback invoked after a committed workspace action.
    @param password_recovery Optional workspace-specific password recovery service.
    """

    def __init__(self, workspace_repository, accounts: AccountStore, identity_directory: str | Path,
                 attachment_service=None, *, on_workspace_change=None, password_recovery=None):
        self._repository = workspace_repository
        self._accounts = accounts
        self._identity_directory = Path(identity_directory)
        self._attachment_service = attachment_service
        self._on_workspace_change = on_workspace_change
        self._password_recovery = password_recovery
        self._reset_requests = None
        self._server = None
        self._thread = None
        self._discovery = None
        self._sessions = _Sessions()
        self._login_attempts = _AttemptLimit("sign-in", "login_limit")
        self._reset_attempts = _AttemptLimit("password recovery", "recovery_limit")
        self._profile_attempts = _AttemptLimit("profile update", "profile_limit")
        self.fingerprint = ""
        self.discovery_warning = ""

    @property
    def port(self) -> int | None:
        """! Return the current listener port, or None while not hosting."""
        return self._server.server_port if self._server else None

    @property
    def addresses(self) -> tuple[str, ...]:
        """! Return IPv4 addresses for direct connection from another computer."""
        return local_ipv4_addresses()

    @property
    def discovery_port(self) -> int | None:
        """! Return the responder's UDP port while discovery is available."""
        return self._discovery.port if self._discovery else None

    def start(self, port: int = DEFAULT_PORT, discovery_port: int | None = DISCOVERY_PORT) -> None:
        """! Start the sharing service in the background. This requires configured accounts."""
        if self._server is not None:
            return
        if not self._accounts.has_accounts():
            raise WorkspaceError("Create an administrator account before sharing this workspace.")
        if type(port) is not int or not 0 <= port <= 65535:
            raise WorkspaceError("Enter a port between 1 and 65535.")
        if discovery_port is not None and (type(discovery_port) is not int or not 0 <= discovery_port <= 65535):
            raise WorkspaceError("Choose a valid discovery port.")
        identity, fingerprint = load_identity(self._identity_directory)
        try:
            server = _WorkspaceHTTPServer(port, identity, self)
        except OSError as error:
            raise WorkspaceError(f"Could not start the LAN service on port {port}. {error.strerror or error}",
                                 code="host_start_error", status=503) from error
        self._server = server
        if self._password_recovery is not None:
            self._reset_requests = _PasswordResetRequests(self._password_recovery.request)
        self.fingerprint = fingerprint
        self.discovery_warning = ""
        self._thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.2}, name="FlowPilot LAN", daemon=True)
        self._thread.start()
        if discovery_port is not None:
            try:
                self._discovery = DiscoveryResponder(discovery_port, self.port, fingerprint)
            except OSError:
                self.discovery_warning = "LAN discovery could not start. Join using the host IP address and port."

    def stop(self) -> None:
        """! Stop accepting network requests and revoke in-memory sessions."""
        if self._discovery is not None:
            self._discovery.stop()
            self._discovery = None
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._thread.join(timeout=1)
            self._server = None
            self._thread = None
        if self._reset_requests is not None:
            self._reset_requests.stop()
            self._reset_requests = None
        self._sessions = _Sessions()
        self._login_attempts = _AttemptLimit("sign-in", "login_limit")
        self._reset_attempts = _AttemptLimit("password recovery", "recovery_limit")
        self._profile_attempts = _AttemptLimit("profile update", "profile_limit")

    def _login(self, address, payload):
        self._login_attempts.check(address)
        actor = self._accounts.authenticate(payload.get("username"), payload.get("password"))
        # Requests for one token share its session lock and refreshed identity.
        workspace = LocalWorkspace(self._repository, self._accounts, actor, self._attachment_service)
        # A recycled login must not inherit a previous user's tracked folders.
        # Expose a preference identifier only, never the session stamp.
        identity = self._accounts.identity(actor, "").identity
        scope = hashlib.sha256(("document folders\0" + identity).encode()).hexdigest()
        return {"token": self._sessions.add(workspace), "account": _public(actor, include_profile=True),
                "documentScope": scope, "formattedProjectNotes": True}

    def _recover(self, address, route, payload):
        recovery = self._password_recovery
        reset_requests = self._reset_requests
        if recovery is None or reset_requests is None:
            raise WorkspaceError("Password recovery is unavailable on this FlowPilot host.",
                                 code="recovery_unavailable", status=503)
        self._reset_attempts.check(address)
        username, email = payload.get("username"), payload.get("email")
        if route == _RESET_REQUEST:
            recovery.ensure_available()
            reset_requests.submit(username, email)
        else:
            recovery.reset(username, email, payload.get("code"), payload.get("password"))

    def _workspace_for(self, token) -> LocalWorkspace:
        workspace = self._sessions.get(token)
        authorize(workspace.account.role, "read")
        return workspace

    def _dispatch(self, workspace, token, route, payload):
        if route == "/profile":
            return _public(workspace.read_profile(), include_email=True, include_profile=True)
        if route == "/profile/save":
            if payload.keys() - {"displayName", "email", "avatarPng", "currentPassword", "newPassword"}:
                raise WorkspaceError("Unexpected profile field.")
            self._profile_attempts.check(workspace.account.username)
            photo = payload.get("avatarPng")
            account = workspace.save_profile(
                display_name=payload.get("displayName"), email=payload.get("email"),
                avatar_png=None if photo is None else decode_avatar(photo),
                current_password=payload.get("currentPassword", ""), new_password=payload.get("newPassword"),
            )
            return _public(account, include_email=True, include_profile=True)
        if route == "/workspace":
            snapshot = workspace.read()
            return None if snapshot["revision"] == payload.get("since") else snapshot
        if route == "/actions":
            revision = payload.get("expectedRevision")
            if not is_safe_integer(revision):
                raise WorkspaceError("Include the workspace revision you are editing.")
            snapshot = workspace.apply_action(payload.get("action"), revision)
            if self._on_workspace_change is not None:
                try:
                    self._on_workspace_change()
                except Exception:
                    _LOGGER.exception("FlowPilot post-commit callback failed")
            return snapshot
        if route == "/accounts":
            return [_public(account, include_email=True) for account in workspace.list_accounts()]
        if route == "/accounts/save":
            account = workspace.save_account(payload.get("username"), payload.get("role"), payload.get("password"),
                                             email=payload.get("email"))
            return _public(account, include_email=True)
        if route == "/accounts/remove":
            return workspace.remove_account(payload.get("username"))
        if route == "/logout":
            return self._sessions.remove(token)
        if route.startswith("/attachments/"):
            return self._attachments(workspace, route.removeprefix("/attachments/"), payload)
        raise WorkspaceError("The LAN service operation was not found.", code="not_found", status=404)

    @staticmethod
    def _attachments(workspace, operation, payload):
        service = workspace.attachments
        if service is None:
            raise WorkspaceError("The host does not provide attachment storage.", code="not_found", status=404)
        item_id = payload.get("itemId")
        file_id = payload.get("attachmentId")
        if (not isinstance(item_id, str)
                or (operation in {"remove", "download", "rename"} and not isinstance(file_id, str))):
            raise WorkspaceError("A work item and valid attachment reference are required.")
        if operation == "list":
            return service.list(item_id)
        if operation == "add":
            try:
                content = base64.b64decode(payload.get("content"), validate=True)
            except (ValueError, TypeError) as error:
                raise WorkspaceError("The attachment contents are invalid.") from error
            return service.add(item_id, payload.get("name"), content)
        if operation == "download":
            metadata, content = service.download(item_id, file_id)
            return {"attachment": metadata, "content": base64.b64encode(content).decode("ascii")}
        if operation == "rename":
            return service.rename(item_id, file_id, payload.get("name"))
        if operation == "remove":
            return service.remove(item_id, file_id)
        raise WorkspaceError("The attachment operation was not found.", code="not_found", status=404)
