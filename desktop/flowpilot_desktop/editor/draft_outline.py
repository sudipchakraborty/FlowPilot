"""! Format native Qt paragraphs and nested lists without rewriting draft text."""

from PySide6.QtGui import QTextBlockFormat, QTextCursor, QTextListFormat

from ..core.list_outline import shifted_rows


_Marker = QTextBlockFormat.MarkerType
_Style = QTextListFormat.Style


def block_kind(block):
    """! Return the toolbar style for this paragraph."""
    group = block.textList()
    if group is None:
        return 'Text'
    if block.blockFormat().marker() != _Marker.NoMarker:
        return 'Checklist'
    return 'Numbered' if group.format().style() == _Style.ListDecimal else 'Bullets'


def block_depth(block):
    """! Qt lists start at indent one, ordinary paragraphs at zero."""
    group = block.textList()
    return max(0, group.format().indent() - 1) if group else block.blockFormat().indent()


def refresh_prefixes(cursor):
    """! Keep Qt's fixed child prefixes in sync when native edits renumber parents."""
    ancestors = []
    updating = False
    block = cursor.document().begin()
    while block.isValid():
        depth = min(block_depth(block), len(ancestors))
        label = ''
        if block_kind(block) == 'Numbered':
            group = block.textList()
            prefix = ancestors[depth - 1] if depth else ''
            fmt = group.format()
            if group.itemNumber(block) == 0 and fmt.numberPrefix() != prefix:
                if not updating:
                    cursor.joinPreviousEditBlock()
                    updating = True
                fmt.setNumberPrefix(prefix)
                group.setFormat(fmt)
            label = group.itemText(block)
        ancestors[depth:] = [label]
        block = block.next()
    if updating:
        cursor.endEditBlock()


def format_outline(cursor, kind=None, *, outdent=False):
    """! Apply one toolbar style or shift selected branches as one undoable operation.

    @param cursor Current draft caret or selection.
    @param kind Optional toolbar style. Omit to indent or outdent one level.
    @param outdent Move toward the root on Shift+Tab.
    @return True when the operation changed formatting.
    """
    document = cursor.document()
    first = document.findBlock(cursor.selectionStart()).blockNumber()
    # Ending at the next paragraph's start excludes that paragraph.
    last = document.findBlock(max(cursor.selectionStart(), cursor.selectionEnd() - 1)).blockNumber()
    selected = range(first, last + 1)
    blocks = [document.findBlockByNumber(i) for i in range(document.blockCount())]
    kinds = [block_kind(block) for block in blocks]
    levels = [block_depth(block) for block in blocks]
    if kind is None:
        # An empty native list item just created by Enter can already change levels.
        rows = ['\t' * depth + ('-' if style != 'Text' else block.text().strip())
                for depth, style, block in zip(levels, kinds, blocks)]
        changed = shifted_rows(rows, selected, outdent=outdent)
        if not changed:
            return False
        for i in changed:
            levels[i] += -1 if outdent else 1
    else:
        for i in selected:
            kinds[i] = kind

    cursor.beginEditBlock()
    try:
        # Retain one list per sibling group so Qt continues the parent count after children.
        stack = []
        for block, style, depth in zip(blocks, kinds, levels):
            depth = min(depth, len(stack))
            previous = stack[depth] if depth < len(stack) else None
            line = QTextCursor(block)
            fmt = block.blockFormat()
            fmt.setObjectIndex(-1)
            fmt.setIndent(depth if style == 'Text' else 0)
            if style != 'Checklist':
                fmt.setMarker(_Marker.NoMarker)
            elif fmt.marker() != _Marker.Checked:
                fmt.setMarker(_Marker.Unchecked)
            line.setBlockFormat(fmt)
            group, label = None, ''
            if style != 'Text':
                if previous and previous[0] == style:
                    group = previous[1]
                    group.add(block)
                else:
                    listing = QTextListFormat()
                    listing.setStyle(_Style.ListDecimal if style == 'Numbered' else _Style.ListDisc)
                    listing.setIndent(depth + 1)
                    if style == 'Numbered' and depth:
                        listing.setNumberPrefix(stack[depth - 1][2])
                    group = line.createList(listing)
                if style == 'Numbered':
                    label = group.itemText(block)
            stack[depth:] = [(style, group, label)]
    finally:
        cursor.endEditBlock()
    return True
