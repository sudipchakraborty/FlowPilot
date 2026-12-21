"""! Read-only, in-memory previews shared by local and remote document browsers."""

from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QSize, Qt
from PySide6.QtGui import QImageReader, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractSpinBox, QDialog, QGraphicsScene, QGraphicsView, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
    QSpinBox, QVBoxLayout, QWidget,
)

from .preview_media import AUDIO, VIDEO, MediaPreview
from .preview_text import preview_text
from .store import MAX_ATTACHMENT_BYTES


_TEXT = {
    ".txt", ".md", ".log", ".csv", ".tsv", ".json", ".xml", ".yaml", ".yml", ".ini", ".sql",
    ".htm", ".html", ".css", ".js", ".py", ".java", ".cpp", ".c", ".h",
}
_IMAGES = {".bmp", ".gif", ".ico", ".jfif", ".jpeg", ".jpg", ".png", ".tif", ".tiff", ".webp"}
_SUPPORTED = _TEXT | _IMAGES | AUDIO | VIDEO | {".docx", ".pdf"}


def can_preview(name: str) -> bool:
    """! Identify formats with an in-app viewer. Availability of media codecs varies by device."""
    return Path(name).suffix.lower() in _SUPPORTED


def _buffer(content: bytes, owner) -> QBuffer:
    buffer = QBuffer(owner)
    buffer.setData(content)
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    return buffer


def _image(content: bytes) -> QPixmap:
    """! Decode a bounded raster snapshot, ignoring scripts and other non-raster formats."""
    source = _buffer(content, None)
    reader = QImageReader(source)
    if "." + bytes(reader.format()).decode("ascii", "replace") not in _IMAGES:
        raise ValueError("This image format is unsupported.")
    size = reader.size()
    if size.isEmpty() or size.width() * size.height() > 32_000_000:
        raise ValueError("The image is unreadable or exceeds the 32 megapixel preview limit.")
    reader.setAutoTransform(True)
    picture = reader.read()
    if picture.isNull():
        raise ValueError("The image could not be decoded.")
    return QPixmap.fromImage(picture)


class _Canvas(QGraphicsView):
    """! Share fit, zoom, and drag-to-pan behavior across image and PDF previews."""

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.fitting = True

    def display(self, pixmap):
        self.scene().clear()
        self.scene().addPixmap(pixmap)
        self.setSceneRect(0, 0, pixmap.width(), pixmap.height())
        self.fit()

    def fit(self):
        self.fitting = True
        self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def zoom(self, factor):
        self.fitting = False
        ratio = self.transform().m11()
        if 0.01 <= ratio * factor <= 64:
            self.scale(factor, factor)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.fitting:
            self.fit()

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom(1.25 if event.angleDelta().y() > 0 else 0.8)
            event.accept()
        else:
            super().wheelEvent(event)


