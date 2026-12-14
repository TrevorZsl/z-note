"""悬停提示、右键菜单和对话框。"""
from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QDialog, QWidget

from . import platform
from .visibility import fade

NOTE_BG, NOTE_BORDER = QColor("#FFFFFF"), QColor("#DFE2E6")
_ui = {"families": [], "dpi": 96}


def set_ui_font(families, dpi):
    _ui.update(families=families, dpi=dpi)


def ui_font(points, bold=False):
    font = QFont(_ui["families"])
    font.setPixelSize(round(points * _ui["dpi"] / 72))
    font.setBold(bold)
    return font


class Tooltip(QObject):
    """悬停片刻后出现的圆角小提示，全局同一时间只显示一个。"""
    _current = None

    def __init__(self, widget, get_text):
        super().__init__(widget)
        self._widget, self._get_text = widget, get_text
        self._delay = QTimer(self, singleShot=True, interval=500, timeout=self._show)
        widget.installEventFilter(self)

    def eventFilter(self, _widget, event):
        kind = event.type()
        if kind == QEvent.Type.Enter:
            self._delay.start()
        elif kind in (QEvent.Type.Leave, QEvent.Type.MouseButtonPress, QEvent.Type.Hide):
            self._delay.stop()
            self.hide()
        return False

    @staticmethod
    def hide():
        tip, Tooltip._current = Tooltip._current, None
        if tip is not None:
            tip.hide()
            tip.deleteLater()

    def _show(self):
        self.hide()
        text = self._get_text()
        if text:
            Tooltip._current = _Tip(self._widget, text)


class SideTooltip(Tooltip):
    """收纳栏的提示：停留更久，出现在左侧，长标题换行。"""

    def __init__(self, widget, get_text, work_area):
        super().__init__(widget, get_text)
        self._delay.setInterval(800)
        self._work_area = work_area

    def start(self):
        self._delay.start()

    def cancel(self):
        self._delay.stop()
        if Tooltip._current is not None and Tooltip._current.source is self._widget:
            self.hide()

    def _show(self):
        text = self._get_text()
        if text:
            self.show_for(self._widget, text, self._work_area())

    @staticmethod
    def show_for(widget, text, work):
        Tooltip.hide()
        Tooltip._current = _Tip(widget, text, work)


class _Tip(QWidget):
    def __init__(self, widget, text, work=None):
        """work：工作区 (左, 上, 右, 下)，给出时用收纳栏的左侧摆放方式。"""
        Flag = Qt.WindowType
        super().__init__(None, Flag.ToolTip | Flag.FramelessWindowHint | Flag.WindowStaysOnTopHint
                         | Flag.WindowTransparentForInput | Flag.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._text, self.source = text, widget
        self._flags = Qt.AlignmentFlag.AlignCenter
        self.setFont(ui_font(9))
        if work is not None:
            self._flags |= Qt.TextFlag.TextWrapAnywhere
            self._place_beside(widget.geometry(), work)
            self.show()
            return
        width, height = QFontMetrics(self.font()).horizontalAdvance(text) + 24, 30
        origin = widget.mapToGlobal(QPoint())
        x = max(4, origin.x() + widget.width() // 2 - width // 2)
        y = origin.y() - height - 6
        if y < 0:
            y = origin.y() + widget.height() + 6
        self.setGeometry(x, y, width, height)
        self.show()

    def _place_beside(self, anchor, work):
        work_left, work_top, work_right, work_bottom = work
        limit = max(1, min(480, work_right - work_left - 48))
        text = QFontMetrics(self.font()).boundingRect(QRect(0, 0, limit, 1 << 16), int(self._flags), self._text)
        width, height = text.width() + 26, max(30, text.height() + 12)
        x, y = anchor.x() - width - 8, anchor.y() + (anchor.height() - height) // 2
        if x < work_left + 8:
            x = min(work_right - width - 8, max(work_left + 8, anchor.x() - width + 40))
            y = anchor.y() - height - 6
            if y < work_top + 8:
                y = anchor.y() + anchor.height() + 6
        self.setGeometry(x, min(work_bottom - height - 8, max(work_top + 8, y)), width, height)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#D9DCE1"), 1))
        painter.setBrush(NOTE_BG)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5), 7.5, 7.5)
        painter.setPen(QColor("#3A3F46"))
        painter.drawText(self.rect().adjusted(12, 0, -12, 0) if self._flags & Qt.TextFlag.TextWrapAnywhere
                         else self.rect(), int(self._flags), self._text)


