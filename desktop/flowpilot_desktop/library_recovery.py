"""! Select one local recovery service without exposing the workspace directory."""

from .collaboration.accounts import _password
from .collaboration.recovery import _invalid_code
from .core import WorkspaceError


class LibraryRecovery:
    """! Bind a password reset dialog to the workspace named by the user.

    @param library Provides named_path for exact, unambiguous workspace lookup.
    @param services Callable returning the selected path's recovery service and vault scope.
    """

    workspace_required = True

    def __init__(self, library, services):
        self._library = library
        self._services = services
        self._binding = None
        self.reset_scope = None

    def for_dialog(self):
        """! Isolate each dialog, including requests still running after cancellation."""
        return LibraryRecovery(self._library, self._services)

    def _target(self, workspace):
        """! Revalidate the name while retaining the original linked-account checks."""
        path = self._library.named_path(workspace)
        if self._binding is None:
            self._binding = path, self._services(path)
        original, local = self._binding
        if path != original:
            raise _invalid_code()
        return local

    def request(self, username, email, workspace):
        """! Send through one workspace without revealing which names or relays exist."""
        self.reset_scope = None
        try:
            self._target(workspace).recovery.request(username, email)
        except (OSError, ValueError, WorkspaceError):
            # A failed lookup must not silently bind to a newly created workspace.
            if self._binding is None:
                self._binding = (None, None)

    def reset(self, username, email, code, password, workspace):
        """! Verify once, then expose only the changed login's scope for vault cleanup."""
        self.reset_scope = None
        # Return the same password guidance even for unknown workspace names.
        _password(password)
        try:
            local = self._target(workspace)
            local.recovery.reset(username, email, code, password)
        except (OSError, ValueError, WorkspaceError):
            raise _invalid_code() from None
        self.reset_scope = local.scope
