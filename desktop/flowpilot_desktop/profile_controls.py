"""! Reusable Qt photo processing, round avatars and settings buttons."""

from html import escape
from math import cos, pi, sin
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QImageReader, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QToolButton


def profile_png(filename, side=256):
    """! Return a centered square PNG without the source photo's path or metadata.

    @param filename A local JPEG or PNG file.
    @param side Maximum side length of the saved image in pixels.
    @throws ValueError The file is invalid or too large to decode safely.
    """
    if Path(filename).stat().st_size > 20 * 1024 * 1024:
        raise ValueError("Choose a photo up to 20 MB.")
    reader = QImageReader(str(filename))
    reader.setAutoTransform(True)
    if bytes(reader.format()) not in (b"jpeg", b"png"):
        raise ValueError("Choose a valid JPG or PNG photo.")
    size = reader.size()
    if size.isEmpty() or size.width() * size.height() > 32_000_000:
        raise ValueError("Choose a valid photo up to 32 megapixels.")
    image = reader.read()
    if image.isNull():
        raise ValueError("This photo could not be read. Choose another JPG or PNG.")
    return profile_image_png(image, side)


def profile_image_png(image: QImage, side=256) -> bytes:
    """! Crop a decoded photo or camera frame to a metadata-free PNG in memory.

    @param image Oriented source pixels. The caller retains the original image.
    @param side Maximum side length of the centered square in pixels.
    @return PNG bytes suitable for the profile preview and account store.
    """
    if image.isNull():
        raise ValueError("The photo is empty. Try taking another picture.")
    crop = min(image.width(), image.height())
    edge = min(side, crop)
    square = QImage(edge, edge, QImage.Format.Format_ARGB32)
    square.fill(Qt.GlobalColor.transparent)
    with QPainter(square) as painter:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        source = QRectF((image.width() - crop) / 2, (image.height() - crop) / 2, crop, crop)
        painter.drawImage(QRectF(square.rect()), image, source)
    output = QBuffer()
    if not output.open(QIODevice.OpenModeFlag.WriteOnly) or not square.save(output, "PNG"):
        raise ValueError("Could not prepare the profile photo.")
    return bytes(output.data())


def avatar_pixmap(name, png, diameter):
    """! Render a circular portrait or initials for a supplied name and optional PNG."""
    picture = QImage.fromData(png, "PNG") if png else QImage()
    result = QPixmap(diameter * 3, diameter * 3)
    result.fill(Qt.GlobalColor.transparent)
    result.setDevicePixelRatio(3)
    with QPainter(result) as painter:
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        bounds = QRectF(0, 0, diameter, diameter)
        mask = QPainterPath()
        mask.addEllipse(bounds)
        painter.setClipPath(mask)
        painter.fillRect(bounds, QColor("#116962"))
        if picture.isNull():
            words = name.split() or ["?"]
            initials = words[0][0] + (words[-1][0] if len(words) > 1 else "")
            font = painter.font()
            font.setBold(True)
            font.setPixelSize(round(diameter * 0.4))
            painter.setFont(font)
            painter.setPen(Qt.GlobalColor.white)
            painter.drawText(bounds, Qt.AlignmentFlag.AlignCenter, initials.upper()[:2])
        else:
            painter.drawImage(bounds, picture)
    return result


class AvatarButton(QToolButton):
    """! Open the supplied settings command from the right edge of the toolbar."""

    def __init__(self, open_settings, parent=None):
        super().__init__(parent)
        self.setObjectName("profileAvatar")
        self.setAccessibleName("Profile settings")
        self.setFixedSize(40, 40)
        self.setIconSize(QSize(34, 34))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(open_settings)

    def set_profile(self, name, png):
        """! Refresh the displayed photo and accessible account description."""
        self.setToolTip(f"<span>{escape(name)} · Profile settings</span>")
        self.setAccessibleDescription(name)
        self.setIcon(QIcon(avatar_pixmap(name, png, self.iconSize().width())))


def profile_gear(open_settings):
    """! Create a scale-independent cog button bound to an injected command."""
    icon = QPixmap(88, 88)
    icon.fill(Qt.GlobalColor.transparent)
    with QPainter(icon) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(44, 44)
        painter.scale(4, 4)
        painter.setPen(QPen(QColor("#cbf4ea"), 1.55, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        outline = QPolygonF()
        for index in range(8):
            for offset, radius in ((-0.35, 7.5), (-0.22, 9.9), (0.22, 9.9), (0.35, 7.5)):
                angle = (index + offset) * pi / 4
                outline.append(QPointF(cos(angle) * radius, sin(angle) * radius))
        painter.drawPolygon(outline)
        painter.drawEllipse(QPointF(), 3.1, 3.1)
    control = QToolButton()
    control.setObjectName("profileSettings")
    control.setToolTip("Profile settings")
    control.setAccessibleName("Profile settings")
    control.setIcon(QIcon(icon))
    control.setIconSize(QSize(22, 22))
    control.setFixedSize(37, 37)
    control.clicked.connect(open_settings)
    return control
