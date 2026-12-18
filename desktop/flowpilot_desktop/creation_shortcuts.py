"""! Compact, theme-aware shortcuts for existing workspace and project actions."""

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QIconEngine, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QToolButton


class _CreateIcon(QIconEngine):
    """! Draw a workspace grid or project folder at the requested display scale."""

    def __init__(self, workspace):
        super().__init__()
        self.workspace = workspace

    def clone(self):
        return _CreateIcon(self.workspace)

    def pixmap(self, size, mode, state):
        image = QPixmap(size)
        image.fill(Qt.GlobalColor.transparent)
        with QPainter(image) as painter:
            self.paint(painter, image.rect(), mode, state)
        return image

    def paint(self, painter, rect, mode, state):
        palette = QApplication.palette()
        disabled = mode == QIcon.Mode.Disabled
        group = QPalette.ColorGroup.Disabled if disabled else QPalette.ColorGroup.Active
        ink = palette.color(group, QPalette.ColorRole.ButtonText)
        pen = QPen(ink, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(rect.topLeft())
        painter.scale(rect.width() / 24, rect.height() / 24)
        painter.setPen(pen)
        if self.workspace:
            for x, y in ((3, 3), (14, 3), (3, 14)):
                painter.drawRoundedRect(QRectF(x, y, 7, 7), 1.5, 1.5)
            painter.translate(17.5, 17.5)
        else:
            folder = QPainterPath()
            folder.moveTo(2, 6)
            folder.quadTo(2, 4, 4, 4)
            folder.lineTo(9, 4)
            folder.lineTo(12, 7)
            folder.lineTo(20, 7)
            folder.quadTo(22, 7, 22, 9)
            folder.lineTo(22, 18)
            folder.quadTo(22, 20, 20, 20)
            folder.lineTo(4, 20)
            folder.quadTo(2, 20, 2, 18)
            folder.closeSubpath()
            painter.drawPath(folder)
            painter.translate(12, 13.5)
        pen.setColor(ink if disabled else palette.link().color())
        pen.setWidthF(2.2)
        painter.setPen(pen)
        painter.drawLine(-3, 0, 3, 0)
        painter.drawLine(0, -3, 0, 3)
        painter.restore()


def add_creation_shortcuts(layout, workspace_action, project_action):
    """! Bind compact buttons to the same actions and permissions as their menus.

    @param layout Destination horizontal layout in the host toolbar.
    @param workspace_action Optional action for creating a local workspace.
    @param project_action Action for creating a project in the current workspace.
    """
    layout.setSpacing(4)
    for action, name in ((workspace_action, "createWorkspaceShortcut"), (project_action, "createProjectShortcut")):
        if action is None:
            continue
        label = action.text().rstrip("…")
        action.setIconVisibleInMenu(False)
        action.setIcon(QIcon(_CreateIcon(action is workspace_action)))
        action.setToolTip(label)
        control = QToolButton()
        control.setObjectName(name)
        control.setDefaultAction(action)
        control.setAccessibleName(label)
        control.setIconSize(QSize(22, 22))
        control.setFixedSize(36, 37)
        layout.addWidget(control)
