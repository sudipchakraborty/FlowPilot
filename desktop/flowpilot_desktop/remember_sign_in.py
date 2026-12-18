"""! Optional sign-in storage backed by the current Windows user's credential vault."""

import ctypes
import hashlib
import sys
from ctypes import wintypes


_GENERIC_CREDENTIAL = 1
_PERSIST_ON_THIS_COMPUTER = 2
_NOT_FOUND = 1168
_MAX_CREDENTIAL_BYTES = 5 * 512
_BYTE_POINTER = ctypes.POINTER(wintypes.BYTE)


class _Credential(ctypes.Structure):
    _fields_ = [
        ("flags", wintypes.DWORD),
        ("kind", wintypes.DWORD),
        ("target", wintypes.LPWSTR),
        ("comment", wintypes.LPWSTR),
        ("last_written", wintypes.FILETIME),
        ("secret_size", wintypes.DWORD),
        ("secret", _BYTE_POINTER),
        ("persistence", wintypes.DWORD),
        ("attribute_count", wintypes.DWORD),
        ("attributes", wintypes.LPVOID),
        ("alias", wintypes.LPWSTR),
        ("username", wintypes.LPWSTR),
    ]


class _WindowsCredentialManager:
    def __init__(self):
        self._api = ctypes.WinDLL("advapi32", use_last_error=True)
        handle = ctypes.POINTER(_Credential)
        self._api.CredReadW.argtypes = (
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(handle),
        )
        self._api.CredReadW.restype = wintypes.BOOL
        self._api.CredWriteW.argtypes = (handle, wintypes.DWORD)
        self._api.CredWriteW.restype = wintypes.BOOL
        self._api.CredDeleteW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD)
        self._api.CredDeleteW.restype = wintypes.BOOL
        self._api.CredFree.argtypes = (wintypes.LPVOID,)
        self._api.CredFree.restype = None

    def load(self, target: str) -> tuple[str, str] | None:
        handle = ctypes.POINTER(_Credential)()
        if not self._api.CredReadW(target, _GENERIC_CREDENTIAL, 0, ctypes.byref(handle)):
            error = ctypes.get_last_error()
            if error == _NOT_FOUND:
                return None
            raise ctypes.WinError(error)
        try:
            entry = handle.contents
            if not entry.username or not entry.secret or not (0 < entry.secret_size <= _MAX_CREDENTIAL_BYTES):
                return None
            try:
                password = ctypes.string_at(entry.secret, entry.secret_size).decode("utf-8")
            except UnicodeDecodeError:
                return None
            return entry.username, password
        finally:
            self._api.CredFree(handle)

    def save(self, target: str, username: str, password: str) -> None:
        encoded = password.encode("utf-8")
        if not username or "\x00" in username or not 0 < len(encoded) <= _MAX_CREDENTIAL_BYTES:
            raise OSError("Enter a username and password that fit in Windows Credential Manager.")
        buffer = ctypes.create_string_buffer(encoded, len(encoded))
        entry = _Credential(
            kind=_GENERIC_CREDENTIAL, target=target, secret_size=len(encoded),
            secret=ctypes.cast(buffer, _BYTE_POINTER),
            persistence=_PERSIST_ON_THIS_COMPUTER, username=username,
        )
        try:
            if not self._api.CredWriteW(ctypes.byref(entry), 0):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            ctypes.memset(buffer, 0, len(buffer))

    def forget(self, target: str) -> None:
        if not self._api.CredDeleteW(target, _GENERIC_CREDENTIAL, 0):
            error = ctypes.get_last_error()
            if error != _NOT_FOUND:
                raise ctypes.WinError(error)


class RememberedSignIn:
    """! Keep one opt-in credential pair for each app and sign-in destination.

    @param namespace Application name used to identify this store in the system vault.
    @param backend Optional vault adapter implementing load, save, and forget.
        The default uses the current Windows account's local Credential Manager.
    """

    def __init__(self, namespace: str, *, backend=None):
        if not 1 <= len(namespace) <= 80 or "\x00" in namespace:
            raise ValueError("Use a credential namespace from 1 to 80 characters without nulls.")
        self._namespace = namespace
        self._backend = backend
        if self._backend is None and sys.platform == "win32":
            try:
                self._backend = _WindowsCredentialManager()
            except OSError:
                pass

    @property
    def available(self) -> bool:
        """! Report whether this process has a supported credential adapter."""
        return self._backend is not None

    def _target(self, scope: str) -> str:
        digest = hashlib.sha256(f"{self._namespace}\x00{scope}".encode("utf-8")).hexdigest()
        return f"{self._namespace}/remember-sign-in/{digest}"

    def load(self, scope: str) -> tuple[str, str] | None:
        """! Read the remembered pair for this workspace or host.

        @param scope A stable workspace identifier or a verified host identifier.
        @return A username and password pair, or None when they are unavailable.
        @throws OSError The platform vault could not be read.
        """
        return self._backend.load(self._target(scope)) if self.available else None

    def save(self, scope: str, username: str, password: str) -> None:
        """! Replace the stored pair after a successful, explicitly opted-in sign-in.

        @throws OSError The platform vault could not save the pair.
        """
        if not self.available:
            raise OSError("Remembering sign-ins requires a supported system credential vault.")
        self._backend.save(self._target(scope), username, password)

    def forget(self, scope: str) -> None:
        """! Remove the stored pair if this scope has one.

        @throws OSError The platform vault could not remove the pair.
        """
        if self.available:
            self._backend.forget(self._target(scope))
