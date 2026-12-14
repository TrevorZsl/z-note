"""设置和回收站窗口共用的外框、文字、勾选框和滚动区。"""
import time

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter
from PySide6.QtWidgets import QWidget

from . import motion, platform
from .editor import draw_checkbox
from .popups import NOTE_BG, NOTE_BORDER, Control, _ui, draw_rows, wrap
from .visibility import fade
from .widgets import VerticalThumb

INK, QUIET, TEXT, STRONG = "#6B7280", "#666D75", "#2B2F36", "#1F2328"
EDGE, CORNER = 7, 24    # 窗口边缘不响应拖动的宽度


def pointer_work_area():
    """鼠标所在显示器去掉任务栏后的范围。"""
    screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
    return screen.availableGeometry()


def ui_scale():
    return max(1, _ui["dpi"] / 96)


class Text(Control):
    """文字标签；pad 是文字与控件边缘的 (左右, 上下) 距离。给出 clicked 时可以点击。"""

    def __init__(self, parent, text, points=10, color=TEXT, *, bold=False, pad=(3, 3), clicked=None):
        self.text, self.color, self._pad, self.clicked = text, color, pad, clicked
        super().__init__(parent, points, bold)
        if clicked:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.fit()

    @property
    def natural(self):
        return self.metrics().horizontalAdvance(self.text) + 2 * self._pad[0]

    def fit(self, width=None):
        """给出 width 时在其中换行。"""
        self._rows = wrap(self.text, self.font(), (1 << 20) if width is None else width - 2 * self._pad[0])
        self.resize(self.natural if width is None else width,
                    len(self._rows) * self.metrics().height() + 2 * self._pad[1])
        self.update()

    def set_text(self, text, color=None):
        self.text, self.color = text, color or self.color
        self.fit()

    def mousePressEvent(self, event):
        if self.clicked and event.button() == Qt.MouseButton.LeftButton:
            self.clicked()
        else:
            event.ignore()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(QColor(self.color))
        draw_rows(painter, *self._pad, self._rows)


