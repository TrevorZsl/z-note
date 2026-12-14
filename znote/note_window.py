"""便签窗口：工具栏、正文、底栏和四边八向拉伸。"""
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QWidget

from . import platform
from .editor import NoteEditor
from .widgets import ToolButton, VerticalThumb, load_icon

BACKGROUND, BORDER = QColor("#FFFFFF"), QColor("#DFE2E6")
RADIUS = 20
EDGE = 7              # 窗口边缘可拖拽调大小的宽度
CORNER = RADIUS + 4   # 四角斜向拉伸热区
INSET = RADIUS + 4
MIN_WIDTH, MIN_HEIGHT = 280, 230


class TitleChip(QWidget):
    def __init__(self, note, font, parent):
        super().__init__(parent)
        self.note = note
        self.setFont(font)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def fit(self, maximum):
        metrics = QFontMetrics(self.font())
        text = self.note.get("title") or "无标题"
        self.resize(min(maximum, max(44, metrics.horizontalAdvance(text) + 36)), max(28, metrics.height() + 12))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#E2E4E8"), 1))
        painter.setBrush(BACKGROUND)
        radius = min(11, self.height() // 2)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), radius, radius)
        title = self.note.get("title", "")
        text = title or "无标题"
        metrics = QFontMetrics(self.font())
        if metrics.horizontalAdvance(text) > self.width() - 36:
            while text and metrics.horizontalAdvance(text + "…") > self.width() - 36:
                text = text[:-1]
            text += "…"
        painter.setPen(QColor("#1F2328" if title else "#A9AFB6"))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, text)


