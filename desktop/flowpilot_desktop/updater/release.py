"""! Windows release identity. The signing key stays in the publisher's Windows vault."""

import json
from pathlib import Path


def _version():
    """! Use the packaged EXE's build version or the source checkout's release version."""
    desktop = Path(__file__).resolve().parents[2]
    packaged = desktop / "desktop-version.txt"
    if packaged.is_file():
        return packaged.read_text(encoding="ascii").strip()
    return json.loads((desktop.parent / "package.json").read_text(encoding="utf-8"))["version"]


VERSION = _version()
PUBLIC_KEY = "FHXkipTXeVtmctN/HNo4RC3WDF75nhGpUCa/A9yfi34="
