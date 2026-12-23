"""! Offline desktop client for a FlowPilot workspace shared on the LAN."""

import base64
import hashlib
import hmac
import json
import re
import ssl
from http.client import HTTPException, HTTPSConnection

from ..attachments.store import MAX_ATTACHMENT_BYTES
from ..core.errors import RevisionConflict, WorkspaceError
from ..core.schema import validate_snapshot
from .accounts import Account, SESSION_ROLES
from .profile import decode_avatar, display_name_text, encode_avatar


_FINGERPRINT = re.compile(r"[0-9a-f]{64}")
_HOST = re.compile(r"[0-9A-Za-z][0-9A-Za-z.-]{0,252}")
_RESPONSE_LIMIT = 128 * 1024 * 1024


def _protocol_error() -> WorkspaceError:
    return WorkspaceError("The FlowPilot host returned an invalid response.", code="invalid_host_response", status=502)


def _needs_formatted_notes(action):
    """! Older hosts silently interpret pending tasks as plain progress comments."""
    if not isinstance(action, dict):
        return False
    if action.get("noteField", "comments") != "comments" or "styles" in action or "lineStyles" in action:
        return True
    if action.get("type") == "changeComments" and isinstance(action.get("changes"), list):
        return any(isinstance(change, dict) and isinstance(change.get(field), dict) and "styles" in change[field]
                   for change in action["changes"] for field in ("before", "after"))
    if action.get("type") == "importComments" and isinstance(action.get("comments"), list):
        return any(isinstance(note, dict) and "styles" in note for note in action["comments"])
    return False


def normalize_fingerprint(fingerprint: str) -> str:
    """! Return the canonical SHA-256 pin used for verification and credential lookup."""
    pin = re.sub(r"[\s:]", "", fingerprint.lower()) if isinstance(fingerprint, str) else ""
    if not _FINGERPRINT.fullmatch(pin):
        raise WorkspaceError("Enter the host's 64-character SHA-256 fingerprint.")
    return pin


def _account_from_json(data) -> Account:
    if not isinstance(data, dict) or not isinstance(data.get("username"), str) or data.get("role") not in SESSION_ROLES:
        raise _protocol_error()
    email = data.get("email", "")
    alias = data.get("groupAlias", False)
    separate = data.get("separateLogin", False)
    if not isinstance(email, str) or type(alias) is not bool or type(separate) is not bool:
        raise _protocol_error()
    try:
        name = display_name_text(data.get("displayName", ""))
        avatar = decode_avatar(data.get("avatarPng", ""))
    except WorkspaceError as error:
        raise _protocol_error() from error
    return Account(data["username"], data["role"], email=email, display_name=name, avatar_png=avatar,
                   is_group_alias=alias, separate_login=separate)


