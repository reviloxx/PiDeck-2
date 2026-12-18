"""Small painted symbols that need no icon font and follow the text color."""

from enum import Enum

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPaintEvent, QPainter, QPainterPath, QPalette, QPen
from PySide6.QtWidgets import QWidget

from .scaling import set_design_size

_SIZE = 26
_BARS = 4


class Glyph(Enum):
    """Symbols used in list rows."""

    LOCK = "lock"
    CHECK = "check"
    SIGNAL = "signal"


def signal_level(percent: int) -> int:
    """Return how many of the four signal bars are filled, at least one."""
    return max(1, min(_BARS, (percent + 24) // 25))


class GlyphLabel(QWidget):
    """Paint one symbol; ``level`` selects the filled bars of the signal symbol."""

    def __init__(
        self, glyph: Glyph, description: str, parent: QWidget | None = None, *, level: int = _BARS,
    ) -> None:
        """Create a fixed-size symbol with an accessible description."""
        super().__init__(parent)
        self.glyph = glyph
        self.level = level
        self.setObjectName("glyph")
        self.setAccessibleName(description)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        set_design_size(self, width=_SIZE, height=_SIZE)

    def paintEvent(self, event: QPaintEvent) -> None:
        """Paint in a 24-unit box scaled to the widget."""
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(self.width() / 24, self.height() / 24)
        color = self.palette().color(QPalette.ColorRole.WindowText)
        pen = QPen(color, 2.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        if self.glyph is Glyph.CHECK:
            painter.setPen(pen)
            painter.drawPolyline([QPointF(4, 13), QPointF(9.5, 18.5), QPointF(20, 6.5)])
        elif self.glyph is Glyph.LOCK:
            painter.setPen(pen)
            shackle = QPainterPath(QPointF(8, 11))
            shackle.lineTo(8, 8)
            shackle.arcTo(QRectF(8, 4, 8, 8), 180, -180)
            shackle.lineTo(16, 11)
            painter.drawPath(shackle)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(5, 10.5, 14, 10.5), 2.5, 2.5)
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            for bar in range(_BARS):
                color.setAlphaF(1.0 if bar < self.level else 0.25)
                painter.setBrush(color)
                height = 5 + bar * 5
                painter.drawRoundedRect(QRectF(1.5 + bar * 5.6, 22 - height, 4, height), 1.2, 1.2)
