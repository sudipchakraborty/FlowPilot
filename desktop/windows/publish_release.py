"""! Publish FlowPilot-Setup.msi and its release notes. Only --publish changes GitHub.

The registration page, email service and release notes live in a separate public
repository. Registered users receive a fixed link to the latest release's MSI.
"""

import argparse
import ctypes
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flowpilot_desktop.git_sync.credentials import git_login
from flowpilot_desktop.updater.release import VERSION


ROOT = Path(__file__).resolve().parents[2]
REPOSITORY = "sudipchakraborty/flowpilot-desktop-releases"
# The emailed link depends on this name. Keep it the same in every release.
INSTALLER = "FlowPilot-Setup.msi"
LATEST = f"https://github.com/{REPOSITORY}/releases/latest/download/{INSTALLER}"
_API = f"https://api.github.com/repos/{REPOSITORY}"
_UPLOADS = f"https://uploads.github.com/repos/{REPOSITORY}"


class PublishError(RuntimeError):
    """! A release check failed. The message is safe to print."""


def _git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True,
                          timeout=60).stdout.strip()


def _call(token, method, url, data=None, *, kind="application/json", timeout=60):
    request = Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28", "Content-Type": kind, "User-Agent": "FlowPilot-Desktop"})
    try:
        with urlopen(request, timeout=timeout) as response:
            body = response.read()
    except HTTPError as error:
        raise PublishError(f"GitHub answered {error.code} for {method} {url.partition('?')[0]}.") from None
    return json.loads(body) if body else None


def installer_version(path):
    """! Read ProductVersion from an MSI without installing it."""
    if sys.platform != "win32":
        raise PublishError("Run the release publisher on Windows.")
    msi = ctypes.WinDLL("msi")
    handle = ctypes.c_ulong()
    msi.MsiSetInternalUI(2, None)
    # Flag 1 ignores this computer's state, so an installed copy cannot affect the answer.
    if msi.MsiOpenPackageExW(str(path), 1, ctypes.byref(handle)):
        raise PublishError("The installer is not a valid MSI package.")
    try:
        value, size = ctypes.create_unicode_buffer(64), ctypes.c_ulong(64)
        if msi.MsiGetProductPropertyW(handle, "ProductVersion", value, ctypes.byref(size)):
            raise PublishError("Cannot read the installer version.")
        return value.value
    finally:
        msi.MsiCloseHandle(handle)


def release_notes(changelog, version):
    """! Combine this version's public notes with the installation steps.

    @param changelog Path to CHANGELOG.md in the public releases folder.
    @param version Version with its own second-level heading.
    @return Markdown for the release page.
    """
    text = changelog.read_text(encoding="utf-8")
    match = re.search(rf"^## {re.escape(version)}\n+(.+?)\s*(?=^## |\Z)", text, re.M | re.S)
    if not match:
        raise PublishError(f"Add the release notes for {version} to {changelog}.")
    return (f"## What's new\n\n{match[1]}\n\n## Install\n\nOpen **{INSTALLER}**. It replaces an earlier version "
            "and keeps your workspaces. Windows may show **Unknown publisher**.\n")


def check_source(installer):
    """! Refuse an installer that does not match the committed and pushed source."""
    if _git("status", "--porcelain", "--untracked-files=normal"):
        raise PublishError("Commit and push the changes first. The working folder is not clean.")
    commit = _git("rev-parse", "HEAD")
    if _git("ls-remote", "origin", "refs/heads/main").split()[:1] != [commit]:
        raise PublishError("Push this commit to main first.")
    sources = [*(ROOT / "desktop" / "flowpilot_desktop").rglob("*.py"), ROOT / "package.json",
               ROOT / "desktop" / "requirements.txt"]
    if installer.stat().st_mtime < max(path.stat().st_mtime for path in sources):
        raise PublishError("The installer is older than the source. Run Build-Desktop.ps1 again.")


def publish(token, installer, notes, version):
    """! Upload a hidden draft, verify each stored file, then make it the latest release.

    @param token GitHub access token. Never printed or saved.
    @param installer Finished MSI.
    @param notes Markdown for the release page.
    @param version Three-part version without the v prefix.
    """
    tag = f"v{version}"
    for release in _call(token, "GET", f"{_API}/releases?per_page=100"):
        if release["tag_name"] == tag:
            if not release["draft"]:
                raise PublishError(f"{tag} is already published. Increase the version for a new release.")
            # Left over from an interrupted upload of this same version.
            _call(token, "DELETE", f"{_API}/releases/{release['id']}")
    content = installer.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    files = {INSTALLER: content, f"{INSTALLER}.sha256": f"{digest}  {INSTALLER}\n".encode("ascii")}
    draft = _call(token, "POST", f"{_API}/releases", json.dumps(
        {"tag_name": tag, "name": f"FlowPilot {version}", "body": notes, "draft": True}).encode())
    for name, data in files.items():
        print(f"Uploading {name} ({len(data) / 1_000_000:.1f} MB)…", flush=True)
        asset = _call(token, "POST", f"{_UPLOADS}/releases/{draft['id']}/assets?name={name}", data,
                      kind="application/octet-stream", timeout=1800)
        expected = "sha256:" + hashlib.sha256(data).hexdigest()
        if asset["name"] != name or asset["size"] != len(data) or asset.get("digest") not in (None, expected):
            raise PublishError(f"GitHub stored {name} incorrectly. The draft was not published.")
    _call(token, "PATCH", f"{_API}/releases/{draft['id']}", b'{"draft": false, "make_latest": "true"}')
    return digest


def confirm(digest, *, attempts=6, delay=5):
    """! Download from the emailed address without credentials, as a registered user does."""
    for attempt in range(attempts):
        try:
            with urlopen(Request(LATEST, headers={"User-Agent": "FlowPilot-Desktop"}), timeout=120) as response:
                if hashlib.file_digest(response, "sha256").hexdigest() == digest:
                    return
        except (URLError, TimeoutError):
            pass
        if attempt + 1 < attempts:
            time.sleep(delay)
    raise PublishError("The release was published, but the download link does not return this installer yet.")


def main():
    """! Check by default. Contact the GitHub API only with --publish."""
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--site", type=Path, default=ROOT.parent / REPOSITORY.partition("/")[2],
                        help="Local folder of the public releases repository")
    parser.add_argument("--publish", action="store_true", help="Publish to the public releases repository")
    options = parser.parse_args()
    installer = ROOT / "desktop" / "dist" / INSTALLER
    try:
        if not installer.is_file():
            raise PublishError("Run Build-Desktop.ps1 first.")
        notes = release_notes(options.site / "CHANGELOG.md", VERSION)
        built = installer_version(installer)
        if built != VERSION:
            raise PublishError(f"The installer is version {built}, not {VERSION}. Run Build-Desktop.ps1 again.")
        check_source(installer)
        if not options.publish:
            print(f"FlowPilot {VERSION} is ready. Add --publish to release it.")
            return 0
        token = git_login()
        if not token:
            raise PublishError("Git has no saved GitHub sign-in. Push once from this PC, then try again.")
        confirm(publish(token, installer, notes, VERSION))
    except (PublishError, OSError, subprocess.SubprocessError) as error:
        print(f"Not completed. {error}", file=sys.stderr)
        return 1
    print(f"Published FlowPilot {VERSION}. Verified {LATEST}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
