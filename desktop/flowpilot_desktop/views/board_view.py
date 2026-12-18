"""Native status board with drag-and-drop and keyboard-operable status changes."""

from PySide6.QtCore import QMimeData, QSize, Qt, Signal
from PySide6.QtGui import QDrag, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFrame, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QPushButton, QScrollArea, QStyle, QStyledItemDelegate,
    QVBoxLayout, QWidget,
)

from .shared import ITEM_ID, item_menu, kind_icon, status_icon, work_path
from .view_model import PRIORITY_LABELS, day_label

_BOARD_MIME = "application/x-flowpilot-desktop-board-item"
_CARD_DATA = ITEM_ID + 1


def _id(row):
    return row.data(ITEM_ID) if row else None


class _CardDelegate(QStyledItemDelegate):
    """Paint card content while retaining the native list's selection and accessibility."""

    def sizeHint(self, option, index):  # noqa: N802 -- Qt override.
        return QSize(170, 87)

    def paint(self, painter, option, index):
        key, kind, title, meta = index.data(_CARD_DATA)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        focus = bool(option.state & QStyle.StateFlag.State_HasFocus)
        card = option.rect.adjusted(4, 3, -4, -3)
        palette = option.palette
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        background = palette.highlight() if selected else palette.alternateBase() if hovered else palette.base()
        painter.setBrush(background)
        painter.setPen(QPen(palette.accent() if selected or focus else palette.mid(), 1))
        painter.drawRoundedRect(card, 9, 9)
        kind_icon(kind).paint(painter, card.x() + 10, card.y() + 9, 19, 19)

        muted = palette.highlightedText().color() if selected else palette.placeholderText().color()
        painter.setPen(muted)
        painter.drawText(card.adjusted(36, 8, -9, -49), Qt.AlignmentFlag.AlignVCenter, key)
        title_font = painter.font()
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(palette.highlightedText().color() if selected else palette.text().color())
        self._text(painter, card.adjusted(11, 30, -10, -26), title)
        title_font.setBold(False)
        painter.setFont(title_font)
        painter.setPen(muted)
        self._text(painter, card.adjusted(11, 53, -10, -7), meta)
        painter.restore()

    @staticmethod
    def _text(painter, area, content):
        cropped = painter.fontMetrics().elidedText(content, Qt.TextElideMode.ElideRight, area.width())
        painter.drawText(area, Qt.AlignmentFlag.AlignVCenter, cropped)