class CheckBox(Control):
    BOX = 22

    def __init__(self, parent, text, checked, changed):
        self.text, self.checked, self._changed = text, checked, changed
        super().__init__(parent, 10)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)

    def refont(self):
        super().refont()
        metrics = self.metrics()
        self.resize(self.BOX + metrics.horizontalAdvance(self.text) + 5, max(self.BOX + 4, metrics.height() + 8))

    def set_checked(self, checked):
        self.checked = checked
        self.update()

    def _toggle(self):
        self.set_checked(not self.checked)
        self._changed(self.checked)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._toggle()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Space:
            self._toggle()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        draw_checkbox(painter, QRectF(2, (self.height() - self.BOX) // 2, self.BOX, self.BOX), self.checked)
        painter.setPen(QColor(TEXT))
        painter.drawText(self.rect().adjusted(self.BOX + 3, 0, 0, 0),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text)


class _Thumb(VerticalThumb):
    """内容超出时一直显示的滑块。"""

    def __init__(self, target, parent):
        super().__init__(target, parent)
        self._shown = True

    def _conceal(self):
        pass


class ScrollView(QWidget):
    """按像素滚动的区域，滚轮手感与便签正文一致；滑块由使用者摆放。"""

    def __init__(self, parent, content=QWidget):
        super().__init__(parent)
        self.content = content(self)
        self.thumb = _Thumb(self, parent)
        self.scroll = 0
        self._remaining = self._time = 0.0
        self._wheel = QTimer(self, interval=motion.WHEEL_TICK_MS, timerType=Qt.TimerType.PreciseTimer,
                             timeout=self._step)

    @property
    def content_height(self):
        return self.content.height()

    @property
    def overflowing(self):
        return self.content_height > self.height()

    def view_range(self):
        return self.scroll / self.content_height, (self.scroll + self.height()) / self.content_height

    def set_scroll(self, y):
        self.scroll = max(0, min(round(y), self.content_height - self.height()))
        self.content.move(0, -self.scroll)
        self.thumb.update()

    def resize_content(self, height):
        self.content.resize(self.width(), max(1, height))
        self.set_scroll(self.scroll)

    def stop_wheel(self):
        self._wheel.stop()
        self._remaining = 0.0

    def wheelEvent(self, event):
        event.accept()
        if not self.overflowing:
            self.stop_wheel()
            return
        if not event.pixelDelta().isNull():   # 触控板自带惯性，直接跟手
            self.stop_wheel()
            self.set_scroll(self.scroll - event.pixelDelta().y())
            return
        distance = -event.angleDelta().y() / 120 * motion.WHEEL_POINTS * _ui["dpi"] / 72
        if distance * self._remaining < 0:
            self._remaining = 0.0   # 反向滚动时丢弃尚未走完的旧方向
        self._remaining += distance
        if not self._wheel.isActive():
            self._time = time.monotonic() - .016
            self._wheel.start()
            self._step()

    def _step(self):
        if abs(self._remaining) < 1:
            self._wheel.stop()      # 不足一像素的移动留给下次输入
            return
        now = time.monotonic()
        step = motion.wheel_step(self._remaining, now - self._time)
        self._time = now
        before = self.scroll
        self.set_scroll(before + step)
        self._remaining -= step
        if self.scroll == before:
            self.stop_wheel()       # 到顶或到底后不再积攒


class Panel(QWidget):
    """无边框固定大小的窗口：标题、最小化和关闭，空白处可拖动，淡入淡出。"""

    def __init__(self, app, title):
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.app = app
        self._grab = None
        self.setWindowTitle(f"z-note {title}")
        self.title = Text(self, title, 12, STRONG, bold=True)
        self.title.setCursor(platform.drag_cursor(Qt.CursorShape.SizeAllCursor))
        self.minimize_button = Text(self, "−", 17, INK, clicked=self.showMinimized)
        self.close_button = Text(self, "×", 17, INK, clicked=self.dismiss)
        self.setWindowOpacity(0)

    def place(self, width, height, area):
        """固定大小，放在工作区中央。"""
        self.setFixedSize(width, height)
        self.move(area.left() + (area.width() - width) // 2, area.top() + (area.height() - height) // 2)
        platform.round_window(self)

    def layout_header(self, left, right, top):
        """返回标题栏的下边缘。"""
        height = self.close_button.height()
        self.title.move(left, top + (height - self.title.height()) // 2)
        self.close_button.move(right - 2 - self.close_button.width(), top)
        self.minimize_button.move(self.close_button.x() - 10 - self.minimize_button.width(), top)
        return top + height

    def refont(self):
        """界面字体切换后更新全部文字，窗口大小不变。"""
        for control in self.findChildren(Control):
            control.refont()
            if isinstance(control, Text):
                control.fit()
        self.relayout()

    def relayout(self):
        raise NotImplementedError

    # ---- 显示与关闭 ----
    def present(self):
        if not self.isVisible() or self.isMinimized():
            self.setWindowOpacity(0)
            self.showNormal()
            self.repaint()
        fade(self, 1)
        platform.lift(self)
        platform.activate(self)
        self.activateWindow()

    def dismiss(self):
        fade(self, 0, self.dismissed)

    def dismissed(self):
        self.hide()

    def closeEvent(self, event):
        event.ignore()
        self.dismiss()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.dismiss()

    # ---- 拖动 ----
    def mousePressEvent(self, event):
        x, y = event.position().x(), event.position().y()
        width, height = self.width(), self.height()
        edge = not (EDGE <= x <= width - EDGE and EDGE <= y <= height - EDGE)
        corner = (x < CORNER or x > width - CORNER) and (y < CORNER or y > height - CORNER)
        if event.button() == Qt.MouseButton.LeftButton and not edge and not corner:
            self._grab = event.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, event):
        if self._grab is not None:
            self.move(event.globalPosition().toPoint() - self._grab)

    def mouseReleaseEvent(self, event):
        self._grab = None

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), NOTE_BG)
        painter.setPen(NOTE_BORDER)
        painter.drawRect(0, 0, self.width() - 1, self.height() - 1)
