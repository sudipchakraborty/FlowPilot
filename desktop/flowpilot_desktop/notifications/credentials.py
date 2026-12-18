"""! Host-only SMTP credentials, separate from the settings and delivery queue."""

import hashlib
import json
import os
from contextlib import contextmanager
from pathlib import Path

from ..remember_sign_in import RememberedSignIn
from .settings import SMTP_PASSWORD_ENV, SmtpSettings


class SmtpCredentials:
    """! Resolve one workspace's SMTP password without serializing it.

    @param workspace_path Stable local path of this workspace.
    @param vault Optional adapter with available, load, save and forget. The default
        uses the host Windows account's local credential vault in a separate namespace.
    """

    def __init__(self, workspace_path: str | Path, *, vault=None):
        self._scope = os.path.normcase(str(Path(workspace_path).resolve()))
        self._vault = vault if vault is not None else RememberedSignIn("FlowPilot SMTP")

    @property
    def can_save(self) -> bool:
        """! Whether a protected credential store is present on this host."""
        return self._vault.available

    @staticmethod
    def _identity(settings: SmtpSettings) -> str:
        # A changed server, port, TLS mode or login must never receive the previous secret.
        relay = [settings.host.casefold(), settings.port, settings.security, settings.username]
        return hashlib.sha256(json.dumps(relay).encode("utf-8")).hexdigest()

    def saved(self, settings: SmtpSettings) -> bool:
        """! Test whether this exact relay has a stored credential without prefilling it."""
        return bool(self._saved_password(settings))

    def _saved_password(self, settings):
        if self.can_save and settings.username:
            entry = self._vault.load(self._scope)
            if entry and entry[0] == self._identity(settings):
                return entry[1]
        return None

    def password(self, settings: SmtpSettings) -> str | None:
        """! Resolve the matching vault entry first, then the legacy process environment."""
        if not settings.username:
            return None
        return self._saved_password(settings) or os.environ.get(SMTP_PASSWORD_ENV)

    @contextmanager
    def updating(self, settings: SmtpSettings, password: str, forget: bool):
        """! Change a validated relay login and restore it if the settings commit fails.

        @param password Blank keeps the existing credential for the same relay.
        @param forget Explicitly remove a saved credential.
        """
        if password and (not settings.configured or not settings.username):
            raise ValueError("Enter the SMTP host, sender email and username before saving a password.")
        if password and forget:
            raise ValueError("Choose whether to replace or remove the saved password.")
        if not self.can_save:
            if password or forget:
                raise OSError("A protected credential store is unavailable.")
            yield
            return
        previous = self._vault.load(self._scope)
        identity = self._identity(settings)
        if password:
            self._vault.save(self._scope, identity, password)
        elif previous and (forget or previous[0] != identity):
            self._vault.forget(self._scope)
        else:
            yield
            return
        try:
            yield
        except Exception:
            if previous:
                self._vault.save(self._scope, *previous)
            else:
                self._vault.forget(self._scope)
            raise
