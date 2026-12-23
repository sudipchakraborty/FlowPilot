"""! Translate the portable character styles of a note to and from Qt text formats."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QFont, QTextCharFormat, QTextFormat, QTextLayout

from .core.comment_text import editable_line_text
from .core.note_styles import style_runs


def char_format(properties):
    """! Build a partial character format, leaving unrelated text properties alone."""
    fmt = QTextCharFormat()
    if "bold" in properties:
        fmt.setFontWeight(QFont.Weight.Bold if properties["bold"] else QFont.Weight.Normal)
    if "italic" in properties:
        fmt.setFontItalic(bool(properties["italic"]))
    if "color" in properties:
        if properties["color"]:
            fmt.setForeground(QColor(properties["color"]))
        else:
            # Merge an explicit empty brush so the theme supplies the default colour.
            fmt.setForeground(QBrush())
    return fmt


def properties_for(fmt):
    """! Read only supported, explicit styling. Never store a theme font or pasted markup."""
    result = {}
    if fmt.fontWeight() >= QFont.Weight.Bold:
        result["bold"] = True
    if fmt.fontItalic():
        result["italic"] = True
    if (fmt.hasProperty(QTextFormat.Property.ForegroundBrush)
            and fmt.foreground().style() != Qt.BrushStyle.NoBrush):
        result["color"] = fmt.foreground().color().name()
    return result


def layout_formats(text, styles, prefix=0):
    """! Map Python character offsets to the UTF-16 positions used by QTextLayout.

    @param text Display text of a single line, including any visible list marker.
    @param styles Character ranges on that line, relative to its editable content.
    @param prefix Number of characters in the visible marker.
    """
    if not styles:
        return []
    offsets = [0]
    for char in text:
        offsets.append(offsets[-1] + (2 if ord(char) > 0xffff else 1))
    result = []
    for run in styles:
        span = QTextLayout.FormatRange()
        span.start = offsets[prefix + run["start"]]
        span.length = offsets[prefix + run["end"]] - span.start
        span.format = char_format(run)
        result.append(span)
    return result


def draft_styles(document, blocks):
    """! Collect formatting only when posting a note, independent of Qt list numbering.

    @param document Draft QTextDocument containing literal text and native lists.
    @param blocks Serialized blocks, including any generated indentation and markers.
    @return Ranges relative to each trimmed, editable line of the posted body.
    """
    values = []
    block = document.begin()
    for serialized in blocks:
        values.extend([None] * (len(serialized) - len(block.text())))
        it = block.begin()
        while not it.atEnd():
            fragment = it.fragment()
            values.extend([properties_for(fragment.charFormat())] * len(fragment.text()))
            it += 1
        values.append(None)  # Paragraph separator.
        block = block.next()
    raw = "\n".join(blocks)
    start = len(raw) - len(raw.lstrip())
    result = []
    for index, line in enumerate(raw.strip().split("\n")):
        end = start + len(line.removesuffix("\r"))
        editable = editable_line_text(line)
        result.extend(style_runs(index, values[end - len(editable):end]))
        start += len(line) + 1
    return result
