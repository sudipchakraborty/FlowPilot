"""Conservative handoff of FlowPilot source changes between main checkouts."""

import os
import subprocess
from pathlib import Path

from .source_policy import MAX_FILE_BYTES, allowed_path, validate_content


class SourceSyncError(RuntimeError):
    """An actionable status safe to show without Git's raw output."""


class SourceGit:
    def __init__(self, root, *, remote_url="https://github.com/sudipchakraborty/FlowPilot.git",
                 active=lambda: True):
        self.root = Path(root).resolve()
        self.remote_url = remote_url
        self.active = active

    def _git(self, *args, data=b"", hint=None):
        if not self.active():
            raise SourceSyncError("Source sync was disabled for this checkout.")
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
        command = [
            "git", "--literal-pathspecs", "--no-replace-objects", "--no-optional-locks",
            "-c", "http.followRedirects=false", "-c", "http.sslVerify=true", *args,
        ]
        try:
            return subprocess.run(
                command, cwd=self.root, env=env, input=data, capture_output=True,
                check=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout
        except subprocess.TimeoutExpired:
            raise SourceSyncError(f"Git {args[0]} timed out. Check your connection and retry.") from None
        except (OSError, subprocess.CalledProcessError):
            # Credential helpers and remote URLs can put private information in diagnostics.
            raise SourceSyncError(hint or f"Git {args[0]} failed. Check the checkout and Git access.") from None

    def head(self):
        return self._git("rev-parse", "--verify", "HEAD").decode().strip()

    def _check_checkout(self, expected=None):
        top, directory = self._git("rev-parse", "--show-toplevel", "--absolute-git-dir").decode().splitlines()
        if Path(top).resolve() != self.root:
            raise SourceSyncError("Open the FlowPilot source checkout at its repository root.")
        fmt = "%(HEAD) %(refname:short) %(upstream:short) %(upstream:remotename) %(upstream:remoteref) %(objectname)"
        branches = self._git("for-each-ref", "--format=" + fmt, "refs/heads").decode().splitlines()
        current = next((row for row in branches if row.startswith("* ")), None)
        if current is None:
            raise SourceSyncError("HEAD is detached. Switch to main tracking origin/main.")
        _, branch, upstream, remote, ref, tip = current.split(" ")
        if (branch, upstream, remote, ref) != ("main", "origin/main", "origin", "refs/heads/main"):
            raise SourceSyncError(f"Current branch is {branch} ({upstream or 'no upstream'}). Use main tracking origin/main.")
        if expected and expected != tip:
            raise SourceSyncError("Local main changed during sync. Retry after finishing your Git operation.")
        markers = ("index.lock", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG",
                   "rebase-merge", "rebase-apply", "sequencer")
        if any((Path(directory) / name).exists() for name in markers):
            raise SourceSyncError("Finish the current Git operation before syncing source.")
        for options in ((), ("--push",)):
            urls = self._git("remote", "get-url", *options, "--all", "origin")
            if urls.splitlines() != [self.remote_url.encode()]:
                raise SourceSyncError("Check the fetch and push URLs for origin. Expected the FlowPilot repository.")

    def _status(self):
        raw = self._git("status", "--porcelain=v1", "--no-renames", "-z", "--untracked-files=all")
        changes = {}
        for record in raw.decode().split("\0")[:-1]:
            code, path = record[:2], record[3:]
            if code not in ("??", " M", " D"):
                raise SourceSyncError("Review staged changes, conflicts or file type changes before syncing.")
            if allowed_path(path, new=code == "??"):
                changes[path] = code
            elif code != "??":
                raise SourceSyncError(f"Review the tracked file {path} outside the source selection.")
        if list(changes.values()).count(" D") > 5:
            raise SourceSyncError("Review and commit large deletions manually before syncing.")
        return changes, bool(raw)

    def changes(self):
        """Return eligible paths without modifying the index or contacting origin."""
        return tuple(self._status()[0])

    def _check_history(self, base, tip):
        # Compare every outgoing commit with its parents. A later revert cannot
        # remove private material from the history sent by Git.
        revisions = self._git("rev-list", f"{base}..{tip}")
        validate_content("commit messages", self._git("log", "--no-notes", "--format=%B", f"{base}..{tip}"))
        records = self._git("diff-tree", "-r", "-m", "--root", "--no-renames", "--no-commit-id",
                            "--raw", "--no-abbrev", "-z", "--stdin", data=revisions)
        parts = iter(records.split(b"\0")[:-1])
        for header, name in zip(parts, parts, strict=True):
            old_mode, mode, _, oid, change = header[1:].decode().split()
            path = name.decode()
            if (not allowed_path(path, new=change == "A") or change not in ("A", "D", "M")
                    or not {old_mode, mode} <= {"000000", "100644", "100755"}):
                raise SourceSyncError(f"Review outgoing Git history before publishing {path}.")
            if change != "D":
                if int(self._git("cat-file", "-s", oid)) > MAX_FILE_BYTES:
                    raise SourceSyncError(f"Review the size of {path} in outgoing Git history.")
                validate_content(path, self._git("cat-file", "blob", oid))

    def _commit(self, changes, tip):
        for path, code in changes.items():
            if code != " D":
                file = self.root / path
                if file.resolve() != file or not file.is_file():
                    raise SourceSyncError(f"Review the file type of {path} before publishing.")
                with file.open("rb") as stream:
                    validate_content(path, stream.read(MAX_FILE_BYTES + 1))
        self._check_checkout(tip)
        if self._status()[0] != changes:
            raise SourceSyncError("Source files changed during sync. Retry after saving.")
        # Literal, NUL-delimited paths also handle spaces and glob characters.
        # --only avoids including a separate edit staged by another Git client.
        pathspec = ("--pathspec-from-file=-", "--pathspec-file-nul")
        new = [path for path, code in changes.items() if code == "??"]
        if new:
            self._git("var", "GIT_AUTHOR_IDENT", hint="Configure your Git author name and email before syncing.")
            self._git("var", "GIT_COMMITTER_IDENT", hint="Configure your Git name and email before syncing.")
            self._git("add", "--intent-to-add", *pathspec, data="\0".join(new).encode())
        self._git("commit", "--only", "-m", "Sync FlowPilot source changes", *pathspec,
                  data="\0".join(changes).encode(), hint="Commit failed. Check Git identity and review git status.")

    def sync(self, *, pull=False, notify=lambda text: None):
        """Fast-forward a clean startup or publish reviewed local work without force."""
        try:
            self._check_checkout()
            notify("Checking main against origin/main…")
            self._git("fetch", "--no-tags", "--no-prune", "--no-recurse-submodules", "--refmap=",
                      "origin", "refs/heads/main:refs/remotes/origin/main")
            base = self._git("rev-parse", "--verify", "refs/remotes/origin/main").decode().strip()
            tip = self.head()
            behind, ahead = map(int, self._git("rev-list", "--left-right", "--count", f"{base}...{tip}").split())
            changes, dirty = self._status()
            if behind:
                if ahead:
                    raise SourceSyncError("Local main and origin/main have diverged. Reconcile them manually.")
                if dirty:
                    raise SourceSyncError("Local main is behind origin/main. Review your edits and pull manually.")
                if not pull:
                    raise SourceSyncError("Local main is behind origin/main. Reopen FlowPilot to get the new code.")
                notify("Pulling the latest FlowPilot source…")
                self._check_checkout(tip)
                if self._status()[1]:
                    raise SourceSyncError("A local edit interrupted the pull. Review your work and retry.")
                self._git("merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", base,
                          hint="Fast-forward blocked. Review local files and pull manually.")
                return "Pulled source changes"
            if not ahead and not changes:
                return "Source is up to date"
            if changes:
                notify("Checking and committing local source changes…")
                if ahead:
                    self._check_history(base, tip)
                self._commit(changes, tip)
                tip = self.head()
            notify("Checking outgoing source history…")
            self._check_history(base, tip)
            notify("Pushing source changes to origin/main…")
            self._check_checkout(tip)
            self._git("push", "--no-follow-tags", "--recurse-submodules=no", "origin", f"{tip}:refs/heads/main",
                      hint="Push failed. The commit is saved locally. Check Git access and origin/main.")
            return "Pushed source changes"
        except (OSError, UnicodeError):
            raise SourceSyncError("Could not read a source file. Review the checkout and retry.") from None
        except ValueError as error:
            raise SourceSyncError(str(error)) from None
