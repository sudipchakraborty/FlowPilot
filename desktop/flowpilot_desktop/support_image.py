"""! Prepare bounded, metadata-free images for the support form."""

from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QImageReader

from .support_mail import MAX_IMAGE_BYTES, SupportImage


# Qt may display partial images even when the JPEG end marker or PNG IEND is missing.
_END_MARKERS = {b"jpeg": b"\xff\xd9", b"png": b"\0\0\0\0IEND\xaeB\x60\x82"}


def load_support_image(filename: str | Path) -> tuple[SupportImage, QImage]:
    """! Read a local image once and prepare an attachment and a 64 by 48 preview.

    @param filename Regular PNG or JPEG file selected by the user.
    @return Cleaned attachment and an aspect-preserving thumbnail.
    @throws ValueError The file is unavailable, invalid or exceeds a size limit.
    """
    try:
        path = Path(filename)
        if not path.is_file():
            raise OSError
        with path.open("rb") as source:
            data = source.read(MAX_IMAGE_BYTES + 1)
    except (OSError, TypeError, ValueError):
        raise ValueError("Could not open this image. Choose a readable PNG or JPG file.") from None
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("Choose an image up to 5 MiB.")

    # Decode the bounded snapshot by content, independent of the file extension.
    buffer = QBuffer()
    buffer.setData(data)
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer)
    reader.setAutoTransform(True)
    encoding = bytes(reader.format())
    if encoding not in _END_MARKERS or not data.endswith(_END_MARKERS[encoding]):
        raise ValueError("Choose a valid PNG or JPG image.")
    size = reader.size()
    if size.isEmpty() or size.width() * size.height() > 24_000_000:
        raise ValueError("Choose a valid image up to 24 megapixels.")
    pixels = reader.read().convertToFormat(QImage.Format.Format_ARGB32)
    if pixels.isNull():
        raise ValueError("Could not read this image. Choose another PNG or JPG file.")

    # Wrap only the oriented pixels so EXIF, text and other source tags stay local.
    clean = QImage(pixels.constBits(), pixels.width(), pixels.height(), pixels.bytesPerLine(), pixels.format())
    subtype = encoding.decode("ascii")
    output = QBuffer()
    if not output.open(QIODevice.OpenModeFlag.WriteOnly) or not clean.save(output, subtype):
        raise ValueError("Could not prepare the image for support.")
    if output.size() > MAX_IMAGE_BYTES:
        raise ValueError("The prepared image exceeds 5 MiB. Choose a smaller image.")
    name = "support-image.jpg" if subtype == "jpeg" else "support-image.png"
    preview = clean.scaled(64, 48, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    # At exactly the requested size, scaled() may still share the temporary pixel buffer.
    return SupportImage(name, bytes(output.data()), subtype), preview.copy()
