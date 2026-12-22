"""! Reopen a remembered LAN session using the previously verified TLS identity."""

from ..core.errors import WorkspaceError
from .accounts import _username
from .client import RemoteWorkspace, _HOST, normalize_fingerprint


def _target(host, port, fingerprint):
    if not isinstance(host, str) or not _HOST.fullmatch(host.strip()):
        return None
    if type(port) is not int or not 1 <= port <= 65535:
        return None
    try:
        pin = normalize_fingerprint(fingerprint)
    except WorkspaceError:
        return None
    return {"host": host.strip(), "port": port, "fingerprint": pin}


def lan_target(workspace) -> dict | None:
    """! Extract only the address and verified pin of an authenticated remote session.

    @param workspace An open desktop workspace, possibly local.
    @return A persistable connection target without tokens or account details.
    """
    if not getattr(workspace, "is_remote", False):
        return None
    return _target(getattr(workspace, "host", None), getattr(workspace, "port", None),
                   getattr(workspace, "fingerprint", None))


def resume_lan(target: dict, remember, username: str, *, document_scope: str | None = None) -> RemoteWorkspace | None:
    """! Make one fresh login attempt at the last confirmed LAN endpoint.

    @param target Connection coordinates previously returned by lan_target.
    @param remember Credential adapter for this Windows user.
    @param username Account confirmed during the last successful sign-in.
    @param document_scope Opaque identity saved at sign-in, absent for older hosts and routes.
    @return An authenticated session or None to return to interactive sign-in.
    """
    if not isinstance(target, dict) or remember is None or not remember.available:
        return None
    route = _target(target.get("host"), target.get("port"), target.get("fingerprint"))
    if route is None:
        return None
    try:
        expected = _username(username)
        saved = remember.load(f"lan:{route['fingerprint']}")
        if not isinstance(saved, tuple) or len(saved) != 2:
            return None
        login, password = saved
        if _username(login) != expected or not isinstance(password, str) or not password:
            return None
        # The existing transport verifies the server's certificate before it
        # sends a login request. Never replace this pin with a discovery result.
        session = RemoteWorkspace.connect(route["host"], route["port"], route["fingerprint"], expected, password)
        # Once a stable identity is known, an absent or changed one requires manual sign-in.
        if session.account.username != expected or (document_scope is not None
                                                     and session.document_scope != document_scope):
            session.close()
            return None
        return session
    except (OSError, ValueError, WorkspaceError):
        return None