class ContextMenu(QWidget):
    """圆角右键菜单。actions 是 [(文字, 操作)]，shortcuts 把序号对应到右侧的快捷键文字。

    compact：书签用的单项小菜单，右缘贴在 position 左侧并垂直居中；
    在菜单外再次右键时关闭，并把位置交给 on_right_click。
    """

    def __init__(self, position, actions, shortcuts, parent, *, compact=False, on_right_click=None, closed=None):
        Flag = Qt.WindowType
        super().__init__(parent, Flag.Popup | Flag.FramelessWindowHint | Flag.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setMouseTracking(True)
        self._actions, self._shortcuts, self._selected = actions, shortcuts, None
        self._on_right_click, self._closed = on_right_click, closed
        self._right_pressed = False
        self.setFont(ui_font(10))
        metrics = QFontMetrics(self.font())
        measure = metrics.horizontalAdvance
        least, least_row, side, padding = (0, 0, 36, 8) if compact else (184, 34, 44, 12)
        width = max(least, max(measure(label) + (measure(shortcuts[i]) + 32 if i in shortcuts else 0)
                             for i, (label, _) in enumerate(actions)) + side)
        self._row = max(least_row, metrics.height() + padding)
        self.resize(width, 16 + self._row * len(actions) + self._lift(len(actions) - 1))
        platform.round_window(self)
        if compact:
            position = QPoint(max(0, position.x() - width), max(0, position.y() - self.height() // 2))
        area = self.screen().virtualGeometry()
        self.move(min(position.x(), area.right() + 1 - width),
                  min(position.y(), area.bottom() + 1 - self.height()))
        self.show()

    @staticmethod
    def _lift(index):
        return 9 * max(0, index - 1)    # 第 3 项起每跨一组（上方有分隔线）下移 9px

    def _top(self, index):
        return 8 + index * self._row + self._lift(index)

    def _at(self, point):
        return next((i for i in range(len(self._actions)) if 5 <= point.x() < self.width() - 5
                     and self._top(i) <= point.y() < self._top(i) + self._row), None)

    def _select(self, index):
        if index is not None and index != self._selected:
            self._selected = index
            self.update()

    def _activate(self, index):
        action = self._actions[index][1]
        self.close()
        action()

    def mouseMoveEvent(self, event):
        self._select(self._at(event.position()))

    def mousePressEvent(self, event):
        index = self._at(event.position())
        if event.button() == Qt.MouseButton.LeftButton and index is not None:
            self._activate(index)
        elif event.button() == Qt.MouseButton.RightButton and self._on_right_click:
            self._right_pressed = True  # 松开时再关闭；按下就关闭，Qt 会把这次按下转给下面的书签
        else:
            self.close()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton and self._right_pressed:
            self.close()
            self._on_right_click(event.globalPosition().toPoint())

    def closeEvent(self, event):
        if self._closed:
            closed, self._closed = self._closed, None
            closed()

    def keyPressEvent(self, event):
        Key, count = Qt.Key, len(self._actions)
        if event.key() in (Key.Key_Down, Key.Key_Up):
            step = 1 if event.key() == Key.Key_Down else -1
            self._select((self._selected + step) % count if self._selected is not None
                         else 0 if step > 0 else count - 1)
        elif event.key() in (Key.Key_Return, Key.Key_Enter, Key.Key_Space):
            self._activate(self._selected or 0)
        elif event.key() == Key.Key_Escape:
            self.close()

    def paintEvent(self, event):
        Align = Qt.AlignmentFlag
        painter = QPainter(self)
        painter.fillRect(self.rect(), NOTE_BG)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for i, (label, _) in enumerate(self._actions):
            top = self._top(i)
            if i == self._selected:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#F2F3F5"))
                painter.drawRoundedRect(QRectF(5, top, self.width() - 10, self._row), 7, 7)
            area = QRect(18, top, self.width() - 36, self._row)
            painter.setPen(QColor("#2B2F36"))
            painter.drawText(area, Align.AlignVCenter | Align.AlignLeft, label)
            if i in self._shortcuts:
                painter.setPen(QColor("#6B7280"))
                painter.drawText(area, Align.AlignVCenter | Align.AlignRight, self._shortcuts[i])
        for i in (1, 2):
            if i + 1 < len(self._actions):
                painter.fillRect(14, self._top(i) + self._row + 4, self.width() - 28, 1, QColor("#E2E4E8"))


class _DialogButton(QWidget):
    def __init__(self, text, primary, pressed, parent):
        super().__init__(parent)
        self._text, self._primary, self._pressed = text, primary, pressed
        self.setFont(ui_font(10))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        metrics = QFontMetrics(self.font())
        self.resize(max(76, metrics.horizontalAdvance(text) + 32), metrics.height() + 14)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self._pressed()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(NOTE_BORDER, 1))
        painter.setBrush(QColor("#E9EDF2") if self._primary else NOTE_BG)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 8, 8)
        painter.setPen(QColor("#1F2328" if self._primary else "#475569"))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._text)


