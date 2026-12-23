"""! Supply GitHub authentication only to the private GitHub API adapter."""

import os
import shutil
import subprocess
from pathlib import Path

from ..remember_sign_in import RememberedSignIn


def git_login():
    """! Ask the current Windows user's configured Git helper, without opening an interactive prompt."""
    git = shutil.which("git")
    if not git:
        return ""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    for key in ("GIT_ASKPASS", "SSH_ASKPASS", "GIT_DIR", "GIT_WORK_TREE", "GIT_TRACE", "GIT_TRACE_CURL"):
        env.pop(key, None)
    try:
        result = subprocess.run(
            [git, "credential", "fill"], input=b"protocol=https\nhost=github.com\n\n",
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, timeout=10,
            cwd=Path.home().anchor, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if result.returncode:
        return ""
    for line in result.stdout.splitlines():
        if line.startswith(b"password="):
            return line[9:].decode("utf-8", errors="ignore")
    return ""


class GitHubCredentials:
    """! Keep the optional fine-grained token out of preferences and exports.

    @param path Workspace JSON path on this PC.
    @param repository Approved private GitHub repository, owner/name.
    @param vault Optional credential store for tests.
    """

    def __init__(self, path, repository, *, vault=None):
        self.scope = os.path.normcase(str(Path(path).resolve())) + "|" + repository.casefold()
        self.vault = vault if vault is not None else RememberedSignIn("FlowPilot GitHub")

    def __call__(self):
        return self.saved_token() or git_login()

    def saved_token(self):
        """! Read just this workspace's optional vault entry without prompting Git."""
        saved = self.vault.load(self.scope) if self.vault.available else None
        return saved[1] if saved else ""

    def save(self, token):
        """! Replace a credential only on explicit input."""
        self.vault.save(self.scope, "github.com", token.strip())

    def forget(self):
        """! Remove only the workspace-specific token, leaving Git's own account intact."""
        self.vault.forget(self.scope)
