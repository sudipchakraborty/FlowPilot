"""! Find the newest published FlowPilot installer. This module never downloads or runs it."""

import re
from dataclasses import dataclass
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urljoin
from urllib.request import HTTPRedirectHandler, Request, build_opener


_RELEASES = "https://github.com/sudipchakraborty/flowpilot-desktop-releases/releases"
_NUMBER = r"(?:0|[1-9][0-9]{0,4})"
_TAG = re.compile(rf"{re.escape(_RELEASES)}/tag/v({_NUMBER}\.{_NUMBER}\.{_NUMBER})")


class UpdateError(RuntimeError):
    """! A user-facing failure to check for a new version."""


@dataclass(frozen=True, slots=True)
class Release:
    """! A published version whose number came from the pinned releases page."""

    version: str

    @property
    def installer_url(self):
        """! Address of this version's MSI, for the user's browser."""
        return f"{_RELEASES}/download/v{self.version}/FlowPilot-Setup.msi"


class _KeepRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _latest_address():
    """! Return where GitHub redirects the latest release. This page has no hourly API limit."""
    request = Request(f"{_RELEASES}/latest", method="HEAD", headers={"User-Agent": "FlowPilot-Desktop"})
    try:
        with build_opener(_KeepRedirect()).open(request, timeout=8):
            return ""
    except HTTPError as error:
        with error:
            if error.code not in (301, 302, 303, 307, 308):
                raise
            return urljoin(request.full_url, error.headers.get("Location", ""))


def _parts(version):
    return tuple(map(int, version.split(".")))


def check_update(current: str) -> Release | None:
    """! Return a newer published release, or None when this version is current.

    @param current Running three-part version, e.g. 0.2.3.
    @throws UpdateError The releases page could not be reached or gave an unexpected answer.
    """
    try:
        match = _TAG.fullmatch(_latest_address())
    except (OSError, HTTPException) as error:
        raise UpdateError("Could not check for updates. Check your internet connection and try again.") from error
    if not match:
        raise UpdateError("The download page did not return a FlowPilot version. Try again later.")
    return Release(match[1]) if _parts(match[1]) > _parts(current) else None