class AddPill(QWidget):
    def __init__(self, pressed, parent):
        super().__init__(parent)
        self._pressed, self._down = pressed, False
        self._icon = load_icon("plus", 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._down = True  # 短暂加深再回弹
            QTimer.singleShot(120, self, self._release)
            self.update()
            self._pressed()

    def _release(self):
        self._down = False
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#5B6472"), 2.5))
        painter.setBrush(QColor("#EFF1F3") if self._down else BACKGROUND)
        width, height = self.width(), self.height()
        painter.drawRoundedRect(QRectF(2.25, 2.25, width - 5.25, height - 4.25), 9.75, 9.75)
        painter.drawPixmap(QPoint(round((width - 26) / 2), round((height - 26) / 2)), self._icon)


class NoteWindow(QWidget):
    def __init__(self, note, style, *, changed=lambda: None, close=None):
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.note, self._changed = note, changed
        self.setMouseTracking(True)
        self.setMinimumSize(MIN_WIDTH, MIN_HEIGHT)
        self.setWindowOpacity(note["opacity"])

        title_font = QFont(style.font)
        title_font.setPixelSize(round(10 * style.dpi / 72))
        title_font.setBold(True)
        self._small = QFont(style.font)
        self._small.setPixelSize(round(9 * style.dpi / 72))

        self.buttons = {name: ToolButton(name, self) for name in
                        ("pin", "arrow-down-to-line", "columns-2", "trash", "plus", "minus")}
        self.chip = TitleChip(note, title_font, self)
        self.editor = NoteEditor(note, "lines", style, self, animations=platform.animations_enabled)
        self.thumb = VerticalThumb(self.editor, self)
        self.pill = AddPill(self.editor.add_todo, self)
        self.editor.edited.connect(self._edited)
        self.editor.scrolled.connect(self.thumb.update)
        self.editor.revealed.connect(self.thumb.reveal)
        self.buttons["pin"].set_active(note["z"] == "top")
        self.buttons["minus"].clicked.connect(close or self.close)
        self._grab = None   # 拖动或拉伸：(起始矩形, 起始指针, 边)
        self._frame = None  # 拉伸期间的显示层

        platform.prepare_window(self)
        self.setGeometry(note["x"], note["y"], note["w"], note["h"])

    def nativeEvent(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            result = platform.window_message(message)
            if result is not None:
                return True, result
        return False, 0

    # ---- 布局 ----
    def _edited(self):
        self.update()
        self._changed()

    def resizeEvent(self, event):
        width, height = self.width(), self.height()
        # 左右按钮的位置沿用原来的间距。
        x = INSET + 3
        for name, gap in (("pin", 4), ("arrow-down-to-line", 10)):
            self.buttons[name].move(x, 15)
            x += 30 + gap
        right = width - INSET - 8
        for name, gap in (("minus", 7), ("plus", 10), ("trash", 10)):
            right -= 30
            self.buttons[name].move(right, 15)
            right -= gap
        self.chip.fit(max(22, right - x - 41))
        # 极窄时由双栏按钮让出位置，其余按钮始终完整。
        columns = max(right - 30, x + self.chip.width() + 13)
        self.buttons["columns-2"].setGeometry(columns, 15, max(0, right - columns), 30)
        toolbar = max(48, self.chip.height())
        self.chip.move(x, 6 + (toolbar - self.chip.height()) // 2)
        text_y = toolbar + 12

        long_label, done_label = self._footer_texts()
        metrics = QFontMetrics(self._small)
        status = metrics.horizontalAdvance(long_label)
        edge = max(12, min(24, round(width * .06)))
        available = width - 2 * edge
        label = max(status, metrics.horizontalAdvance(done_label))
        if available - 2 * label - 20 < 64:
            label = max(status, metrics.horizontalAdvance("清除完成"))
        self._short_clear = available - 2 * max(status, metrics.horizontalAdvance("清除已完成")) - 20 < 64
        gap = min(10, max(6, (available - 2 * label - 36) // 2))
        pill_width = min(112, max(36, available - 2 * label - 2 * gap))
        pill_height = min(max(36, self.chip.height()), pill_width - 4)
        bar_y = height - 18 - pill_height
        self.pill.setGeometry((width - pill_width) // 2, bar_y + 8, pill_width, pill_height)
        body = max(20, bar_y - text_y)
        self.editor.setGeometry(INSET, text_y, width - 2 * INSET, body)
        self.thumb.setGeometry(width - RADIUS - 10, text_y + 4, 8, max(12, body - 8))
        self.thumb.raise_()

    def _footer_texts(self):
        todos = [line for line in self.note["lines"] if line["type"] == "todo"]
        done = sum(line["checked"] for line in todos)
        return (f"待办 {done}/{len(todos)}" if todos else ""), "清除已完成"

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), BACKGROUND)
        painter.setPen(BORDER)
        painter.drawRect(0, 0, self.width() - 1, self.height() - 1)
        status, clear = self._footer_texts()
        painter.setFont(self._small)
        pill = self.pill.geometry()
        painter.setPen(QColor("#666D75"))
        painter.drawText(QRect(0, pill.y(), pill.x(), pill.height()), Qt.AlignmentFlag.AlignCenter, status)
        done = any(line["type"] == "todo" and line["checked"] for line in self.note["lines"])
        painter.setPen(QColor("#6F7780" if done else "#A9AFB6"))
        painter.drawText(QRect(pill.right() + 1, pill.y(), self.width() - pill.right() - 1, pill.height()),
                         Qt.AlignmentFlag.AlignCenter, "清除完成" if self._short_clear else clear)

    # ---- 移动与拉伸 ----
    def _edges(self, point):
        x, y, width, height = point.x(), point.y(), self.width(), self.height()
        left, right, top, bottom = x < EDGE, x > width - EDGE, y < EDGE, y > height - EDGE
        if (x < CORNER or x > width - CORNER) and (y < CORNER or y > height - CORNER):
            left, right, top, bottom = x < width / 2, x >= width / 2, y < height / 2, y >= height / 2
        return left, right, top, bottom

    def _update_cursor(self, point):
        left, right, top, bottom = self._edges(point)
        Shape = Qt.CursorShape
        if (left and top) or (right and bottom):
            shape = Shape.SizeFDiagCursor
        elif (left and bottom) or (right and top):
            shape = Shape.SizeBDiagCursor
        elif left or right:
            shape = Shape.SizeHorCursor
        elif top or bottom:
            shape = Shape.SizeVerCursor
        else:
            shape = Shape.SizeAllCursor
        if self.cursor().shape() != shape:
            self.setCursor(shape)

    @staticmethod
    def resized(rect, dx, dy, edges):
        """按拖动距离算新矩形；对侧边始终不动。"""
        left, right, top, bottom = edges
        width = max(MIN_WIDTH, rect.width() + (dx if right else -dx if left else 0))
        height = max(MIN_HEIGHT, rect.height() + (dy if bottom else -dy if top else 0))
        return QRect(rect.x() + rect.width() - width if left else rect.x(),
                     rect.y() + rect.height() - height if top else rect.y(), width, height)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        edges = self._edges(event.position())
        self._grab = self.geometry(), event.globalPosition(), edges
        if any(edges):
            self.activateWindow()
            self.editor.finish_removal()
            self._frame = platform.ResizeFrame(self)

    def mouseMoveEvent(self, event):
        if self._grab is None:
            self._update_cursor(event.position())
            return
        if not event.buttons() & Qt.MouseButton.LeftButton:  # 松开发生在别处，没有收到
            self._end_grab()
            return
        rect, start, edges = self._grab
        delta: QPointF = event.globalPosition() - start
        dx, dy = round(delta.x()), round(delta.y())
        if self._frame is None:
            self.move(rect.x() + dx, rect.y() + dy)
            return
        target = self.resized(rect, dx, dy, edges)
        if target != self.geometry():
            self.setGeometry(target)
            self._frame.show_frame(target)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._end_grab()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self._frame is not None:
            self.setGeometry(self._grab[0])
            self._frame.show_frame(self._grab[0])
            self._end_grab()

    def _end_grab(self):
        if self._grab is None:
            return
        self._grab = None
        if self._frame is not None:
            frame, self._frame = self._frame, None
            frame.finish()
        rect = self.geometry()
        self.note.update(x=rect.x(), y=rect.y(), w=rect.width(), h=rect.height())
        self._changed()
