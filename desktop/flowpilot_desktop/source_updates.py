"""! FlowPilot policy and local status for pull-only source updates."""

import json
from datetime import datetime
from pathlib import Path
from time import time_ns

from .core import WorkspaceError
from .core.json_file import write_json_atomically
from .core.repository import _acquire_lock
from .git_checkout import CheckoutError as UpdateBlocked, PullOnlyCheckout, StartupConflict
from .source_policy import MAX_FILE_BYTES, allowed_path, validate_source


REMOTE_URL = "https://github.com/sudipchakraborty/FlowPilot.git"
_STATUS = "flowpilot-update-status.json"
_REQUIRED = {"Run-Desktop.ps1", "package.json", "desktop/flowpilot_desktop/__main__.py",
             "desktop/flowpilot_desktop/__init__.py"}


def _approve(path, data):
    """! Limit incoming files to reviewed source types and keep library data and dependencies separate."""
    if path == "desktop/requirements.txt":
        raise UpdateBlocked("Python dependencies changed. Review and update them manually before reopening.")
    if path != "progress.md" and not allowed_path(path, new=False):
        raise UpdateBlocked("The update includes files outside the allowed source paths. Review it manually.")
    if data is None:
        if path in _REQUIRED:
            raise UpdateBlocked("The update removes a startup file. Review it manually.")
        return
    try:
        validate_source(path, data)
        if path == "package.json" and not isinstance(json.loads(data)["version"], str):
            raise ValueError
    except (KeyError, ValueError, TypeError, RecursionError):
        raise UpdateBlocked(f"Incoming source failed validation. Review {path} manually.") from None


def pull_updates(root, *, remote_url, notify=lambda text: None):
    """! Apply a clean fast-forward only. Never stage, commit, upload or change dependencies.

    @param root FlowPilot checkout with main tracking origin/main.
    @param remote_url Trusted repository supplied by the caller, independent of Git configuration.
    @param notify Report progress on the calling thread.
    @return True if a fresh interpreter is required.
    @throws UpdateBlocked The repository, transfer or candidate update failed a safety check.
    @throws StartupConflict Git could not confirm which revision is on disk.
    """
    try:
        checkout = PullOnlyCheckout(root, remote_url=remote_url, approve=_approve, max_bytes=MAX_FILE_BYTES)
        return checkout.update(notify)
    except (OSError, ValueError):
        raise UpdateBlocked("Could not safely inspect the checkout. Review Git status and file permissions.") from None


def check_at_startup(root, *, notify=lambda text: None, started_ns=None):
    """! Serialize with developer sync. An offline check keeps the local library available.

    @param root FlowPilot source directory.
    @param notify Report update phases without touching the workspace.
    @param started_ns Wall clock time in nanoseconds before importing GUI components.
    @return True when an update was applied and the caller must relaunch.
    @throws StartupConflict A second launch must not continue while files may be changing.
    """
    directory = Path(root) / ".git"
    if not directory.is_dir():
        return False
    started_ns = started_ns or time_ns()
    status = directory / _STATUS
    changed = False
    try:
        with (directory / "flowpilot-source.lock").open("a+b") as stream:
            _acquire_lock(stream)
            # A second Python process may have imported old modules while it waited.
            if status.is_file() and status.stat().st_mtime_ns >= started_ns:
                raise StartupConflict("Another FlowPilot launch just checked this folder. Use that window.")
            try:
                changed = pull_updates(root, remote_url=REMOTE_URL, notify=notify)
                message = "Updated from origin/main." if changed else "Up to date with origin/main."
                ok = True
            except UpdateBlocked as error:
                message = f"Update skipped. {error}"
                ok = False
            write_json_atomically(status, {
                "time": datetime.now().astimezone().isoformat(timespec="seconds"),
                "ok": ok, "message": message,
            })
    except WorkspaceError:
        raise StartupConflict("Another FlowPilot launch is checking this folder. Wait for it to finish.") from None
    except OSError:
        # A read-only checkout can still open. A failed log write must never prevent a restart.
        pass
    return changed


def status_message(root):
    """! Explain the last startup check without changing a running application's source files."""
    try:
        data = json.loads((Path(root) / ".git" / _STATUS).read_text(encoding="utf-8"))
        last = f"{data['time']}\n{data['message']}"
    except (OSError, ValueError, KeyError, TypeError):
        last = "No startup check recorded. Open a Git checkout with main tracking origin/main."
    return ("Automatic Git updates are pull-only. Reopen FlowPilot to check again before sign-in.\n\n" + last)
