"""! Keep the version in the desktop icon's name current after automatic updates."""

import re
import sys
from pathlib import Path

from PySide6.QtCore import QFile, QStandardPaths


_NAME = re.compile(r"FlowPilot(?: \d+\.\d+\.\d+)?\.lnk", re.IGNORECASE)


def opens_this_app(link, *, executable=None, launcher=None):
    """! Recognize this installed program or this source checkout's launcher."""
    if executable is not None:
        target = QFile.symLinkTarget(str(link))
        return bool(target) and Path(target) == Path(executable)
    # A source icon starts PowerShell. The launcher path is in its saved UTF-16 arguments.
    return str(launcher).encode("utf-16-le").lower() in link.read_bytes().lower()


def label_shortcut(folder, version, **app):
    """! Rename this app's own icon to include its version. Its target and arguments stay unchanged.

    @param folder Desktop folder, which Windows may redirect to OneDrive.
    @param version Running version.
    @param app Either executable or launcher, as accepted by opens_this_app.
    @return The renamed shortcut, or None if nothing changed.
    """
    wanted = Path(folder) / f"FlowPilot {version}.lnk"
    try:
        if wanted.exists():
            return None
        for link in sorted(Path(folder).glob("FlowPilot*.lnk")):
            if _NAME.fullmatch(link.name) and opens_this_app(link, **app):
                return link.rename(wanted)
    except OSError:
        pass  # A read-only or unavailable desktop must never prevent startup.
    return None


def update_desktop_label(root, version):
    """! Label the icon of the running installed app or source checkout."""
    folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation)
    if not folder:
        return None
    if getattr(sys, "frozen", False):
        return label_shortcut(folder, version, executable=sys.executable)
    return label_shortcut(folder, version, launcher=Path(root) / "Run-Desktop.ps1")