class _Pages(QWidget):
    """! Show a raster image or render a single PDF page on demand, with no active links."""

    def __init__(self, content: bytes, *, pdf: bool):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        tools = QHBoxLayout()
        layout.addLayout(tools)
        self.canvas = _Canvas()
        layout.addWidget(self.canvas, 1)
        if pdf:
            from PySide6.QtPdf import QPdfDocument

            self.pdf = QPdfDocument(self)
            self.source = _buffer(content, self.pdf)
            self.pdf.load(self.source)
            if self.pdf.status() != QPdfDocument.Status.Ready or self.pdf.pageCount() < 1:
                raise ValueError("The PDF is damaged or protected by a password.")
            self.previous = QPushButton("Previous")
            self.next = QPushButton("Next")
            self.page = QSpinBox()
            self.page.setAccessibleName("Page")
            self.page.setKeyboardTracking(False)
            self.page.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
            self.page.setRange(1, self.pdf.pageCount())
            self.page.setSuffix(f" of {self.pdf.pageCount()}")
            self.previous.clicked.connect(self.page.stepDown)
            self.next.clicked.connect(self.page.stepUp)
            self.page.valueChanged.connect(self._page)
            tools.addWidget(self.previous)
            tools.addWidget(self.page)
            tools.addWidget(self.next)
            self.failure = QLabel("This PDF page could not be displayed. Use Download to keep the file.")
            self.failure.setWordWrap(True)
            layout.addWidget(self.failure)
            self._page(1)
        else:
            self.canvas.display(_image(content))
        tools.addStretch()
        for title, action in (("Zoom out", lambda: self.canvas.zoom(0.8)),
                              ("Zoom in", lambda: self.canvas.zoom(1.25)), ("Fit", self.canvas.fit)):
            button = QPushButton(title)
            button.clicked.connect(action)
            tools.addWidget(button)

    def _page(self, number):
        self.previous.setEnabled(number > 1)
        self.next.setEnabled(number < self.pdf.pageCount())
        index = number - 1
        size = self.pdf.pagePointSize(index)
        pixmap = QPixmap()
        if size.isValid() and 0 < max(size.width(), size.height()) < 1_000_000:
            target = size.scaled(3072, 3072, Qt.AspectRatioMode.KeepAspectRatio).toSize()
            if not target.isEmpty():
                page = self.pdf.render(index, target)
                if not page.isNull():
                    # Unpainted PDF paper is transparent in Qt, including underneath black text.
                    with QPainter(page) as painter:
                        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOver)
                        painter.fillRect(page.rect(), Qt.GlobalColor.white)
                    pixmap = QPixmap.fromImage(page)
        self.failure.setVisible(pixmap.isNull())
        self.canvas.setVisible(not pixmap.isNull())
        if not pixmap.isNull():
            self.canvas.display(pixmap)


def show_preview(parent: QWidget, name: str, content: bytes) -> QDialog:
    """! Open a non-blocking child dialog with no disk writes or external application launches.

    @param parent Owner of the dialog and all native decoder resources.
    @param name Display filename, used only for the title and format selection.
    @param content Complete file bytes, already downloaded by the calling document browser.
    @return Self-deleting dialog. Unsupported or corrupt data displays download guidance.
    """
    dialog = QDialog(parent)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.setWindowTitle(f"{name} — Preview")
    dialog.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
    layout = QVBoxLayout(dialog)
    suffix = Path(name).suffix.lower()
    size = QSize(920, 700)
    try:
        if len(content) > MAX_ATTACHMENT_BYTES:
            raise ValueError("The file exceeds the preview limit.")
        if suffix in _TEXT or suffix == ".docx":
            text, truncated = preview_text(content, word=suffix == ".docx")
            if suffix == ".docx":
                layout.addWidget(QLabel("Word text preview · Download for original formatting and images."))
            if truncated:
                layout.addWidget(QLabel("Showing the beginning only. Download for the full text."))
            editor = QPlainTextEdit()
            editor.setAccessibleName("Document text")
            editor.setReadOnly(True)
            # Wrapping a long minified line on the GUI thread can take many seconds.
            if len(text) > 8192 and any(len(line) > 8192 for line in text.splitlines()):
                editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
            editor.setPlainText(text)
            layout.addWidget(editor, 1)
        elif suffix == ".pdf" or suffix in _IMAGES:
            layout.addWidget(_Pages(content, pdf=suffix == ".pdf"), 1)
        elif suffix in AUDIO or suffix in VIDEO:
            layout.addWidget(MediaPreview(suffix, content), 1)
            if suffix in AUDIO:
                size = QSize(620, 150)
        else:
            raise ValueError("This file type has no built-in preview.")
    except (ValueError, RuntimeError, ImportError, OverflowError) as error:
        reason = str(error) if type(error) is ValueError else "The preview could not be loaded."
        message = QLabel(f"{reason} Use Download to open a copy in another application.")
        message.setTextFormat(Qt.TextFormat.PlainText)
        message.setWordWrap(True)
        layout.addWidget(message)
        size = QSize(480, 140)
    close = QPushButton("Close")
    close.clicked.connect(dialog.reject)
    layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
    for button in dialog.findChildren(QPushButton):
        button.setAutoDefault(False)
    dialog.resize(size.boundedTo(dialog.screen().availableGeometry().size() * 0.9))
    dialog.open()
    return dialog