class _CardList(QListWidget):
    """A lane's card list emits status commands for cross-column drops."""

    status_requested = Signal(str, str)

    def __init__(self, status_id, parent=None):
        super().__init__(parent)
        self.status_id = status_id
        self.item_ids = set()
        self._drop_active = False
        self.setObjectName("boardCards")
        self.setMouseTracking(True)
        self.setUniformItemSizes(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDropIndicatorShown(False)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setItemDelegate(_CardDelegate(self))

    def startDrag(self, supported_actions):  # noqa: N802 -- Qt override.
        """Send only the stable item ID as the drag payload."""
        row = self.currentItem()
        if not (item_id := _id(row)):
            return
        mime = QMimeData()
        mime.setData(_BOARD_MIME, item_id.encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(self.viewport().grab(self.visualItemRect(row)))
        drag.exec(Qt.DropAction.MoveAction)

    def dragEnterEvent(self, event):  # noqa: N802 -- Qt override.
        """Accept compatible cards from other workflow columns."""
        self._accept_card(event)

    def dragMoveEvent(self, event):  # noqa: N802 -- Qt override.
        """Keep the destination highlighted while a compatible card hovers."""
        self._accept_card(event)

    def dragLeaveEvent(self, event):  # noqa: N802 -- Qt override.
        """Clear any highlighted status on leaving this lane."""
        super().dragLeaveEvent(event)
        self._preview(False)

    def dropEvent(self, event):  # noqa: N802 -- Qt override.
        """Signal the host to change workflow status for the dragged item."""
        source_id = self._accept_card(event)
        self._preview(False)
        if source_id:
            self.status_requested.emit(source_id, self.status_id)

    def paintEvent(self, event):  # noqa: N802 -- Qt override.
        """Draw a visible highlight around the target lane's card area."""
        super().paintEvent(event)
        if self._drop_active:
            with QPainter(self.viewport()) as painter:
                painter.setPen(QPen(self.palette().link().color(), 2))
                painter.drawRoundedRect(self.viewport().rect().adjusted(2, 2, -3, -3), 8, 8)

    def _accept_card(self, event):
        source_id = bytes(event.mimeData().data(_BOARD_MIME)).decode("utf-8", errors="replace")
        if not source_id or source_id in self.item_ids:
            self._preview(False)
            event.ignore()
            return None
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()
        self._preview(True)
        return source_id

    def _preview(self, active):
        if active != self._drop_active:
            self._drop_active = active
            self.viewport().update()


class BoardView(QWidget):
    """Organize items into workflow columns without changing hierarchy on a board move."""

    item_open_requested = Signal(str)
    move_dialog_requested = Signal(str)
    item_child_requested = Signal(str)
    status_requested = Signal(str, str)
    create_requested = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._selected_id = None
        self._items = {}
        self._lanes = {}
        self._status_ids = ()
        self._refreshing = False
        self.editable = True

        self.status_select = QComboBox()
        self.status_select.setAccessibleName("Change status for selected card")
        self.status_select.setEnabled(False)
        self.status_select.activated.connect(self._change_status)
        self.move_button = QPushButton("Move selected…")
        self.move_button.setEnabled(False)
        self.move_button.clicked.connect(self._move_selected)
        controls = QHBoxLayout()
        status_label = QLabel("Status for selected card")
        status_label.setBuddy(self.status_select)
        controls.addWidget(status_label)
        controls.addWidget(self.status_select)
        controls.addWidget(self.move_button)
        controls.addStretch(1)

        columns = QWidget()
        self._columns = QHBoxLayout(columns)
        self._columns.setSpacing(11)
        self._columns.setContentsMargins(0, 0, 0, 5)
        scroll = QScrollArea()
        scroll.setObjectName("boardScroll")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setWidget(columns)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 10, 0, 0)
        self.edit_controls = QWidget()
        self.edit_controls.setLayout(controls)
        controls.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.edit_controls)
        layout.addWidget(scroll, 1)

    def set_editable(self, editable):
        """! Toggle status mutations, move controls and card dragging."""
        if editable != self.editable:
            self.editable = editable
            self.edit_controls.setVisible(editable)
            self._build_lanes(())

    def refresh(self, items, by_id, statuses, member_by_id):
        """Refresh lanes and keep the current selection if its card remains visible."""
        self._refreshing = True
        try:
            self._items = {item["id"]: item for item in items}
            status_ids = tuple(status["id"] for status in statuses)
            if status_ids != self._status_ids:
                self._build_lanes(status_ids)
            self.status_select.clear()
            groups = {status_id: [] for status_id in status_ids}
            for item in items:
                if item.get("statusId") in groups:
                    groups[item["statusId"]].append(item)
            for status in statuses:
                status_id = status["id"]
                self.status_select.addItem(status["name"], status_id)
                _, marker, heading, cards = self._lanes[status_id]
                group = groups[status_id]
                heading.setText(f'{status["name"]}  ({len(group)})')
                marker.setPixmap(status_icon(status.get("color")).pixmap(14, 14))
                cards.setAccessibleName(f'{status["name"]} cards')
                cards.item_ids = {item["id"] for item in group}
                self._fill_lane(cards, group, by_id, member_by_id)
            if self._selected_id not in self._items:
                self._selected_id = None
        finally:
            self._refreshing = False
        self._update_controls()

    def _build_lanes(self, status_ids):
        for lane, _, _, _ in self._lanes.values():
            self._columns.removeWidget(lane)
            lane.deleteLater()
        self._lanes.clear()
        self._status_ids = status_ids
        for status_id in status_ids:
            lane = QFrame()
            lane.setObjectName("boardLane")
            lane.setMinimumWidth(213)
            marker = QLabel()
            heading = QLabel()
            heading.setObjectName("boardHeading")
            heading.setProperty("role", "strong")
            add = QPushButton("+")
            add.setFixedWidth(30)
            add.setAccessibleName("Add work item to this status")
            add.clicked.connect(lambda checked=False, identifier=status_id: self.create_requested.emit({"statusId": identifier}))
            add.setVisible(self.editable)
            header = QHBoxLayout()
            header.addWidget(marker)
            header.addWidget(heading, 1)
            header.addWidget(add)

            cards = _CardList(status_id)
            cards.setDragEnabled(self.editable)
            cards.setAcceptDrops(self.editable)
            cards.itemActivated.connect(self._open)
            cards.status_requested.connect(self.status_requested.emit)
            cards.currentItemChanged.connect(lambda row, previous, widget=cards: self._selected(widget, row))
            cards.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            cards.customContextMenuRequested.connect(lambda point, widget=cards: self._context_menu(widget, point))
            layout = QVBoxLayout(lane)
            layout.setSpacing(5)
            layout.setContentsMargins(9, 9, 9, 9)
            layout.addLayout(header)
            layout.addWidget(cards, 1)
            self._columns.addWidget(lane, 1)
            self._lanes[status_id] = (lane, marker, heading, cards)

    def _fill_lane(self, cards, group, by_id, member_by_id):
        scroll_value = cards.verticalScrollBar().value()
        cards.setUpdatesEnabled(False)
        try:
            cards.clear()
            for item in group:
                member = member_by_id.get(item.get("assigneeId"), {})
                owner = member.get("name", "Unassigned")
                priority = PRIORITY_LABELS.get(item.get("priority"), "")
                due = day_label(item.get("dueDate"))
                meta = " · ".join(part for part in (owner, priority, due) if part)
                row = QListWidgetItem(item["title"])
                row.setData(ITEM_ID, item["id"])
                row.setData(_CARD_DATA, (item.get("key", ""), item.get("kind"), item["title"], meta))
                row.setData(Qt.ItemDataRole.AccessibleDescriptionRole, meta)
                row.setToolTip(f"{work_path(item, by_id)}\n{meta}")
                cards.addItem(row)
                if item["id"] == self._selected_id:
                    cards.setCurrentItem(row)
            cards.verticalScrollBar().setValue(scroll_value)
        finally:
            cards.setUpdatesEnabled(True)

    def _open(self, row):
        if item_id := _id(row):
            self.item_open_requested.emit(item_id)

    def _selected(self, current, row):
        if self._refreshing or not _id(row):
            return
        self._selected_id = _id(row)
        for _, _, _, cards in self._lanes.values():
            if cards is not current:
                cards.setCurrentRow(-1)
        self._update_controls()

    def _update_controls(self):
        selected = self._items.get(self._selected_id)
        self.status_select.setEnabled(bool(selected))
        self.move_button.setEnabled(bool(selected))
        index = self.status_select.findData(selected.get("statusId")) if selected else -1
        self.status_select.setCurrentIndex(index)

    def _change_status(self, index):
        status_id = self.status_select.itemData(index)
        item = self._items.get(self._selected_id)
        if item and status_id and status_id != item.get("statusId"):
            self.status_requested.emit(item["id"], status_id)

    def _move_selected(self):
        if self._selected_id:
            self.move_dialog_requested.emit(self._selected_id)

    def _context_menu(self, cards, point):
        if item_id := _id(cards.itemAt(point)):
            item_menu(cards, cards.viewport().mapToGlobal(point), item_id,
                      self.item_open_requested.emit, self.move_dialog_requested.emit if self.editable else None,
                      child_callback=self.item_child_requested.emit if self.editable else None)