class _PinnedTransport:
    """! Compare the host's expected fingerprint before sending credentials or workspace data."""

    def __init__(self, host: str, port: int, fingerprint: str, timeout: float):
        if not isinstance(host, str) or not _HOST.fullmatch(host.strip()):
            raise WorkspaceError("Enter the host's IPv4 address or computer name.")
        if type(port) is not int or not 0 < port <= 65535:
            raise WorkspaceError("Enter a port between 1 and 65535.")
        self.host = host.strip()
        self.port = port
        self.fingerprint = normalize_fingerprint(fingerprint)
        self.timeout = timeout
        self._context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self._context.minimum_version = ssl.TLSVersion.TLSv1_2
        self._context.check_hostname = False
        self._context.verify_mode = ssl.CERT_NONE  # Certificate trust is checked by pin immediately after handshake.

    def request(self, path: str, payload: dict, token: str | None = None, *, timeout=None):
        try:
            body = json.dumps(payload, allow_nan=False, ensure_ascii=True, separators=(",", ":")).encode("ascii")
        except (ValueError, TypeError, RecursionError) as error:
            raise WorkspaceError("The request could not be converted to JSON.") from error

        connection = HTTPSConnection(self.host, self.port, timeout=timeout or self.timeout, context=self._context)
        try:
            connection.connect()
            present = hashlib.sha256(connection.sock.getpeercert(binary_form=True)).hexdigest()
            if not hmac.compare_digest(present, self.fingerprint):
                raise WorkspaceError("The host's TLS fingerprint does not match. Verify the fingerprint on the host computer.",
                                     code="fingerprint_mismatch", status=403)
            headers = {"Content-Type": "application/json", "Accept": "application/json", "Connection": "close"}
            if token is not None:
                headers["Authorization"] = f"Bearer {token}"
            connection.request("POST", path, body=body, headers=headers)
            response = connection.getresponse()
            if response.headers.get_content_type() != "application/json" or response.length is None or response.length > _RESPONSE_LIMIT:
                raise _protocol_error()
            result = json.loads(response.read())
            if response.status == 200:
                return result
            if not isinstance(result, dict) or not isinstance(result.get("error"), str) or not isinstance(result.get("code"), str):
                raise _protocol_error()
            if response.status == 409 and result["code"] == "revision_conflict":
                raise RevisionConflict(result["expectedRevision"], result["currentRevision"])
            raise WorkspaceError(result["error"], code=result["code"], status=response.status)
        except (OSError, HTTPException) as error:
            raise WorkspaceError(f"Could not reach the FlowPilot host at {self.host}:{self.port}.",
                                 code="host_unavailable", status=503) from error
        except (ValueError, KeyError, RecursionError) as error:
            raise _protocol_error() from error
        finally:
            connection.close()


