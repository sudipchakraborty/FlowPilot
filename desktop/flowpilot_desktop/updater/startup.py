"""! Install a newer signed release before sign-in, while no workspace or draft is open."""

import json
import sys
from concurrent.futures import ThreadPoolExecutor, TimeoutError as CheckTimeout
from pathlib import Path

from ..core.json_file import write_json_atomically
from .client import UpdateError, check_update, download_update, update_folder
from .install import launch_install
from .release import VERSION


CHECK_SECONDS = 8
_MAX_TRIES = 3


def _check(seconds):
    """! Limit the total wait. Each of the client's two servers has its own longer timeout."""
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="StartupUpdate")
    try:
        return executor.submit(check_update, VERSION).result(timeout=seconds)
    except (CheckTimeout, UpdateError):
        return None
    finally:
        executor.shutdown(wait=False)


class _Attempts:
    """! Remember tries per release and program file, so a failing update cannot repeat forever."""

    def __init__(self, folder, release, executable):
        self.path = folder / "startup-attempt.json"
        self.identity = {"version": release.version, "target": str(executable)}

    def count(self):
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            if {key: saved[key] for key in self.identity} == self.identity:
                return int(saved["tries"])
        except (OSError, ValueError, TypeError, KeyError):
            pass
        return 0

    def save(self, tries):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomically(self.path, {**self.identity, "tries": tries})


def _install(release, arguments, attempts):
    """! Count the download first. A completed handoff is never repeated automatically."""
    attempts.save(attempts.count() + 1)
    path = download_update(release, update_folder())
    launched = False
    try:
        attempts.save(_MAX_TRIES)
        launch_install(release, path, Path(sys.executable), arguments)
        launched = True
    finally:
        # A prepared helper owns the download until this process exits.
        if not launched:
            path.unlink(missing_ok=True)


def update_at_startup(progress, arguments):
    """! Check, download and hand off a new version without asking.

    @param progress Visible OperationProgress used by application startup.
    @param arguments Restart flags for the selected library or workspace. Empty for the default.
    @return True when the caller must exit so that the helper can replace and reopen the app.
    @note Any failure opens the current version. The check inside the workspace can then
        offer the same release with Update now and Later.
    """
    progress.set_stage("Checking for a new version…")
    release = progress.wait_for(_check, CHECK_SECONDS)
    if release is None:
        return False
    attempts = _Attempts(update_folder(), release, sys.executable)
    if attempts.count() >= _MAX_TRIES:
        return False
    progress.set_stage(f"Installing FlowPilot {release.version} ({release.size / 1024**2:.0f} MB). "
                       "FlowPilot will close, then reopen by itself. This can take a minute…")
    try:
        progress.wait_for(_install, release, arguments, attempts)
    except (OSError, UpdateError):
        return False
    return True
