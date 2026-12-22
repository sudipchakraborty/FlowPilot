"""! Fast-forward an approved Git main branch without any publishing operations."""

import re
from io import BytesIO

from .checkout import CheckoutError, GitCheckout


class StartupConflict(RuntimeError):
    """! The current process cannot safely keep loading modules from this tree."""


class PullOnlyCheckout(GitCheckout):
    """! Check a public source repository without prompting for account credentials.

    @note The caller controls the file policy. This module has no Qt or application dependencies.

    @param root Existing working tree.
    @param remote_url Pinned upstream URL, supplied by the embedding application.
    @param approve Validate each changed path and its new bytes (None for deletions).
    @param max_bytes Largest acceptable incoming source file, before reading its contents.
    """

    def __init__(self, root, *, remote_url, approve, max_bytes):
        super().__init__(root, remote_url=remote_url, options=(
            "-c", "credential.helper=", "-c", "core.askPass=", "-c", "core.hooksPath=/dev/null",
            "-c", "core.fsmonitor=false", "-c", "submodule.recurse=false", "-c", "fetch.fsckObjects=true",
        ))
        self.approve = approve
        self.max_bytes = max_bytes

    def _require_clean(self):
        """! Include staged, unstaged and untracked files, even outside the app directory."""
        if self._git("status", "--porcelain=v1", "--no-renames", "-z", "--untracked-files=normal"):
            raise CheckoutError("Local edits are present. Review git status before updating.")

    def _validate_changes(self, current, target):
        """! Inspect Git objects before writing files. Never run incoming code or checkout filters here."""
        raw = self._git("diff-tree", "-r", "--no-renames", "--no-commit-id", "--raw",
                        "--no-abbrev", "-z", current, target)
        fields = iter(raw.split(b"\0")[:-1])
        incoming = []
        for header, name in zip(fields, fields, strict=True):
            old, new, _, oid, change = header[1:].decode("ascii").split()
            if change not in ("A", "D", "M") or not {old, new} <= {"000000", "100644", "100755"}:
                raise CheckoutError("The update includes a link or a special file. Review it manually.")
            path = name.decode("utf-8")
            if change == "D":
                self.approve(path, None)
            else:
                incoming.append((path, oid))

        # Batch size checks before reading any payloads. Bound memory and avoid
        # starting two extra Git processes for every changed file on Windows.
        for start in range(0, len(incoming), 8):
            batch = incoming[start:start + 8]
            query = "".join(oid + "\n" for _, oid in batch).encode("ascii")
            sizes = self._git("cat-file", "--batch-check=%(objectsize)", data=query).splitlines()
            if len(sizes) != len(batch) or any(int(size) > self.max_bytes for size in sizes):
                raise CheckoutError("An incoming file is too large for automatic updates.")
            blobs = BytesIO(self._git("cat-file", "--batch", data=query))
            for (path, oid), size in zip(batch, sizes, strict=True):
                if blobs.readline().split() != [oid.encode("ascii"), b"blob", size]:
                    raise CheckoutError("Git returned unexpected source file metadata.")
                content = blobs.read(int(size))
                if blobs.read(1) != b"\n":
                    raise CheckoutError("Git returned an incomplete source file.")
                self.approve(path, content)

    def update(self, notify):
        """! Return true only after the validated, pinned descendant replaces the old tip."""
        current = self._check_checkout(publishing=False)
        remote = self._git("ls-remote", "--refs", "origin", "refs/heads/main", timeout=8,
                           hint="Could not reach origin/main. Check Git access and your connection.")
        match = re.fullmatch(rb"([0-9a-f]{40})\trefs/heads/main\n?", remote)
        if not match:
            raise CheckoutError("The remote did not return a valid main branch.")
        target = match[1].decode("ascii")
        self._require_clean()
        if current == target:
            return False

        notify("Fetching the latest source from origin/main…")
        self._git("fetch", "--no-tags", "--no-prune", "--no-write-fetch-head", "--no-recurse-submodules",
                  "--refmap=", "origin", "refs/heads/main:refs/remotes/origin/main", timeout=30)
        if self._git("rev-parse", "--verify", "refs/remotes/origin/main").decode().strip() != target:
            raise CheckoutError("The remote changed during the check. Reopen the app to retry.")
        self._git("merge-base", "--is-ancestor", current, target,
                  hint="Local main is ahead or has diverged. Review the branches manually.")
        notify("Verifying incoming files…")
        self._validate_changes(current, target)
        notify("Applying the verified source changes…")
        self._check_checkout(current, publishing=False)
        # Skip-worktree and assume-unchanged can hide local differences from status.
        tracked = self._git("ls-files", "-v", "-z").split(b"\0")
        if any(entry and not entry.startswith(b"H ") for entry in tracked):
            raise CheckoutError("Git has hidden or unmerged files. Review the working tree manually.")
        self._require_clean()
        self._git("merge", "--ff-only", "--no-squash", "--no-autostash", "--no-overwrite-ignore", target,
                  hint="Git blocked the fast-forward. Review local files before updating.")
        try:
            if self.head() == target:
                return True
        except CheckoutError:
            pass
        raise StartupConflict("The updated commit could not be confirmed. Check Git status before reopening.")
