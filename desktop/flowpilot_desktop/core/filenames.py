"""! Shared filename rules for external shortcuts and stored attachments."""

import re

from .errors import WorkspaceError


_UNSAFE_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f\ud800-\udfff]')
_RESERVED_NAME = re.compile(r"CON(?:IN\$|OUT\$)?|PRN|AUX|NUL|(?:COM|LPT)[1-9¹²³]")


def validate_document_name(name: object) -> str:
    """! Check that an original filename is safe on local and LAN clients."""
    if (not isinstance(name, str) or not 1 <= len(name) <= 255
            or not name.strip() or name.endswith((".", " ")) or _UNSAFE_NAME.search(name)
            or len(name.encode("utf-16-le")) > 510
            or _RESERVED_NAME.fullmatch(name.split(".", 1)[0].rstrip().upper())):
        raise WorkspaceError("Use a valid filename without path separators or reserved Windows names.")
    return name
