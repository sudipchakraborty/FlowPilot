"""! Prepare Windows resource files from the existing desktop artwork and version."""

import argparse
import json
import re
import struct
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer


def create_icon(artwork: Path, destination: Path) -> None:
    """! Render a PNG-backed multi-resolution ICO for Explorer, shortcuts and the MSI."""
    svg = QSvgRenderer(str(artwork))
    if not svg.isValid():
        raise ValueError(f"Invalid icon source {artwork}")
    sizes = (16, 20, 24, 32, 40, 48, 64, 128, 256)
    index = bytearray(struct.pack("<HHH", 0, 1, len(sizes)))
    data = bytearray()
    for size in sizes:
        image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        with QPainter(image) as painter:
            svg.render(painter)
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not image.save(buffer, "PNG"):
            raise ValueError("Cannot render icon")
        png = bytes(buffer.data())
        offset = 6 + 16 * len(sizes) + len(data)
        # ICO stores the dimension 256 as zero in a one-byte field.
        index.extend(struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(png), offset))
        data.extend(png)
    destination.write_bytes(index + data)


def write_version(version: str, destination: Path) -> None:
    """! Generate PyInstaller version information from a three-part MSI version."""
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("Expected a three-part numeric version")
    numbers = (*map(int, version.split(".")), 0)
    destination.write_text(f"""VSVersionInfo(
    ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, fileType=1),
    kids=[StringFileInfo([StringTable('040904B0', [
        StringStruct('CompanyName', 'FlowPilot'),
        StringStruct('FileDescription', 'FlowPilot Desktop'),
        StringStruct('FileVersion', '{version}'),
        StringStruct('OriginalFilename', 'FlowPilot.exe'),
        StringStruct('ProductName', 'FlowPilot'),
        StringStruct('ProductVersion', '{version}')
    ])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])]
)""", encoding="utf-8")


def prepare_assets(root: Path, output: Path, version: str) -> None:
    """! Only include an empty, validated template. Never copy the data directory."""
    seed = json.loads((root / "data" / "seed.json").read_text(encoding="utf-8-sig"))
    template = {
        "version": 1, "revision": 0, "workspace": {"name": "My workspace"},
        "statuses": seed["statuses"], "members": [], "items": [], "activity": [], "nextItemNumber": 1,
    }
    if seed != template:
        raise ValueError("Refusing to bundle a non-empty or customized workspace seed")
    output.mkdir(parents=True, exist_ok=True)
    (output / "seed.json").write_text(json.dumps(template), encoding="utf-8")
    create_icon(root / "public" / "flowpilot.svg", output / "FlowPilot.ico")
    write_version(version, output / "version.txt")
    (output / "desktop-version.txt").write_text(version, encoding="ascii")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("version")
    options = parser.parse_args()
    prepare_assets(Path(__file__).resolve().parents[2], options.output, options.version)
