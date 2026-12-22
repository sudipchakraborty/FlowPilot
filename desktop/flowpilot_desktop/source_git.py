"""Conservative handoff of FlowPilot source changes between main checkouts."""

from .git_checkout import CheckoutError as SourceSyncError, GitCheckout
from .source_policy import MAX_FILE_BYTES, allowed_path, validate_content
from .source_updates import REMOTE_URL


class SourceGit(GitCheckout):
    """! Explicitly opted-in developer synchronization, including outgoing changes."""

    def __init__(self, root, *, remote_url=REMOTE_URL, active=lambda: True):
        super().__init__(root, remote_url=remote_url, active=active)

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
