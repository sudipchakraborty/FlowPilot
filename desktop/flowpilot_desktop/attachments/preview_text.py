"""! Read plain text and the main DOCX body without opening files or external resources."""

from io import BytesIO
from xml.etree.ElementTree import ParseError, XMLParser
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
from zlib import error as CompressionError


_MAX_CHARACTERS = 512_000
_MAX_XML_BYTES = 4 * 1024 * 1024
_WORD_NAMESPACES = {
    "{http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "{http://purl.oclc.org/ooxml/wordprocessingml/main",
}


class _WordText:
    """! Stream Word text and table boundaries, ignoring formatting, links and embedded objects."""

    def __init__(self):
        self.parts = []
        self.reading = False

    def doctype(self, *_):
        raise ValueError("This document contains an unsupported XML declaration.")

    def start(self, tag, _attributes):
        namespace, _, name = tag.partition("}")
        if namespace in _WORD_NAMESPACES:
            if name == "t":
                self.reading = True
            elif name in ("br", "cr", "tab"):
                self.parts.append("\t" if name == "tab" else "\n")

    def data(self, text):
        if self.reading:
            self.parts.append(text)

    def end(self, tag):
        namespace, _, name = tag.partition("}")
        if namespace not in _WORD_NAMESPACES:
            return
        if name == "t":
            self.reading = False
        elif name == "p":
            self.parts.append("\n")
        elif name in ("tc", "tr"):
            if self.parts and self.parts[-1] == ("\n" if name == "tc" else "\t"):
                self.parts.pop()
            self.parts.append("\t" if name == "tc" else "\n")

    def close(self):
        return "".join(self.parts).rstrip()


def _word_text(content: bytes) -> str:
    """! Decompress only the bounded main part in memory. Never extract archive paths."""
    try:
        with ZipFile(BytesIO(content)) as archive:
            body = archive.getinfo("word/document.xml")
            if body.file_size > _MAX_XML_BYTES or body.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
                raise ValueError("This Word file is too large or uses an unsupported compression method.")
            with archive.open(body) as source:
                xml = source.read(_MAX_XML_BYTES + 1)
        parser = XMLParser(target=_WordText())
        parser.feed(xml)
        text = parser.close()
    except (BadZipFile, LookupError, ParseError, OSError, EOFError, CompressionError, RuntimeError) as error:
        raise ValueError("The Word document could not be read.") from error
    if not text:
        raise ValueError("This document contains no readable body text.")
    return text


def preview_text(content: bytes, *, word=False) -> tuple[str, bool]:
    """! Return a bounded, literal preview and whether additional text was omitted."""
    if word:
        text = _word_text(content)
    else:
        # Four bytes per character covers any supported encoding without decoding the whole file.
        sample = content[:4 * (_MAX_CHARACTERS + 1)]
        if sample.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = sample.decode("utf-16", errors="replace")
        elif b"\x00" in sample:
            raise ValueError("This file does not appear to contain plain text.")
        else:
            try:
                text = sample.decode("utf-8-sig")
            except UnicodeDecodeError as error:
                # An incomplete final UTF-8 character can fall outside the displayed prefix.
                encoding = "utf-8-sig" if error.reason == "unexpected end of data" else "cp1252"
                text = sample.decode(encoding, errors="replace")
    prefix = text[:_MAX_CHARACTERS]
    if prefix.count("\n") > 20_000:
        prefix = "\n".join(prefix.split("\n", 20_000)[:20_000])
    return prefix, len(text) > len(prefix)
