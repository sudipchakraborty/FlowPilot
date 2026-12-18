"""Native graph and table for FlowPilot's project dependency schedule."""

from collections import defaultdict
from html import escape

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QFont, QFontMetrics, QPainter, QPainterPath, QPalette, QPen, QPolygonF
from PySide6.QtWidgets import (
    QApplication, QGraphicsItem, QGraphicsScene, QGraphicsView, QHBoxLayout, QHeaderView,
    QStackedWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..controls import button, text_label
from .pert_model import UNITS_PER_DAY, build_pert_plan
from .shared import ITEM_ID, configure_tree, item_identity


_CARD_WIDTH = 232
_CARD_HEIGHT = 98
_COLUMN_GAP = 74
_ROW_GAP = 22
_CARD_RECT = QRectF(0, 0, _CARD_WIDTH, _CARD_HEIGHT)


def _days(units):
    # Convert exact sixth-days into a readable decimal without losing whole days on long plans.
    hundredths = (units * 100 + UNITS_PER_DAY // 2) // UNITS_PER_DAY
    whole, fraction = divmod(hundredths, 100)
    number = f"{whole:,}.{fraction:02d}".rstrip("0").rstrip(".") if fraction else f"{whole:,}"
    return f"{number} {'day' if units == UNITS_PER_DAY else 'days'}"


def _duration_label(node):
    if node.external:
        return "Outside this chart"
    if node.duration_units is None:
        return "Duration needed"
    basis = "PERT estimate" if node.duration_source == "estimate" else "Date span"
    return f"{_days(node.duration_units)} · {basis}"


def _slack_label(node):
    if node.slack_units is None:
        return ""
    if node.slack_units == 0:
        return "Critical"
    return f"{_days(node.slack_units)} slack"


class _PertCard(QGraphicsItem):
    """! Draw one task's key, duration basis and critical-path status."""

    def __init__(self, node, predecessors):
        super().__init__()
        self.node = node
        self.setZValue(1)
        meta = [" · ".join(filter(None, (node.key, node.title))), _duration_label(node), _slack_label(node)]
        if predecessors:
            meta.append("Predecessors: " + ", ".join(predecessors))
        self.setToolTip("<br>".join(escape(line) for line in meta if line))
        if node.available:
            self.setCursor(Qt.CursorShape.PointingHandCursor)

    def boundingRect(self):  # noqa: N802 -- Qt override.
        return _CARD_RECT.adjusted(-2, -2, 2, 2)

    def paint(self, painter, option, widget=None):
        palette = widget.palette() if widget is not None else QApplication.palette()
        critical = self.node.slack_units == 0
        link = palette.link().color()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(palette.highlight() if critical else palette.alternateBase())
        border = QPen(link if critical else palette.dark().color(), 2 if critical else 1)
        if self.node.external:
            border.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(border)
        painter.drawRoundedRect(_CARD_RECT, 10, 10)

        text_font = QFont(QApplication.font())
        title_font = QFont(text_font)
        title_font.setWeight(QFont.Weight.DemiBold)
        self._draw_text(painter, self.node.title, 13, title_font, palette.text().color())
        self._draw_text(painter, self.node.key, 34, text_font, palette.placeholderText().color())
        self._draw_text(painter, _duration_label(self.node), 57, text_font, palette.text().color())
        footer = "External prerequisite" if self.node.external else _slack_label(self.node)
        self._draw_text(painter, footer, 76, text_font, link if critical else palette.placeholderText().color())

    @staticmethod
    def _draw_text(painter, text, y, font, color):
        painter.setFont(font)
        painter.setPen(color)
        label = QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight, _CARD_WIDTH - 24)
        painter.drawText(QRectF(12, y, _CARD_WIDTH - 24, 20), Qt.AlignmentFlag.AlignVCenter, label)


class _PertCanvas(QGraphicsView):
    """! Scroll, pan, zoom, and open work on the dependency canvas."""

    item_open_requested = Signal(str)

    def __init__(self, scene, parent=None):
        super().__init__(scene, parent)
        self.setAccessibleName("PERT dependency network")
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)

    def mouseDoubleClickEvent(self, event):  # noqa: N802 -- Qt override.
        card = self.itemAt(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and isinstance(card, _PertCard) and card.node.available:
            event.accept()
            self.item_open_requested.emit(card.node.item_id)
            return
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event):  # noqa: N802 -- Qt override.
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            if delta:
                self.zoom(1.15 if delta > 0 else 1 / 1.15)
            event.accept()
            return
        super().wheelEvent(event)

    def zoom(self, factor):
        """! Adjust the visible scale while keeping the chart navigable."""
        current = self.transform().m11()
        target = min(2.5, max(0.28, current * factor))
        self.scale(target / current, target / current)

    def fit(self):
        """! Fit the chart or zoom to its minimum scale on larger schedules."""
        bounds = self.scene().sceneRect()
        if bounds.isEmpty():
            return
        self.fitInView(bounds, Qt.AspectRatioMode.KeepAspectRatio)
        self.zoom(1)
        self.centerOn(bounds.center())

    def drawBackground(self, painter, rect):  # noqa: N802 -- Qt override.
        painter.fillRect(rect, self.palette().base())