class RemoteWorkspace:
    """! Read and update a host workspace without changing the local workspace file."""

    is_remote = True

    def __init__(self, transport: _PinnedTransport, account: Account, token: str):
        self._transport = transport
        self._token = token
        self._formatted_notes = False
        self.account = account
        self.host = transport.host
        self.port = transport.port
        self.fingerprint = transport.fingerprint
        self.attachments = _RemoteAttachments(self)

    @classmethod
    def connect(cls, host: str, port: int, fingerprint: str, username: str, password: str, *, timeout: float = 4.0):
        """! Sign in using the verified host fingerprint and return an authenticated client.

        @details Passwords are used once and are never retained by the client.
        """
        transport = _PinnedTransport(host, port, fingerprint, timeout)
        response = transport.request("/login", {"username": username, "password": password})
        if not isinstance(response, dict) or not isinstance(response.get("token"), str) or not response["token"]:
            raise _protocol_error()
        session = cls(transport, _account_from_json(response.get("account")), response["token"])
        session._formatted_notes = response.get("formattedProjectNotes") is True
        scope = response.get("documentScope")
        # Older hosts cannot distinguish a recreated account. Limit tracking
        # preferences to this session until the host supports stable identities.
        session.document_scope = scope if isinstance(scope, str) and re.fullmatch(r"[a-f0-9]{64}", scope) else None
        return session

    def _request(self, path, payload=None, *, timeout=None):
        return self._transport.request(path, payload if payload is not None else {}, self._token, timeout=timeout)

    def _profile_request(self, route, payload=None):
        updated = _account_from_json(self._request(route, payload))
        if updated.username != self.account.username or updated.role != self.account.role:
            raise _protocol_error()
        self.account = updated
        return updated

    def read_profile(self) -> Account:
        """! Fetch this session's private profile, including its recovery mailbox."""
        return self._profile_request("/profile")

    def save_profile(self, *, display_name: str | None = None, email: str | None = None,
                     avatar_png: bytes | None = None, current_password: str = "",
                     new_password: str | None = None) -> Account:
        """! Apply personal settings on the verified host without sending a target username.

        @see AccountStore.save_profile for optional fields and password requirements.
        """
        return self._profile_request("/profile/save", {
            "displayName": display_name, "email": email,
            "avatarPng": None if avatar_png is None else encode_avatar(avatar_png),
            "currentPassword": current_password, "newPassword": new_password,
        })

    @staticmethod
    def request_password_reset(host: str, port: int, fingerprint: str, username: str, email: str):
        """! Request an emailed recovery code from the verified LAN host."""
        transport = _PinnedTransport(host, port, fingerprint, 8.0)
        transport.request("/password-reset/request", {"username": username, "email": email})

    @staticmethod
    def reset_password(host: str, port: int, fingerprint: str, username: str, email: str,
                       code: str, password: str):
        """! Exchange an emailed single-use code for a password change on the verified host."""
        transport = _PinnedTransport(host, port, fingerprint, 8.0)
        transport.request("/password-reset/complete", {
            "username": username, "email": email, "code": code, "password": password,
        })

    def read(self):
        """! Read and validate the latest snapshot from the host."""
        snapshot = self._request("/workspace")
        validate_snapshot(snapshot)
        return snapshot

    def read_if_changed(self, revision: int):
        """! Return None if the supplied committed revision still matches the host."""
        snapshot = self._request("/workspace", {"since": revision})
        if snapshot is not None:
            validate_snapshot(snapshot)
        return snapshot

    def apply_action(self, action: dict, expected_revision: int):
        """! Submit an operation for host-side authorization and concurrency control."""
        if not self._formatted_notes and _needs_formatted_notes(action):
            raise WorkspaceError("Update FlowPilot on the host and reconnect to save formatted notes or pending tasks.")
        snapshot = self._request("/actions", {"action": action, "expectedRevision": expected_revision})
        validate_snapshot(snapshot)
        return snapshot

    def transact(self, _expected_revision, _transform):
        """! Direct workspace replacement is available only on the local host."""
        raise WorkspaceError("Import the workspace on the host computer.", code="host_only", status=403)

    def list_accounts(self):
        """! Retrieve account names and roles as a workspace administrator."""
        response = self._request("/accounts")
        if not isinstance(response, list):
            raise _protocol_error()
        return [_account_from_json(account) for account in response]

    def save_account(self, username: str, role: str, password: str | None = None, *, email: str | None = None):
        """! Create or update an account as a workspace administrator."""
        response = self._request("/accounts/save", {
            "username": username, "role": role, "password": password, "email": email,
        })
        return _account_from_json(response)

    def remove_account(self, username: str):
        """! Revoke a workspace account as an administrator."""
        self._request("/accounts/remove", {"username": username})

    def close(self):
        """! Sign out of this network session when the host is available."""
        try:
            self._request("/logout")
        except WorkspaceError:
            pass
        finally:
            self._token = ""


class _RemoteAttachments:
    """! Read or manage attachments stored by the authoritative LAN computer."""

    root = None
    max_bytes = MAX_ATTACHMENT_BYTES

    def __init__(self, workspace: RemoteWorkspace):
        self._workspace = workspace

    def list(self, item_id):
        return self._workspace._request("/attachments/list", {"itemId": item_id})

    def add(self, item_id, name, content):
        if len(content) > self.max_bytes:
            raise WorkspaceError("Attachments may be up to 25 MiB.", code="payload_too_large", status=413)
        return self._workspace._request("/attachments/add", {
            "itemId": item_id, "name": name, "content": base64.b64encode(content).decode("ascii"),
        }, timeout=20)

    def download(self, item_id, attachment_id):
        result = self._workspace._request("/attachments/download", {"itemId": item_id, "attachmentId": attachment_id}, timeout=20)
        try:
            return result["attachment"], base64.b64decode(result["content"], validate=True)
        except (KeyError, TypeError, ValueError) as error:
            raise _protocol_error() from error

    def rename(self, item_id, attachment_id, name):
        """! Rename on the host and return its updated metadata without transferring file bytes."""
        return self._workspace._request("/attachments/rename", {
            "itemId": item_id, "attachmentId": attachment_id, "name": name,
        })

    def remove(self, item_id, attachment_id):
        return self._workspace._request("/attachments/remove", {"itemId": item_id, "attachmentId": attachment_id})
