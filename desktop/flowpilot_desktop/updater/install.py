"""! Hand off a verified in-place update to a Windows helper that outlives the app."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

from .client import Release, UpdateError


# Only this fixed program is evaluated. Paths and arguments are JSON data, including
# those with quotes, dollar signs or PowerShell metacharacters in directory names.
_HELPER = r"""
$ErrorActionPreference = 'Stop'
$job = $env:FLOWPILOT_INSTALL_JOB | ConvertFrom-Json
$env:FLOWPILOT_INSTALL_JOB = $null
$part = $job.stage + '.part'
$backup = $job.stage + '.previous'
$failed = $job.stage + '.failed'
$prepared = $false
$closed = $false
$swapped = $false

function Confirm-FlowPilotFile([string]$path) {
    $file = Get-Item -LiteralPath $path -Force
    if ($file.Length -ne $job.size -or (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ne $job.digest) {
        throw 'Release verification failed'
    }
}

function Start-FlowPilotApp {
    $start = New-Object System.Diagnostics.ProcessStartInfo
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.FileName = $job.target
    $start.WorkingDirectory = [IO.Path]::GetDirectoryName($job.target)
    $start.Arguments = $job.arguments
    return [Diagnostics.Process]::Start($start)
}

try {
    $owner = [Diagnostics.Process]::GetProcessById($job.owner)
    if ($owner.Path -ne $job.target) { throw 'Unexpected running application' }
    $parent = Get-Process -Id $job.parent -ErrorAction SilentlyContinue
    $bootstrap = $null -ne $parent -and $parent.Path -eq $job.target

    # Stage on the same volume as the destination. Publishing the verified
    # staging name signals readiness while the original GUI is still open.
    [IO.File]::Copy($job.download, $part, $false)
    Confirm-FlowPilotFile $part
    [IO.File]::Move($part, $job.stage)
    $prepared = $true
    if (-not $owner.WaitForExit(180000)) { throw 'Application is still running' }
    if ($bootstrap -and -not $parent.WaitForExit(180000)) { throw 'Bootstrapper is still running' }
    $closed = $true
    Confirm-FlowPilotFile $job.stage
    [IO.File]::Replace($job.stage, $job.target, $backup)
    $swapped = $true
    Confirm-FlowPilotFile $job.target
    $new = Start-FlowPilotApp
    if ($new.WaitForExit(12000) -and $new.ExitCode -ne 0) { throw 'The new application exited with an error' }
    try { [IO.File]::Delete($backup) } catch { }
} catch {
    if ($closed) {
        if ($swapped) {
            [IO.File]::Replace($backup, $job.target, $failed)
            [IO.File]::Delete($failed)
        }
        $null = Start-FlowPilotApp
    }
    exit 1
} finally {
    if ($prepared) { [IO.File]::Delete($job.download) }
    [IO.File]::Delete($part)
    [IO.File]::Delete($job.stage)
}
"""


def _process_ids():
    return os.getpid(), os.getppid()


def _restart_arguments(arguments: list[str]) -> str:
    """! Preserve the library selection and never repeat a one-time import."""
    if not arguments:
        return ""
    if len(arguments) != 2 or arguments[0] not in ("--library", "--workspace"):
        raise UpdateError("An update restart requires a library or workspace location.")
    return subprocess.list2cmdline([arguments[0], str(Path(arguments[1]).resolve())])


def launch_install(release: Release, download: Path, executable: Path, arguments: list[str]) -> None:
    """! Stage the new executable and start a hidden helper before the caller quits.

    @param release Release authenticated by the packaged publisher key.
    @param download Durable temporary download. The helper consumes it on success.
    @param executable The currently running, packaged Windows executable.
    @param arguments Empty or a workspace selection flag and its path.
    @throws UpdateError The existing app must stay open because preparation failed.
    @note The caller can continue final sync after this returns. Replacement waits
        for both the desktop process and the matching PyInstaller bootloader.
    """
    release.verify()
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        raise UpdateError("Automatic installation requires the packaged Windows app.")
    try:
        target = executable.resolve(strict=True)
        incoming = download.resolve(strict=True)
        if (target != Path(sys.executable).resolve(strict=True) or target.suffix.lower() != ".exe"
                or not incoming.is_file() or not target.is_file() or incoming.samefile(target)
                or executable.is_symlink() or download.is_symlink() or incoming.stat().st_size != release.size):
            raise UpdateError("The selected update files are invalid. The current installation is unchanged.")
        stage = target.parent / f".FlowPilot-{uuid4().hex}.staged"
        owner, parent = _process_ids()
        job = {"target": str(target), "download": str(incoming), "stage": str(stage),
               "size": release.size, "digest": release.sha256, "arguments": _restart_arguments(arguments),
               "owner": owner, "parent": parent}
        environment = {key: value for key, value in os.environ.items()
                       if not key.startswith("_PYI_") and key != "FLOWPILOT_DESKTOP_IMPORT_FROM"}
        environment["FLOWPILOT_INSTALL_JOB"] = json.dumps(job)
        environment["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        process = subprocess.Popen(
            [str(shell), "-NoLogo", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", _HELPER],
            cwd=shell.parent, env=environment, creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 15
        while not stage.is_file():
            if process.poll() is not None:
                raise UpdateError("Windows could not prepare the verified update. Check file permissions and disk space.")
            if time.monotonic() >= deadline:
                process.kill()
                process.wait(timeout=5)
                stage.unlink(missing_ok=True)
                stage.with_suffix(".staged.part").unlink(missing_ok=True)
                raise UpdateError("Preparing the update took too long. The current app is still open.")
            time.sleep(0.05)
    except (OSError, subprocess.SubprocessError) as error:
        raise UpdateError("Windows could not start the installer. The current app is still open.") from error
