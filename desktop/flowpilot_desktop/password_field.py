"""! Reusable Qt password entry with an inline visibility button."""

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QToolButton


class _EyeButton(QToolButton):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(self.width() / 2, self.height() / 2)
        painter.setPen(QPen(self.palette().buttonText().color(), 1.5, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))

        outline = QPainterPath(QPointF(-8, 0))
        outline.cubicTo(-4, -6, 4, -6, 8, 0)
        outline.cubicTo(4, 6, -4, 6, -8, 0)
        painter.drawPath(outline)
        painter.drawEllipse(QPointF(0, 0), 2, 2)
        if self.isChecked():
            painter.drawLine(QPointF(-8, -6), QPointF(8, 6))
        painter.end()


class PasswordField(QLineEdit):
    """! Mask a password by default and let the user reveal it with an inline eye.

    @param label Accessible name for the input.
    @param max_length Maximum number of characters accepted by the input.
    @param parent Optional Qt parent widget.
    """

    _BUTTON_WIDTH = 28
    _INSET = 2

    def __init__(self, label, *, max_length=256, parent=None):
        super().__init__(parent)
        self.setAccessibleName(label)
        self.setMaxLength(max_length)
        self.setMinimumHeight(26)

        self._eye = _EyeButton(self)
        self._eye.setFixedWidth(self._BUTTON_WIDTH)
        self._eye.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._eye.setCheckable(True)
        self._eye.setStyleSheet("""
            QToolButton {
                background: transparent; border: 1px solid transparent;
                border-radius: 4px; padding: 0; min-height: 0;
            }
            QToolButton:hover { background: palette(alternate-base); }
            QToolButton:focus { border-color: palette(link); }
        """)
        self._eye.toggled.connect(self._set_revealed)

        row = QHBoxLayout(self)
        row.setContentsMargins(self._INSET, self._INSET, self._INSET, self._INSET)
        row.addStretch()
        row.addWidget(self._eye)
        self._reserve_button_space()
        self._set_revealed(False)

    def mask(self):
        """! Restore masked entry after the field changes sign-in context."""
        self._eye.setChecked(False)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LayoutDirectionChange:
            self._reserve_button_space()

    def _reserve_button_space(self):
        margin = self._BUTTON_WIDTH + self._INSET
        if self.isRightToLeft():
            self.setTextMargins(margin, 0, 0, 0)
        else:
            self.setTextMargins(0, 0, margin, 0)

    def _set_revealed(self, revealed):
        self.setEchoMode(QLineEdit.EchoMode.Normal if revealed else QLineEdit.EchoMode.Password)
        action = "Hide password" if revealed else "Show password"
        self._eye.setAccessibleName(action)
        self._eye.setToolTip(action)
