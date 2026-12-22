"""! Common Git working tree checks for automatic source transfers."""

import os
import subprocess
from pathlib import Path


class CheckoutError(RuntimeError):
    """! An actionable status safe to show without Git's raw output."""


class GitCheckout:
    """! Validate a checkout against an explicitly supplied origin before a transfer.

    @param root Local checkout directory.
    @param remote_url Expected URL after Git URL rewriting.
    @param active Optional local opt-in check, repeated before each Git command.
    @param options Extra Git configuration arguments confined to this operation.
    """

    def __init__(self, root, *, remote_url, active=lambda: True, options=()):
        self.root = Path(root).resolve()
        self.remote_url = remote_url
        self.active = active
        self.options = options

    def _git(self, *args, data=b"", hint=None, timeout=60):
        if not self.active():
            raise CheckoutError("Source sync was disabled for this checkout.")
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
        command = [
            "git", "--literal-pathspecs", "--no-replace-objects", "--no-optional-locks",
            "-c", "http.followRedirects=false", "-c", "http.sslVerify=true", *self.options, *args,
        ]
        try:
            return subprocess.run(
                command, cwd=self.root, env=env, input=data, capture_output=True,
                check=True, timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout
        except subprocess.TimeoutExpired:
            raise CheckoutError(f"Git {args[0]} timed out. Check your connection and retry.") from None
        except (OSError, subprocess.CalledProcessError):
            # Credential helpers and remote URLs can put private information in diagnostics.
            raise CheckoutError(hint or f"Git {args[0]} failed. Check the checkout and Git access.") from None

    def head(self):
        return self._git("rev-parse", "--verify", "HEAD").decode().strip()

    def _check_checkout(self, expected=None, *, publishing=True):
        """! Return the tip only for main tracking origin/main with no Git operation in progress."""
        top, directory = self._git("rev-parse", "--show-toplevel", "--absolute-git-dir").decode().splitlines()
        if Path(top).resolve() != self.root:
            raise CheckoutError("Open the source checkout at its repository root.")
        fmt = "%(HEAD) %(refname:short) %(upstream:short) %(upstream:remotename) %(upstream:remoteref) %(objectname)"
        branches = self._git("for-each-ref", "--format=" + fmt, "refs/heads").decode().splitlines()
        current = next((row for row in branches if row.startswith("* ")), None)
        if current is None:
            raise CheckoutError("HEAD is detached. Switch to main tracking origin/main.")
        _, branch, upstream, remote, ref, tip = current.split(" ")
        if (branch, upstream, remote, ref) != ("main", "origin/main", "origin", "refs/heads/main"):
            raise CheckoutError(f"Current branch is {branch} ({upstream or 'no upstream'}). Use main tracking origin/main.")
        if expected and expected != tip:
            raise CheckoutError("Local main changed during sync. Retry after finishing your Git operation.")
        markers = ("index.lock", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG",
                   "rebase-merge", "rebase-apply", "sequencer")
        if any((Path(directory) / name).exists() for name in markers):
            raise CheckoutError("Finish the current Git operation before syncing source.")
        directions = [(), ("--push",)] if publishing else [()]
        for options in directions:
            urls = self._git("remote", "get-url", *options, "--all", "origin")
            if urls.splitlines() != [self.remote_url.encode()]:
                raise CheckoutError("Unexpected repository URL. Check the configured origin.")
        return tip
