"""便签、设置和回收站共用的小控件。"""
from pathlib import Path
import sys

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPixmap
from PySide6.QtWidgets import QWidget

ICON_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / "assets" / "icons"


def load_icon(name, size=22, state="normal"):
    ratio = QGuiApplication.instance().devicePixelRatio()   # Windows 按物理像素绘制，始终为 1
    icon = QPixmap(str(ICON_DIR / f"{name}-{state}.png")).scaled(
        round(size * ratio), round(size * ratio), Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation)
    icon.setDevicePixelRatio(ratio)
    return icon


class ToolButton(QWidget):
    """圆角方形悬浮底 + Lucide 图标；置顶、置底激活时保留浅灰圆角底。"""
    clicked = Signal()

    def __init__(self, icon, parent=None, size=30):
        super().__init__(parent)
        self.resize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._normal = load_icon(icon)
        self._active_icon = load_icon(icon, state="active") if icon in (
            "pin", "arrow-down-to-line", "columns-2") else self._normal
        self._keeps_fill = icon in ("pin", "arrow-down-to-line")
        self._active = False

    def set_active(self, on):
        self._active = on
        self.update()

    def enterEvent(self, event):
        self.update()

    leaveEvent = enterEvent

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        fill = None
        if self._active:
            fill = QColor("#E5E9EF") if self._keeps_fill else None
        elif self.underMouse():
            fill = QColor("#EFEFEF")
        if fill:
            painter.setBrush(fill)
            painter.drawRoundedRect(QRectF(self.rect()), 7, 7)
        icon = self._active_icon if self._active else self._normal
        size = icon.deviceIndependentSize()
        painter.drawPixmap(QPointF((self.height() - size.width()) / 2, (self.height() - size.height()) / 2 + 1), icon)


class VerticalThumb(QWidget):
    """滚动滑块：滚动、悬停或拖动时出现，停下一秒后隐藏。"""

    def __init__(self, target, parent=None):
        super().__init__(parent)
        self.target = target
        self._shown = False
        self._offset = None
        self._hide = QTimer(self, singleShot=True, interval=1000, timeout=self._conceal)

    def _conceal(self):
        self._shown = False
        self.update()

    def reveal(self):
        if self.target.overflowing:
            self._shown = True
            self._schedule()
        self.update()

    def _schedule(self):
        if self.underMouse() or self._offset is not None:
            self._hide.stop()
        else:
            self._hide.start()

    def enterEvent(self, event):
        self.reveal()

    def leaveEvent(self, event):
        self._hide.start()

    def mousePressEvent(self, event):
        self._move(event.position().y())

    mouseMoveEvent = mousePressEvent

    def mouseReleaseEvent(self, event):
        self._offset = None
        self._schedule()

    def _move(self, y):
        if not self.target.overflowing:
            return
        self.target.stop_wheel()
        first, last = self.target.view_range()
        position = (y - 4) / max(1, self.height() - 8)
        if self._offset is None:
            self._offset = position - first if first <= position <= last else (last - first) / 2
        self.target.set_scroll((position - self._offset) * self.target.content_height)
        self.reveal()

    def wheelEvent(self, event):
        self.target.wheelEvent(event)

    def paintEvent(self, event):
        length = self.height() - 8
        if not self._shown or not self.target.overflowing or length < 1:
            return
        first, last = self.target.view_range()
        height = max(6, round((last - first) * length) + 6)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#A7B0BE"))
        painter.drawRoundedRect(QRectF(1, round(first * length) + 1, 6, height), 3, 3)