class MessageBox(QDialog):
    """代替系统消息框：圆角白底、浅灰边框按钮、淡入淡出。"""
    _flags = int(Qt.TextFlag.TextWordWrap) | int(Qt.AlignmentFlag.AlignLeft)

    def __init__(self, title, message, buttons, parent=None):
        Flag = Qt.WindowType
        super().__init__(parent, Flag.Dialog | Flag.FramelessWindowHint | Flag.WindowStaysOnTopHint)
        self._title, self._message = title, message
        self.choice, self._closing = None, False
        width = round(340 * _ui["dpi"] / 96)
        self._title_rect = QRect(24, 20, width, QFontMetrics(ui_font(11, True)).height())
        self._message_rect = QFontMetrics(ui_font(10)).boundingRect(
            QRect(24, self._title_rect.bottom() + 11, width, 1 << 16), self._flags, message)
        self._message_rect.setWidth(width)
        y, right = self._message_rect.bottom() + 19, 24 + width
        for index, text in enumerate(buttons):
            button = _DialogButton(text, index == 0, lambda i=index: self._choose(i), self)
            button.move(right - button.width(), y)
            right -= button.width() + 8
        self.resize(width + 48, y + button.height() + 20)
        area = (parent.geometry() if parent is not None and parent.isVisible()
                else self.screen().availableGeometry())
        self.move(area.center() - self.rect().center())
        platform.round_window(self)
        self.setWindowOpacity(0)

    @classmethod
    def ask(cls, title, message, buttons=("知道了",), parent=None):
        """返回所选按钮的序号；按 Esc 返回 None。"""
        box = cls(title, message, buttons, parent)
        box.exec()
        box.deleteLater()
        return box.choice

    def showEvent(self, event):
        fade(self, 1)

    def _choose(self, index):
        if not self._closing:
            self._closing, self.choice = True, index
            fade(self, 0, lambda: self.done(0))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._choose(None)
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._choose(0)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), NOTE_BG)
        painter.setPen(QColor("#1F2328"))
        painter.setFont(ui_font(11, True))
        painter.drawText(self._title_rect, Qt.AlignmentFlag.AlignLeft, self._title)
        painter.setPen(QColor("#2B2F36"))
        painter.setFont(ui_font(10))
        painter.drawText(self._message_rect, self._flags, self._message)