class PertView(QWidget):
    """! Display project predecessors, expected durations, and critical paths."""

    item_open_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._plan = None
        self._scene = QGraphicsScene(self)
        self.chart = _PertCanvas(self._scene, self)
        self.chart.item_open_requested.connect(self.item_open_requested.emit)
        self.details = QTreeWidget(self)
        self.details.setAccessibleName("PERT schedule table")
        configure_tree(self.details)
        self.details.setRootIsDecorated(False)
        self.details.setHeaderLabels(["Work item", "Predecessors", "Expected duration", "Earliest start", "Slack"])
        self.details.setColumnWidth(0, 190)
        self.details.setColumnWidth(2, 138)
        self.details.setColumnWidth(3, 108)
        self.details.setColumnWidth(4, 94)
        self.details.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.details.header().setStretchLastSection(False)
        self.details.itemActivated.connect(self._open_table_item)

        self._surfaces = QStackedWidget(self)
        self._surfaces.addWidget(self.chart)
        self._surfaces.addWidget(self.details)
        self.summary = text_label(role="muted")
        self.summary.setWordWrap(True)
        self._show_table = button("Table")
        self._show_table.setCheckable(True)
        self._show_table.setToolTip("Show predecessors and timings in a table")
        self._show_table.toggled.connect(self._toggle_table)

        toolbar = QHBoxLayout()
        toolbar.addWidget(self.summary, 1)
        self._chart_controls = QWidget(self)
        chart_controls = QHBoxLayout(self._chart_controls)
        chart_controls.setContentsMargins(0, 0, 0, 0)
        for text, purpose, command in (
            ("Fit", "Fit PERT chart", self.chart.fit),
            ("−", "Zoom out", lambda: self.chart.zoom(1 / 1.2)),
            ("+", "Zoom in", lambda: self.chart.zoom(1.2)),
        ):
            control = button(text)
            control.setAccessibleName(purpose)
            control.setToolTip(purpose)
            control.clicked.connect(command)
            chart_controls.addWidget(control)
        toolbar.addWidget(self._chart_controls)
        toolbar.addWidget(self._show_table)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.addLayout(toolbar)
        layout.addWidget(self._surfaces, 1)

    def _toggle_table(self, visible):
        self._surfaces.setCurrentWidget(self.details if visible else self.chart)
        self._chart_controls.setVisible(not visible)

    def refresh(self, items, by_id):
        """! Recalculate the network for the supplied project scope.

        @param items Work records in the project whose schedule is visible.
        @param by_id Complete lookup for prerequisites inside and outside the project.
        """
        plan = build_pert_plan(items, by_id)
        if plan == self._plan:
            return
        existing_ids = {node.item_id for node in self._plan.nodes} if self._plan else set()
        new_scope = bool(existing_ids) and existing_ids.isdisjoint(node.item_id for node in plan.nodes)
        self._plan = plan
        if new_scope:
            self.chart.resetTransform()
        self._rebuild_chart()
        if new_scope:
            self.chart.horizontalScrollBar().setValue(0)
            self.chart.verticalScrollBar().setValue(0)
        self._rebuild_details()
        self._chart_controls.setEnabled(bool(plan.nodes))
        self._show_table.setEnabled(bool(plan.nodes))
        if not plan.nodes:
            self._show_table.setChecked(False)
        self.summary.setText(self._summary_text())

    def _summary_text(self):
        plan = self._plan
        if not plan.nodes:
            return "Add work to see its dependencies and estimated duration."
        if plan.cyclic:
            return "Circular dependencies prevent schedule calculations."
        if not plan.links:
            text = "No predecessors linked. Open a work item to set predecessors."
            if plan.duration_units is not None:
                text += f" Longest independent item takes {_days(plan.duration_units)}."
            return text
        if plan.duration_units is not None:
            return f"Expected duration {_days(plan.duration_units)} · Critical path highlighted"
        missing = sum(not node.external and node.duration_units is None for node in plan.nodes)
        outside = sum(node.external for node in plan.nodes)
        reasons = []
        if missing:
            reasons.append(f"{missing} {'item needs' if missing == 1 else 'items need'} a duration")
        if outside:
            reasons.append(f"{outside} external {'prerequisite' if outside == 1 else 'prerequisites'}")
        return "Critical path unavailable · " + " · ".join(reasons)

    def _rebuild_chart(self):
        chart = self.chart
        previous_scroll = chart.horizontalScrollBar().value(), chart.verticalScrollBar().value()
        self._scene.clear()
        rows = defaultdict(int)
        cards = {}
        predecessors = defaultdict(list)
        for link in self._plan.links:
            predecessors[link.target_id].append(link.source_id)
        names = {node.item_id: self._node_name(node) for node in self._plan.nodes}
        for node in self._plan.nodes:
            card = _PertCard(node, [names[item_id] for item_id in predecessors[node.item_id]])
            card.setPos(node.level * (_CARD_WIDTH + _COLUMN_GAP), rows[node.level] * (_CARD_HEIGHT + _ROW_GAP))
            rows[node.level] += 1
            self._scene.addItem(card)
            cards[node.item_id] = card
        jump_lane = 0
        for link in self._plan.links:
            source = cards[link.source_id]
            target = cards[link.target_id]
            hop_y = None
            if target.node.level > source.node.level + 1:
                # Route links over intervening columns so their cards cannot hide the relation.
                hop_y = -16 - 9 * (jump_lane % 8)
                jump_lane += 1
            self._add_arrow(source, target, link.critical, hop_y)
        bounds = self._scene.itemsBoundingRect().adjusted(-24, -24, 24, 24) if cards else QRectF()
        self._scene.setSceneRect(bounds)
        chart.horizontalScrollBar().setValue(previous_scroll[0])
        chart.verticalScrollBar().setValue(previous_scroll[1])

    def _add_arrow(self, source, target, critical, hop_y):
        start = source.pos() + QPointF(_CARD_WIDTH, _CARD_HEIGHT / 2)
        end = target.pos() + QPointF(-1, _CARD_HEIGHT / 2)
        bend = max(36, (end.x() - start.x()) / 2)
        shape = QPainterPath(start)
        if hop_y is None:
            shape.cubicTo(start + QPointF(bend, 0), end - QPointF(bend, 0), end)
        else:
            from_x, to_x = start.x() + 19, end.x() - 19
            shape.lineTo(from_x, start.y())
            shape.lineTo(from_x, hop_y)
            shape.lineTo(to_x, hop_y)
            shape.lineTo(to_x, end.y())
            shape.lineTo(end)
        palette = self.palette()
        color = palette.link().color() if critical else palette.placeholderText().color()
        pen = QPen(color, 2.3 if critical else 1.4)
        if source.node.external:
            pen.setStyle(Qt.PenStyle.DashLine)
        self._scene.addPath(shape, pen)
        arrow_head = QPolygonF([end, end + QPointF(-9, -4), end + QPointF(-9, 4)])
        self._scene.addPolygon(arrow_head, QPen(Qt.PenStyle.NoPen), QBrush(color))

    def _rebuild_details(self):
        predecessors = defaultdict(list)
        for edge in self._plan.links:
            predecessors[edge.target_id].append(edge.source_id)
        names = {node.item_id: self._node_name(node) for node in self._plan.nodes}
        current = item_identity(self.details.currentItem())
        self.details.clear()
        for node in self._plan.nodes:
            source_names = ", ".join(names[source] for source in predecessors[node.item_id])
            row = QTreeWidgetItem(self.details, [
                names[node.item_id], source_names or "None", _duration_label(node),
                _days(node.start_units) if node.start_units is not None else "—",
                _slack_label(node) or "—",
            ])
            row.setToolTip(0, names[node.item_id])
            row.setToolTip(1, source_names)
            if node.available:
                row.setData(0, ITEM_ID, node.item_id)
            if node.item_id == current:
                self.details.setCurrentItem(row)

    @staticmethod
    def _node_name(node):
        return " · ".join(filter(None, (node.key, node.title)))

    def _open_table_item(self, row, _column):
        item_id = item_identity(row)
        if item_id:
            self.item_open_requested.emit(item_id)

    def changeEvent(self, event):  # noqa: N802 -- Qt override.
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange and getattr(self, "_plan", None) is not None:
            self._rebuild_chart()
