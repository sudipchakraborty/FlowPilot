"""! Validation and bounded PNG transfer for a workspace account's private profile."""

import base64
import struct

from ..core.errors import WorkspaceError


MAX_DISPLAY_NAME = 80
MAX_AVATAR_SIDE = 256
MAX_AVATAR_BYTES = 300 * 1024
MAX_AVATAR_TEXT = ((MAX_AVATAR_BYTES + 2) // 3) * 4
_PNG_HEADER = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
_PNG_END = b"\x00\x00\x00\x00IEND\xaeB\x60\x82"


def display_name_text(value: str) -> str:
    """! Accept an optional single-line name, leaving the login name unchanged."""
    if not isinstance(value, str) or not value.isprintable() or len(value.strip()) > MAX_DISPLAY_NAME:
        raise WorkspaceError(f"Enter a display name of up to {MAX_DISPLAY_NAME} characters on one line.")
    return value.strip()


def _check_png(content: bytes) -> bytes:
    if not isinstance(content, bytes) or len(content) > MAX_AVATAR_BYTES:
        raise WorkspaceError("Use a PNG profile photo up to 300 KiB.")
    if content:
        if len(content) < 45 or not content.startswith(_PNG_HEADER) or not content.endswith(_PNG_END):
            raise WorkspaceError("Use a valid PNG profile photo.")
        width, height = struct.unpack_from(">II", content, 16)
        if not (0 < width <= MAX_AVATAR_SIDE and 0 < height <= MAX_AVATAR_SIDE):
            raise WorkspaceError(f"Use a profile photo up to {MAX_AVATAR_SIDE} pixels on each side.")
    return content


def encode_avatar(content: bytes) -> str:
    """! Bound the image before serializing it for storage or transport."""
    return base64.b64encode(_check_png(content)).decode("ascii")


def decode_avatar(text: str) -> bytes:
    """! Reject invalid or oversized base64 before passing a photo to a decoder."""
    if not isinstance(text, str) or len(text) > MAX_AVATAR_TEXT:
        raise WorkspaceError("Invalid profile photo.")
    try:
        return _check_png(base64.b64decode(text, validate=True))
    except ValueError as error:
        raise WorkspaceError("Invalid profile photo.") from error


def normalized_avatar(content: bytes) -> bytes:
    """! Re-encode only image pixels on write, discarding metadata.

    @param content A bounded PNG or empty bytes to remove the photo.
    @return PNG bytes without the source image's ancillary data.
    """
    if not _check_png(content):
        return b""
    # QImage works in a host thread without an application window or a display.
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QImage

    source = QImage.fromData(content, "PNG")
    if source.isNull():
        raise WorkspaceError("Use a valid PNG profile photo.")
    pixels = source.convertToFormat(QImage.Format.Format_ARGB32)
    clean = QImage(pixels.size(), pixels.format())
    clean.bits()[:] = pixels.constBits()
    output = QBuffer()
    if not output.open(QIODevice.OpenModeFlag.WriteOnly) or not clean.save(output, "PNG"):
        raise WorkspaceError("Could not save this profile photo.")
    return _check_png(bytes(output.data()))
