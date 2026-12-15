"""一栏正文编辑器：自己排版、绘制和处理输入，文字、勾选框、删除线和选区同一次画完。

不用 QTextEdit：它的光标总在选区一端，也无法指定换行规则；便签需要选区含换行而光标留在本行，
并且任意字符处都能换行、“，。、”不落在行首。
"""
from bisect import bisect_right
import json
import time

from PySide6.QtCore import QMimeData, QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetrics, QFontMetricsF, QGuiApplication,
                           QKeySequence, QLinearGradient, QPainter, QPen, QTextLayout,
                           QTextOption)
from PySide6.QtWidgets import QApplication, QWidget

from . import hotkeys
from . import lines as ops
from . import motion, platform

BACKGROUND, TEXT = QColor("#FFFFFF"), QColor("#2B2F36")
SELECTION, STRIKE = QColor("#DCE7F3"), QColor("#505761")
HANDLE = QColor("#9198A2")
LINES_MIME = "application/x-z-note-lines"
PUNCTUATION = "，。、"
BODY_PAD_X, BODY_PAD_Y = 12, 10
GUTTER = 54                     # 右侧拖拽区
SPACE_ABOVE, SPACE_BELOW = 9, 10
CARET_WIDTH = 2
BLINK_ON, BLINK_OFF = 600, 300


def mix(a, b, t):
    a, b = QColor(a), QColor(b)
    return QColor(*(int(x * (1 - t) + y * t) for x, y in
                    zip((a.red(), a.green(), a.blue()), (b.red(), b.green(), b.blue()))))


def to_utf16(text, col):
    """Python 字符列 → Qt 的 UTF-16 位置。两种计数只在这里和 from_utf16 换算。"""
    return len(text[:col].encode("utf-16-le", "surrogatepass")) // 2


def from_utf16(text, index):
    col = 0
    while index > 0 and col < len(text):
        index -= 2 if text[col] > "\uffff" else 1
        col += 1
    return col


def selection_corner_pieces(rects, radius):
    """给选区轮廓的每个转角配圆角片。rects 是各显示行的选区 (左, 上, 右, 下)；
    返回 (x, y, 半径, top, left, concave)：凸角削在矩形内，凹角在矩形外侧补一道反向圆弧。"""
    pieces = []
    for i, (left, top, right, bottom) in enumerate(rects):
        cap = min(radius, (right - left) // 2, (bottom - top) // 2)
        for is_top in (True, False):
            edge = top if is_top else bottom
            neighbour = next((other for j, other in enumerate(rects) if j != i
                              and abs((other[3] if is_top else other[1]) - edge) <= 1
                              and other[0] < right and other[2] > left), None)
            for is_left in (True, False):
                if neighbour is None:
                    size, concave = cap, False
                else:
                    step = neighbour[0] - left if is_left else right - neighbour[2]
                    if abs(step) <= 1:
                        continue  # 与相邻行齐平，轮廓在这里是直线
                    concave = step < 0
                    size = min(radius, -step // 2) if concave else min(cap, step // 2)
                if size < 1:
                    continue
                if concave:
                    x = left - size if is_left else right
                else:
                    x = left if is_left else right - size
                pieces.append((x, top if is_top else bottom - size, size, is_top, is_left, concave))
    return pieces


def draw_checkbox(painter, rect, checked):
    size = rect.width()
    pen_width = max(5, round(size * .36)) / 4
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    pen = QPen(QColor("#596575" if checked else "#9EA8B5"), pen_width)
    pen.setCapStyle(Qt.PenCapStyle.FlatCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    inset = 1 + pen_width / 2
    radius = size * .25 - pen_width / 2
    painter.drawRoundedRect(rect.adjusted(inset, inset, -inset, -inset), radius, radius)
    if checked:
        painter.drawPolyline([rect.topLeft() + QPointF(size * x, size * y)
                              for x, y in ((.27, .51), (.44, .68), (.75, .34))])
    painter.restore()


class EditorStyle:
    """字体和由它推出的正文尺寸；一张便签的各栏共用。"""

    def __init__(self, families, points, dpi):
        self.dpi = dpi
        self.font = QFont(families)
        self.font.setPixelSize(round(points * dpi / 72))
        metrics = QFontMetrics(self.font)
        self.ascent, self.line_height = metrics.ascent(), metrics.height()
        self.space = max(1, metrics.horizontalAdvance(" "))
        self.check_size = max(18, round(self.ascent * 1.1))
        prefix = metrics.horizontalAdvance("  ")
        slot = self.check_size + 4 - max(0, 3 + prefix - round(self.check_size * .45))
        self.check_x = BODY_PAD_X + 3
        self.text_x = BODY_PAD_X
        self.todo_text_x = BODY_PAD_X + 1 + slot + prefix
        # 勾选框比文字高时，待办的首个显示行由它撑高。
        self.todo_line_height = max(self.line_height, self.check_size)
        self.strike = max(2, round(self.ascent * .12))
        self.wheel = motion.WHEEL_POINTS * dpi / 72
        self.fade = max(1, round(18 * dpi / 72))
        self.corner = max(2, round(3 * dpi / 96))
        self.option = QTextOption()
        self.option.setWrapMode(QTextOption.WrapMode.NoWrap)
        self.option.setTabStopDistance(8 * QFontMetricsF(self.font).horizontalAdvance("0"))

    def shape(self, text):
        layout = QTextLayout(text, self.font)
        layout.setTextOption(self.option)
        layout.beginLayout()
        line = layout.createLine()
        line.setLineWidth(1 << 22)
        if hotkeys.MAC:     # 中文来自更高的后备字体，按主字体的基线对齐，否则会比勾选框和删除线低
            line.setPosition(QPointF(0, self.ascent - line.ascent()))
        layout.endLayout()
        return layout


class Row:
    """一行便签的排版结果，只依赖文字、行类型和栏宽，可跨行复用。"""
    __slots__ = ("style", "text", "todo", "segments", "height", "natural", "width", "edges", "_shaped")

    def __init__(self, style, text, todo, width, previous=None):
        self.style, self.text, self.todo = style, text, todo
        self._shaped = {}
        if previous is not None:
            self.natural, self.width, self.edges = previous.natural, previous.width, previous.edges
        else:
            self.natural = style.shape(text)
            self.width = self.natural.lineAt(0).naturalTextWidth()
            self.edges = None   # 每个字符左边的位置，第一次换行时才算
        left = style.todo_text_x if todo else style.text_x
        available = max(1, width - BODY_PAD_X - GUTTER - left)
        self.segments = self._wrap(available)
        if len(self.segments) == 1:
            self._shaped[0] = self.natural
        first = style.todo_line_height if todo else style.line_height
        self.height = SPACE_ABOVE + first + (len(self.segments) - 1) * style.line_height + SPACE_BELOW

    def _wrap(self, available):
        text, count = self.text, len(self.text)
        if self.width <= available:
            return [(0, count)]
        if self.edges is None:
            line, index, self.edges = self.natural.lineAt(0), 0, [0.0]
            for char in text:
                index += 2 if char > "\uffff" else 1
                self.edges.append(line.cursorToX(index)[0])
        edges = self.edges

        def fit(start):
            """从 start 起一行放得下的最远位置，至少放一个字。"""
            limit = edges[start] + available
            low = max(start + 1, bisect_right(edges, limit, start + 1) - 1)
            while low < count and not self.natural.isValidCursorPosition(to_utf16(text, low)):
                low += -1 if low > start + 1 else 1
            if low < count and text[low] in " \t" and edges[low] < limit:
                low += 1  # 行尾空格只要还有一像素就留在本行
            return low

        segments, start = [], 0
        while start < count:
            end = fit(start)
            if end < count and text[end] in PUNCTUATION:
                anchor = end - 1
                while anchor > start and text[anchor] in PUNCTUATION:
                    anchor -= 1
                if anchor > start and text[anchor].isalnum() and text[start:anchor].strip():
                    group = end + 1
                    while group < count and text[group] in PUNCTUATION:
                        group += 1
                    if fit(anchor) >= group:
                        end = anchor  # 标点带着前一个字一起换行
            segments.append((start, end))
            start = end
        return segments

    def shaped(self, index):
        layout = self._shaped.get(index)
        if layout is None:
            start, end = self.segments[index]
            layout = self._shaped[index] = self.style.shape(self.text[start:end])
        return layout

    @property
    def left(self):
        return self.style.todo_text_x if self.todo else self.style.text_x

    def text_top(self, index):
        """第 index 个显示行里文字的顶边，相对本行顶边。"""
        style = self.style
        if not self.todo:
            return SPACE_ABOVE + index * style.line_height
        if index == 0:
            return SPACE_ABOVE + (style.todo_line_height - style.line_height) // 2
        return SPACE_ABOVE + style.todo_line_height + (index - 1) * style.line_height

    def bounds(self, index):
        """第 index 个显示行连同段间距的 (上, 下)，相对本行顶边。"""
        style = self.style
        first = SPACE_ABOVE + (style.todo_line_height if self.todo else style.line_height)
        top = 0 if index == 0 else first + (index - 1) * style.line_height
        bottom = self.height if index == len(self.segments) - 1 else first + index * style.line_height
        return top, bottom

    def segment_of(self, col):
        # 软换行处的光标属于下一个显示行。
        return max(i for i, (start, _) in enumerate(self.segments) if start <= col or i == 0)

    def x_of(self, index, col):
        start, end = self.segments[index]
        text = self.text[start:end]
        return self.left + self.shaped(index).lineAt(0).cursorToX(to_utf16(text, col - start))[0]

    def col_at(self, index, x):
        start, end = self.segments[index]
        return start + from_utf16(self.text[start:end], self.shaped(index).lineAt(0).xToCursor(x - self.left))

    def step(self, col, forward):
        index = to_utf16(self.text, col)
        move = self.natural.nextCursorPosition if forward else self.natural.previousCursorPosition
        return from_utf16(self.text, move(index))


class Columns:
    """一张便签各栏共用的撤销历史和拖动状态。"""

    def __init__(self):
        self.editors = []
        self.drag = None
        self.card = None    # 跨栏拖动时盖在各栏上面的卡片
        self.reset()

    def _state(self, editor):
        return ([ops.snapshot(e.lines) for e in self.editors], [e.caret for e in self.editors],
                self.editors.index(editor) if editor else 0)

    def reset(self):
        self._history, self._redo = [self._state(None)], []

    def remember(self, editor):
        state = self._state(editor)
        if self._history[-1][0] != state[0]:
            self._history.append(state)
            self._redo.clear()
        else:
            self._history[-1] = state

    def last_lines(self, editor):
        return self._history[-1][0][self.editors.index(editor)]

    def undo(self, editor, redo=False):
        if any(e.composing for e in self.editors):
            return
        for e in self.editors:
            e.cancel_drag()
        self.remember(editor)
        if redo:
            if not self._redo:
                return
            self._history.append(self._redo.pop())
        else:
            if len(self._history) < 2:
                return
            self._redo.append(self._history.pop())
        columns, carets, active = self._history[-1]
        for e, lines, caret in zip(self.editors, columns, carets):
            e.reload(ops.snapshot(lines), caret)
        editor = self.editors[active]
        editor.setFocus()
        editor.see_caret()
        editor.edited.emit()


class DragCard(QWidget):
    """双栏拖动时跟随指针的卡片，可以越过两栏之间的空隙。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def place(self, editor, row, line, x, y):
        """x、y 是卡片在窗口内的位置；上下超出目标栏的部分不显示。"""
        self._content = editor, row, line, y - editor.y()
        top = max(editor.y(), y)
        bottom = min(editor.y() + editor.height(), y + row.height)
        self.setVisible(bottom > top)
        self.setGeometry(x, top, editor.width(), max(0, bottom - top))
        self.raise_()
        self.update()

    def paintEvent(self, event):
        editor, row, line, y = self._content
        painter = QPainter(self)
        painter.translate(0, editor.y() - self.y())
        editor.paint_card(painter, row, line, y)


class NoteEditor(QWidget):
    edited = Signal()           # 内容有变，需要更新状态并保存
    scrolled = Signal()         # 滚动位置或内容高度有变
    revealed = Signal()         # 用户滚动，滑块应当出现
    opacity_wheel = Signal(int)
    menu_requested = Signal(QPoint, list)   # 右键：(屏幕位置, [(文字, 操作)])

    def __init__(self, note, key, style, parent=None, *, animations=lambda: True, columns=None):
        super().__init__(parent)
        self.note, self.key, self.style_ = note, key, style
        self._animations = animations
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.IBeamCursor)
        self._cursor_shape = Qt.CursorShape.IBeamCursor
        self.convert_hotkey = lambda: "Ctrl+Shift+L"
        self.caret, self.selection = (0, 0), None
        self._anchor = (0, 0)
        self._rows, self._tops, self._cache = [], [0], {}
        self._width = 0
        self.scroll = 0
        self._preedit = None    # 组词中：dict(text, cursor, backup)
        self._removal = None
        self._hover_row = None
        self._press = None      # 拖选：dict(mode, x, pos, after, moved)
        self._pointer = QPointF()
        self._caret_on = False
        self._blink = QTimer(self, singleShot=True, timeout=self._toggle_caret)
        self._wheel_remaining = 0.0
        self._wheel_time = 0.0
        self._wheel = self._timer(motion.WHEEL_TICK_MS, self._step_wheel)
        self._removal_timer = self._timer(motion.TICK_MS, self._removal_frame)
        self._select_timer = self._timer(motion.WHEEL_TICK_MS, self._selection_scroll)
        self._select_time = self._select_carry = 0.0
        self._drag_timer = self._timer(30, self._drag_tick)
        if not self.lines:
            self.lines = [ops.blank()]
        self.columns = columns or Columns()
        self.columns.editors.append(self)
        self.columns.reset()

    def _timer(self, interval, callback):
        return QTimer(self, interval=interval, timerType=Qt.TimerType.PreciseTimer, timeout=callback)

    def teardown(self):
        self.columns.editors.remove(self)
        self.hide()
        self.deleteLater()

    # ---- 数据 ----
    @property
    def lines(self):
        return self.note[self.key]

    @lines.setter
    def lines(self, value):
        self.note[self.key] = value

    @property
    def _drag(self):
        """从本栏发起的拖动。"""
        drag = self.columns.drag
        return drag if drag and drag["owner"] is self else None

    @property
    def is_empty_column(self):
        return self.lines == [ops.blank("todo")]

    @property
    def composing(self):
        return self._preedit is not None

    # ---- 排版 ----
    def set_style(self, style):
        self.style_ = style
        self._cache.clear()
        self._relayout()

    def _row_text(self, index):
        text = self.lines[index]["text"]
        if self.composing and index == self.caret[0]:
            col = self.caret[1]
            return text[:col] + self._preedit["text"] + text[col:]
        return text

    def _relayout(self):
        width = self.width()
        if width < 50:
            return
        anchor = self._row_at(self.scroll) if self._rows else 0
        before = self._tops[anchor] if self._rows else 0
        previous = self._cache
        changed_width = width != self._width
        self._width = width
        self._cache, rows, tops = {}, [], [0]
        for index, line in enumerate(self.lines):
            key = self._row_text(index), line["type"] == "todo"
            row = self._cache.get(key)
            if row is None:
                old = previous.get(key)
                # 改宽时只重排会换行的行，单行放得下的直接沿用。
                row = old if old is not None and not changed_width else Row(self.style_, *key, width, old)
                self._cache[key] = row
            rows.append(row)
            tops.append(tops[-1] + row.height)
        self._rows, self._tops = rows, tops
        if anchor < len(rows):
            self.scroll += tops[anchor] - before
        self._clamp_scroll()
        self.update()
        self.scrolled.emit()

    @property
    def content_height(self):
        extra = self._removal["extra"] if self._removal else 0
        return max(self.height(), self._tops[-1] + 2 * BODY_PAD_Y + extra)

    def _row_top(self, index):
        """第 index 行顶边的内容坐标，含收起动画暂留的空位。"""
        removal = self._removal
        return BODY_PAD_Y + self._tops[index] + (removal["extra"] if removal and index >= removal["row"] else 0)

    def _row_at(self, y):
        removal = self._removal
        if removal and removal["row"] < len(self._rows) and y >= self._row_top(removal["row"]) - removal["extra"]:
            y = max(y - removal["extra"], BODY_PAD_Y + self._tops[removal["row"]])
        return max(0, min(len(self._rows) - 1, bisect_right(self._tops, y - BODY_PAD_Y) - 1))

    def position_at(self, x, y):
        """内容坐标处最近的字间位置。"""
        index = self._row_at(y)
        row = self._rows[index]
        inner = y - self._row_top(index)
        segment = next((i for i in range(len(row.segments)) if inner < row.bounds(i)[1]),
                       len(row.segments) - 1)
        return index, row.col_at(segment, x)

    def caret_box(self, position=None):
        """光标的内容坐标 (x, y, 高)。"""
        index, col = position or self.caret
        if position is None and self.composing:
            col += self._preedit["cursor"]
        row = self._rows[index]
        segment = row.segment_of(col)
        return (row.x_of(segment, col), self._row_top(index) + row.text_top(segment), self.style_.line_height)

    # ---- 滚动 ----
    def view_range(self):
        total = self.content_height
        return self.scroll / total, (self.scroll + self.height()) / total

    @property
    def overflowing(self):
        return self.content_height > self.height()

    def _clamp_scroll(self):
        self.scroll = max(0, min(round(self.scroll), self.content_height - self.height()))

    def set_scroll(self, y):
        before = self.scroll
        self.scroll = y
        self._clamp_scroll()
        if self.scroll != before:
            self._hover_row = None  # 行已移走，指针再动时重新显示手柄
            self.update()
            self.scrolled.emit()
        return self.scroll != before

    @property
    def fade_height(self):
        return min(self.style_.fade, self.height() // 4)

    def _scroll_request(self, y):
        removal = self._removal
        if removal and removal["began"] is None:
            _, top, height = self.caret_box()
            if self.scroll <= top and top + height <= self.scroll + self.height():
                removal["request"] = y  # 立即滚动会把下面的行顶下去，交给收起动画逐帧完成
                return
            removal["request"] = None
            self.set_scroll(y)
            removal["scroll_from"] = self.scroll
            return
        self.set_scroll(y)

    def see_caret(self):
        if not self._rows:
            return
        _, y, height = self.caret_box()
        pad = max(BODY_PAD_Y, self.fade_height)
        if y < self.scroll + pad:
            self._scroll_request(y - pad)
        elif y + height > self.scroll + self.height() - pad:
            self._scroll_request(y + height + pad - self.height())
        else:
            return
        self.revealed.emit()

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        event.accept()
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.opacity_wheel.emit(1 if delta > 0 else -1)
            return
        if not self.overflowing:
            self.stop_wheel()
            return
        self.revealed.emit()
        if not event.pixelDelta().isNull():     # 触控板自带惯性，直接跟手
            self.stop_wheel()
            self.set_scroll(self.scroll - event.pixelDelta().y())
            return
        distance = -delta / 120 * self.style_.wheel
        if distance * self._wheel_remaining < 0:
            self._wheel_remaining = 0.0
        self._wheel_remaining += distance
        if not self._wheel.isActive():
            self._wheel_time = time.monotonic() - .016
            self._wheel.start()
            self._step_wheel()

    def _step_wheel(self):
        self.revealed.emit()
        if abs(self._wheel_remaining) < 1:
            self._wheel.stop()  # 不足一像素的移动留给下次输入
            return
        now = time.monotonic()
        step = motion.wheel_step(self._wheel_remaining, now - self._wheel_time)
        self._wheel_time = now
        self.set_scroll(self.scroll + step)
        self._wheel_remaining -= step

    def stop_wheel(self):
        self._wheel.stop()
        self._wheel_remaining = 0.0

    def resizeEvent(self, event):
        if event.size().width() != self._width:
            self.cancel_drag()
            self._relayout()
        else:
            self._clamp_scroll()
            self.scrolled.emit()

    # ---- 编辑 ----
    def reload(self, lines=None, caret=None):
        """整份换上 lines 重新排版，不写入历史。"""
        self.finish_removal()
        self.stop_wheel()
        if lines is not None:
            self.lines = lines
        row, col = caret or self.caret
        row = min(row, len(self.lines) - 1)
        self.caret, self.selection = (row, min(col, len(self.lines[row]["text"]))), None
        self._hover_row = None
        self._relayout()
        self._restart_blink()

    def _commit(self, caret, removed=None, selection=None, *, see=True):
        """一次编辑改完 lines 后统一收尾。removed 是 (top, bottom, survivors)：
        旧的第 top..bottom 行收起，其中前 survivors 行仍在。"""
        self.finish_removal()
        old_lines, old_tops, old_scroll = self.columns.last_lines(self), self._tops, self.scroll
        self.caret, self.selection = caret, selection
        self._relayout()
        if removed:
            self._begin_removal(removed, old_lines, old_tops, old_scroll)
        self.columns.remember(self)
        self._restart_blink()
        self.edited.emit()
        if see:
            self.see_caret()
        self.updateMicroFocus()

    def _take_selection(self):
        """删除、输入、剪贴前把选区收到高亮的文字上；没有可删内容时取消选区。"""
        if self.selection:
            self.selection = ops.trimmed_range(self.lines, *self.selection)
            self.update()
        return self.selection

    def insert_text(self, text):
        if self._take_selection():
            self.caret = ops.delete_range(self.lines, *self.selection)
        self._commit(ops.insert_text(self.lines, self.caret, text))

    def delete(self, forward=False):
        rows = ops.whole_rows(self.lines, self.selection)
        if rows:  # 两行以上整行选中：按行删除，不留空行
            self._commit(*ops.delete_rows(self.lines, *rows))
            return
        if self.selection:
            if self._take_selection():
                first, last = self.selection
                removed = (first[0], last[0], 1) if last[0] > first[0] else None
                self._commit(ops.delete_range(self.lines, first, last), removed)
            return
        row, col = self.caret
        if forward:
            if col < len(self.lines[row]["text"]):
                end = row, self._rows[row].step(col, True)
            elif row + 1 < len(self.lines):
                end = row + 1, 0
            else:
                return
            self._commit(ops.delete_range(self.lines, self.caret, end))
        elif col:
            self._commit(ops.delete_range(self.lines, (row, self._rows[row].step(col, False)), self.caret))
        else:
            self._commit(*ops.backspace_at_start(self.lines, row))

    def _enter(self):
        if self._take_selection():
            self.caret = ops.delete_range(self.lines, *self.selection)
        self._commit(ops.enter(self.lines, self.caret))

    def toggle_line_type(self):
        rows = ops.conversion_rows(self.caret, self.selection)
        self.convert_rows(rows, ops.conversion_target(self.lines, rows))

    def toggle_done(self, row):
        self.lines[row]["checked"] = not self.lines[row]["checked"]
        self._commit(self.caret, selection=self.selection, see=False)

    def add_todo(self):
        self._commit(ops.add_todo(self.lines, self.caret[0]))
        self.setFocus()

    def undo(self, redo=False):
        self.columns.undo(self, redo)

    def convert_rows(self, rows, kind):
        ops.convert_rows(self.lines, rows, kind)
        self._commit(self.caret, selection=self.selection)
        self.setFocus()

    def open_menu(self, point):
        """右键菜单的各项；point 是本栏内的位置。"""
        if self.composing or self.columns.drag:
            return
        self.setFocus()
        row = self._row_at(point.y() + self.scroll)
        if not self.selection or row not in ops.conversion_rows(self.caret, self.selection):
            self.selection = None
            self.caret = self.position_at(point.x(), point.y() + self.scroll)
            self.update()
        rows = ops.conversion_rows(self.caret, self.selection)
        target = ops.conversion_target(self.lines, rows)
        label = "转为文字" if target == "text" else "转为待办"
        if len(rows) > 1:
            label = f"全部{label}（{len(rows)} 行）"
        if self.selection:
            whole = ops.whole_rows(self.lines, self.selection)
            remove = (f"删除 {whole[1] - whole[0] + 1} 行" if whole else "删除选中内容",
                      lambda: self.delete(forward=True))
        else:
            remove = "删除此行", lambda: self._commit(*ops.delete_line(self.lines, row))
        self.menu_requested.emit(self.mapToGlobal(point.toPoint()), [
            (label, lambda: self.convert_rows(rows, target)),
            ("在下方插入新行", lambda: self._commit(ops.insert_line(self.lines, row))),
            remove])

    def copy(self, *, cut=False):
        rows = ops.whole_rows(self.lines, self.selection) if cut else None
        if not self._take_selection():
            return
        text, copied = ops.copy_range(self.lines, *self.selection)
        data = QMimeData()
        data.setText(text)
        if any(line["type"] == "todo" for line in copied):
            data.setData(LINES_MIME, json.dumps(copied, ensure_ascii=False).encode())
        QGuiApplication.clipboard().setMimeData(data)
        if rows:
            self._commit(*ops.delete_rows(self.lines, *rows))
        elif cut:
            self._commit(ops.delete_range(self.lines, *self.selection))

    def paste(self):
        data = QGuiApplication.clipboard().mimeData()
        if data is None or not data.hasText():
            return
        if not data.hasFormat(LINES_MIME):
            self.insert_text(data.text())
            return
        incoming = json.loads(bytes(data.data(LINES_MIME)))
        first, last = self._take_selection() or (self.caret, self.caret)
        self._commit(ops.paste_lines(self.lines, first, last, incoming))

    # ---- 删除整行的收起动画 ----
    def _begin_removal(self, removed, old_lines, old_tops, old_scroll):
        if not self._animations():
            return
        top, bottom, survivors = removed
        row = top + survivors
        size = self.style_.check_size
        center = self.style_.check_x + size / 2
        ghosts = []
        for index in range(row, bottom + 1):
            line = old_lines[index]
            y = BODY_PAD_Y + old_tops[index] + (old_tops[index + 1] - old_tops[index]) // 2
            if line["type"] == "todo" and old_scroll - size < y < old_scroll + self.height() + size:
                ghosts.append((center, y, line["checked"]))
        gap = max(0, old_tops[bottom + 1] - old_tops[top] - (self._tops[row] - self._tops[top]))
        if (not gap and not ghosts) or gap > self.height():
            return  # 一次删掉超过一屏：滑动整屏只会闪一下，直接删除
        self._removal = {"row": row, "gap": gap, "extra": gap, "left": 1.0, "ghosts": ghosts,
                         "next_top": BODY_PAD_Y + old_tops[bottom + 1], "began": None,
                         "request": None, "scroll_from": 0, "scroll_to": None}
        self.set_scroll(old_scroll)  # 补回被删行的高度后，视图停在原处
        self._removal["scroll_from"] = self.scroll
        self._removal_timer.start()

    def _removal_frame(self):
        removal = self._removal
        now = time.perf_counter()
        if removal["began"] is None:
            removal["began"] = now - motion.TICK_MS / 1000
            final = max(self.height(), self._tops[-1] + 2 * BODY_PAD_Y)
            wanted = removal["scroll_from"] if removal["request"] is None else removal["request"]
            removal["scroll_to"] = max(0, min(wanted, final - self.height()))
        progress = (now - removal["began"]) / motion.ROW_REMOVAL
        if progress >= 1:
            target = removal["scroll_to"]
            self._removal = None
            self._removal_timer.stop()
            self.set_scroll(target)
            self.update()
            self.scrolled.emit()
            return
        left = removal["left"] = motion.removal_left(progress)
        start, target = removal["scroll_from"], removal["scroll_to"]
        removal["extra"] = round(removal["gap"] * left)
        if start != target:
            self.scroll = target + (start - target) * left
        self._clamp_scroll()
        self.update()
        self.scrolled.emit()

    def finish_removal(self):
        removal, self._removal = self._removal, None
        if removal is None:
            return
        self._removal_timer.stop()
        if removal["scroll_to"] is not None:
            self.set_scroll(removal["scroll_to"])
        elif removal["request"] is not None:
            self.set_scroll(removal["request"])
        self._clamp_scroll()
        self.update()

    # ---- 光标与键盘 ----
    def _toggle_caret(self):
        self._caret_on = not self._caret_on
        self._blink.start(BLINK_ON if self._caret_on else BLINK_OFF)
        self.update()

    def _restart_blink(self):
        if self.hasFocus():
            self._caret_on = True
            self._blink.start(BLINK_ON)

    def focusInEvent(self, event):
        self._restart_blink()
        self.update()

    def focusOutEvent(self, event):
        self._caret_on = False
        self._blink.stop()
        self.update()

    def move_caret(self, position, extend=False):
        if extend:
            if not self.selection:
                self._anchor = self.caret
            first, last = sorted((self._anchor, position))
            self.selection = ops.key_selection(self.lines, first, last) if first != last else None
        else:
            self.selection = None
        self.caret = position
        self._restart_blink()
        self.see_caret()
        self.update()
        self.updateMicroFocus()

    def select_all(self):
        self._anchor = 0, 0
        self.caret = len(self.lines) - 1, len(self.lines[-1]["text"])
        self.selection = ops.key_selection(self.lines, self._anchor, self.caret) if self.caret != (0, 0) else None
        self.update()

    def _horizontal(self, forward):
        row, col = self.caret
        if forward:
            if col < len(self.lines[row]["text"]):
                return row, self._rows[row].step(col, True)
            return (row + 1, 0) if row + 1 < len(self.lines) else self.caret
        if col:
            return row, self._rows[row].step(col, False)
        return (row - 1, len(self.lines[row - 1]["text"])) if row else self.caret

    def _vertical(self, forward):
        index, col = self.caret
        row = self._rows[index]
        segment = row.segment_of(col)
        x = row.x_of(segment, col)
        segment += 1 if forward else -1
        if segment < 0:
            if index == 0:
                return self.caret
            index -= 1
            segment = len(self._rows[index].segments) - 1
        elif segment >= len(row.segments):
            if index + 1 == len(self._rows):
                return self.caret
            index, segment = index + 1, 0
        row = self._rows[index]
        target = row.col_at(segment, x)
        if segment < len(row.segments) - 1 and target == row.segments[segment][1]:
            target = row.step(target, False)  # 软换行处留在目标显示行内
        return index, target

    def _line_edge(self, end):
        index, col = self.caret
        row = self._rows[index]
        segment = row.segment_of(col)
        start, stop = row.segments[segment]
        if end and segment < len(row.segments) - 1:
            return index, row.step(stop, False)
        return index, stop if end else start

    def _paragraph(self, forward):
        """Ctrl+上/下：跳到相邻段落，空行分段。"""
        row, count = self.caret[0], len(self.lines)

        def empty(i):
            return not self.lines[i]["text"]
        if forward:
            row += 1
            while row < count and not empty(row):
                row += 1
            while row < count and empty(row):
                row += 1
            if row >= count:
                return count - 1, len(self.lines[-1]["text"])
        else:
            start = row
            while row > 0 and not (empty(row - 1) and not empty(row) and (row != start or self.caret[1])):
                row -= 1
        text = self.lines[row]["text"]
        return row, len(text) - len(text.lstrip(" \t")) if text.strip(" \t") else 0

    def _page(self, forward, extend):
        self.stop_wheel()
        x, y, _ = self.caret_box()
        y -= self.scroll
        if not 0 <= y < self.height():
            x, y = self.width() // 2, 0
        distance = max(1, self.height() - self.style_.line_height)
        self.set_scroll(self.scroll + (distance if forward else -distance))
        self.revealed.emit()
        self.move_caret(self.position_at(x, self.scroll + y), extend)

    def keyPressEvent(self, event):
        self.stop_wheel()
        key, modifiers = event.key(), event.modifiers()
        control = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
        shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
        alt = bool(modifiers & Qt.KeyboardModifier.AltModifier)
        Key, Standard = Qt.Key, QKeySequence.StandardKey
        if hotkeys.MAC:
            key, control = self._mac_move(key, command=control, option=alt)
        if self._drag is not None:
            if key == Key.Key_Escape:
                self.cancel_drag()
            return
        if hotkeys.matches(event, self.convert_hotkey()):
            self.toggle_line_type()
        elif event.matches(Standard.Copy):
            self.copy()
        elif event.matches(Standard.Cut):
            self.copy(cut=True)
        elif event.matches(Standard.Paste):
            self.paste()
        elif event.matches(Standard.Undo):
            self.undo()
        elif event.matches(Standard.Redo) or (control and (key == Key.Key_Y or shift and key == Key.Key_Z)):
            self.undo(redo=True)
        elif event.matches(Standard.SelectAll):
            self.select_all()
        elif key in (Key.Key_Return, Key.Key_Enter):
            self._enter()
        elif key == Key.Key_Backspace:
            self.delete()
        elif key == Key.Key_Delete:
            self.delete(forward=True)
        elif key in (Key.Key_Left, Key.Key_Right):
            forward = key == Key.Key_Right
            word = ops.next_word if forward else ops.previous_word
            self.move_caret(word(self.lines, self.caret) if control else self._horizontal(forward), shift)
        elif key in (Key.Key_Up, Key.Key_Down):
            self.move_caret((self._paragraph if control else self._vertical)(key == Key.Key_Down), shift)
        elif key in (Key.Key_Home, Key.Key_End):
            end = key == Key.Key_End
            if control:
                target = (len(self.lines) - 1, len(self.lines[-1]["text"])) if end else (0, 0)
            else:
                target = self._line_edge(end)
            self.move_caret(target, shift)
        elif key in (Key.Key_PageUp, Key.Key_PageDown) and not control:
            self._page(key == Key.Key_PageDown, shift)
        elif control and not alt and not shift and key in (Key.Key_D, Key.Key_H):
            self.delete(forward=key == Key.Key_D)
        elif control and not alt and not shift and key == Key.Key_K:
            row, col = self.caret
            self.selection = None
            if col == len(self.lines[row]["text"]):
                self.delete(forward=True)
            else:
                self._commit(ops.delete_range(self.lines, self.caret, (row, len(self.lines[row]["text"]))))
        elif control and not alt and not shift and key == Key.Key_O:
            caret = self.caret
            ops.insert_text(self.lines, caret, "\n")
            self._commit(caret)
        elif control and not alt and not shift and key == Key.Key_T:
            row, col = self.caret
            text = self.lines[row]["text"]
            col = min(len(text), col + 1)
            if col >= 2:
                self.lines[row]["text"] = text[:col - 2] + text[col - 1] + text[col - 2] + text[col:]
                self._commit((row, col))
        elif key == Key.Key_Tab or (control and key == Key.Key_I):
            self.insert_text("\t")
        elif event.text() and event.text().isprintable() and (not control or alt):  # AltGr 是 Ctrl+Alt
            self.insert_text(event.text())
        else:
            event.ignore()

    @staticmethod
    def _mac_move(key, *, command, option):
        """把 macOS 的光标习惯换成对应的键：⌥ 按词或按段，⌘ 到行首行尾或全文首尾。"""
        Key = Qt.Key
        if command and key in (Key.Key_Left, Key.Key_Right):
            return Key.Key_Home if key == Key.Key_Left else Key.Key_End, False
        if command and key in (Key.Key_Up, Key.Key_Down):
            return Key.Key_Home if key == Key.Key_Up else Key.Key_End, True
        if option and key in (Key.Key_Left, Key.Key_Right, Key.Key_Up, Key.Key_Down):
            return key, True
        return key, command

    def focusNextPrevChild(self, _next):
        return False  # Tab 输入制表符

    # ---- 输入法 ----
    def inputMethodEvent(self, event):
        preedit, commit = event.preeditString(), event.commitString()
        if (preedit or commit) and not self.composing:
            backup = ops.snapshot(self.lines), self.caret, self.selection
            if self._take_selection():
                self.caret = ops.delete_range(self.lines, *self.selection)
            self.selection = None
            self._preedit = {"text": "", "cursor": 0, "backup": backup}
        if self.composing:
            if commit:
                self._preedit = None
                self._commit(ops.insert_text(self.lines, self.caret, commit))
                if preedit:  # 上屏后紧接着下一段组词
                    self._preedit = {"text": "", "cursor": 0,
                                     "backup": (ops.snapshot(self.lines), self.caret, None)}
            if preedit:
                cursor = next((a.start for a in event.attributes()
                               if a.type == event.AttributeType.Cursor), len(preedit))
                self._preedit.update(text=preedit, cursor=from_utf16(preedit, cursor))
                self._relayout()
                self._restart_blink()
                self.see_caret()
            elif self.composing:  # 取消组词，恢复被替换的选区
                self.lines, self.caret, self.selection = self._preedit["backup"]
                self._preedit = None
                self._relayout()
                self.see_caret()
        self.updateMicroFocus()
        event.accept()

    def inputMethodQuery(self, query):
        Query = Qt.InputMethodQuery
        if query == Query.ImEnabled:
            return True
        if query == Query.ImFont:
            return self.style_.font
        if not self._rows:
            return super().inputMethodQuery(query)
        if query == Query.ImCursorRectangle:
            x, y, height = self.caret_box()
            return QRect(round(x), round(y - self.scroll), CARET_WIDTH, height + 6)
        text, col = self.lines[self.caret[0]]["text"], self.caret[1]
        if query == Query.ImSurroundingText:
            return text
        if query in (Query.ImCursorPosition, Query.ImAnchorPosition):
            return to_utf16(text, col)
        if query == Query.ImCurrentSelection:
            return ops.copy_range(self.lines, *self.selection)[0] if (
                self.selection and self.selection[1][0] < len(self.lines)) else ""
        return super().inputMethodQuery(query)

    # ---- 鼠标 ----
    def _check_rect(self, index):
        size = self.style_.check_size
        return QRect(self.style_.check_x, self._row_top(index) - self.scroll +
                     self._rows[index].height // 2 - size // 2, size, size)

    def _handle_y(self):
        top = self._row_top(self._hover_row) - self.scroll
        bottom = top + self._rows[self._hover_row].height
        return round((max(top, 0) + min(bottom, self.height())) / 2)

    def _on_handle(self, point):
        return 0 <= point.x() - (self.width() - 43) < 24 and abs(point.y() - self._handle_y()) <= 12

    def _update_hover(self, point):
        y = point.y() + self.scroll
        hover = None
        if self.rect().contains(point.toPoint()) and self._rows:
            index = self._row_at(y)
            top = self._row_top(index)
            if top <= y < top + self._rows[index].height:
                hover = index
        if hover != self._hover_row:
            self._hover_row = hover
            self.update()
        if hover is not None and self._on_handle(point):
            shape = Qt.CursorShape.SizeAllCursor
        elif (hover is not None and self.lines[hover]["type"] == "todo"
              and self._check_rect(hover).contains(point.toPoint())):
            shape = Qt.CursorShape.PointingHandCursor
        else:
            shape = Qt.CursorShape.IBeamCursor
        if self._cursor_shape != shape:
            self._cursor_shape = shape
            self.setCursor(platform.drag_cursor(shape) if shape == Qt.CursorShape.SizeAllCursor else shape)

    def leaveEvent(self, event):
        if self._drag is None and self._hover_row is not None:
            self._hover_row = None
            self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton and self._rows:
            self.open_menu(event.position())
            return
        if event.button() != Qt.MouseButton.LeftButton or not self._rows:
            event.ignore()
            return
        if self.composing:
            QGuiApplication.inputMethod().commit()
        self.setFocus()
        point = event.position()
        self._update_hover(point)
        if self._hover_row is not None:
            if self.lines[self._hover_row]["type"] == "todo" and self._check_rect(
                    self._hover_row).contains(point.toPoint()):
                self.toggle_done(self._hover_row)
                return
            if self._on_handle(point) or self.width() - 55 <= point.x() < self.width() - 31:
                self._drag_press(point)
                return
        now, last = time.monotonic(), getattr(self, "_last_press", None)
        clicks = 1
        if (last and now - last[0] <= QApplication.doubleClickInterval() / 1000
                and (last[1] - point).manhattanLength() < QApplication.startDragDistance()):
            clicks = last[2] % 3 + 1
        self._last_press = now, point, clicks
        self.stop_wheel()
        position = self.position_at(point.x(), point.y() + self.scroll)
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier and clicks == 1:
            if self.selection:
                first, last_position = self.selection
                self._anchor = last_position if position <= first else first
            else:
                self._anchor = self.caret
            self._press = {"mode": "char", "x": point.x(), "moved": True}
        else:
            self._anchor = position
            self._press = {"mode": ("char", "word", "line")[clicks - 1], "x": point.x(), "moved": False}
            self.selection = None
        self._press["after"] = point.x() >= self.caret_box(position)[0]
        self.caret = position
        self._select_to(point)
        if clicks > 1 and self.selection:
            self.caret = self.selection[0]
        self._restart_blink()
        self.update()
        self.updateMicroFocus()

    # 双击的第二下按普通按下处理，三击由 _last_press 判断。
    mouseDoubleClickEvent = mousePressEvent

    def _select_to(self, point):
        press = self._press
        y = max(0, min(self.height() - 1, point.y())) + self.scroll
        position = self.position_at(point.x(), y)
        anchor = self._anchor
        if press["mode"] == "word":
            first = last = anchor
            row = anchor[0]
            word = ops.word_at(self.lines[row]["text"], anchor[1], press["after"])
            if word:
                first, last = (row, word[0]), (row, word[1])
            text = self.lines[position[0]]["text"]
            if position < first:
                word = ops.word_at(text, position[1], True)
                first = (position[0], word[0]) if word else position
            elif position > last:
                word = ops.word_at(text, position[1], False)
                last = (position[0], word[1]) if word else position
        elif press["mode"] == "line":
            first, last = sorted((anchor, position))
            first, last = (first[0], 0), (last[0] + 1, 0)
        else:
            if position != anchor or abs(press["x"] - point.x()) >= 3:
                press["moved"] = True
            if not press["moved"]:
                return
            first, last = sorted((anchor, position))
        self.caret = position
        if press["mode"] != "line":
            first, last = ops.drag_selection(self.lines, first, last)
        self.selection = (first, last) if first < last else None
        self._restart_blink()
        self.update()

    def mouseMoveEvent(self, event):
        self._pointer = event.position()
        if self._drag is not None:
            self._drag_motion()
        elif self._press is not None and event.buttons() & Qt.MouseButton.LeftButton:
            if 0 <= self._pointer.y() < self.height():
                self._select_timer.stop()
                self._select_to(self._pointer)
            elif not self._select_timer.isActive():
                self._select_carry = 0.0
                self._select_time = time.monotonic() - .016
                self._select_timer.start()
                self._selection_scroll()
        else:
            self._update_hover(self._pointer)

    def _selection_scroll(self):
        """拖选出界后按时间连续滚动，离边缘越远越快。"""
        y, height = self._pointer.y(), self.height()
        outside = -y if y < 0 else y - height + 1
        scale = self.style_.dpi / 96
        speed = min(3000, 150 + 12 * outside / scale) * scale
        now = time.monotonic()
        self._select_carry += (-1 if y < 0 else 1) * speed * min(.05, now - self._select_time)
        self._select_time = now
        step = int(self._select_carry)
        self._select_carry -= step
        if not step:
            return
        moved = self.set_scroll(self.scroll + step)
        self._select_to(self._pointer)
        if moved:
            self.revealed.emit()
        else:
            self._select_timer.stop()

    def mouseReleaseEvent(self, event):
        self._select_timer.stop()
        self._press = None
        if self._drag is not None and event.button() == Qt.MouseButton.LeftButton:
            self._pointer = event.position()
            self._drag_release()
        self._update_hover(event.position())

    # ---- 拖动排序 ----
    def _drag_press(self, point):
        if any(editor.composing for editor in self.columns.editors):
            return
        source = self._hover_row    # 下面结束动画时可能滚动，会清掉悬停行
        for editor in self.columns.editors:
            editor.finish_removal()
            editor.stop_wheel()
        self._pointer = point
        self.columns.drag = {
            "owner": self, "source": source, "destination": self, "target": source, "press": point,
            "active": False, "offset": point.y() + self.scroll - self._row_top(source),
            "rows": {self: self._rows[source]},
            "scrolls": {editor: editor.scroll for editor in self.columns.editors}}

    def _drag_motion(self):
        drag = self._drag
        if not drag["active"]:
            moved = self._pointer - drag["press"]
            if max(abs(moved.x()), abs(moved.y())) < 5:
                return
            drag["active"] = True
            self._drag_timer.start()
            self._drag_tick()
        self._drag_target()

    def _drag_hovered(self):
        """指针所在的栏；都不在时为 None。"""
        point = self.mapToGlobal(self._pointer)
        return next((editor for editor in self.columns.editors
                     if editor.rect().contains(editor.mapFromGlobal(point).toPoint())), None)

    def _drag_tick(self):
        editor = self._drag_hovered()
        if editor is not None:
            y, height = editor.mapFromGlobal(self.mapToGlobal(self._pointer)).y(), editor.height()
            edge = min(36, height // 4)
            step = -8 if y < edge else 8 if y > height - edge else 0
            if step and editor.set_scroll(editor.scroll + step):
                editor.revealed.emit()
        self._drag_target()

    def _drag_row(self, editor):
        """被拖的行按目标栏宽度排版。"""
        rows, line = self._drag["rows"], self.lines[self._drag["source"]]
        if editor not in rows:
            rows[editor] = Row(editor.style_, line["text"], line["type"] == "todo", editor.width())
        return rows[editor]

    def _drag_target(self):
        """目标使用当前预览布局的中点；源占位保留在布局中，避免在边界抖动。"""
        drag = self._drag
        two = len(self.columns.editors) > 1
        destination = self._drag_hovered() if two else self
        if destination is not None:
            pointer = destination.mapFromGlobal(self.mapToGlobal(self._pointer)).y()
            previous = drag["target"] if destination is drag["destination"] else 0
            order = destination._drag_others()
            previous = min(len(order), previous)
            order.insert(previous, None)
            y = BODY_PAD_Y - destination.scroll
            target = len(order) - 1
            for slot, index in enumerate(order):
                height = (self._drag_row(destination) if index is None else destination._rows[index]).height
                if pointer < y:
                    target = slot
                    break
                if pointer < y + height:
                    boundary = slot + (pointer >= y + height / 2)
                    target = previous if index is None else boundary - (previous < boundary)
                    break
                y += height
            if destination is not self and pointer >= BODY_PAD_Y - destination.scroll + sum(
                    destination._rows[i].height for i in order if i is not None):
                target = len(order) - 1  # 占位行会把末尾撑到指针下面，按原有内容判断才放得到最后
            drag["target"] = max(0, min(len(order) - 1, target))
        drag["destination"] = destination
        if two:
            self._place_card()
        for editor in self.columns.editors:
            editor.update()

    def _place_card(self):
        drag = self._drag
        editor = drag["destination"] or self
        row = self._drag_row(editor)
        point = self.window().mapFromGlobal(self.mapToGlobal(self._pointer))
        if self.columns.card is None:
            self.columns.card = DragCard(self.parentWidget())
        self.columns.card.place(
            editor, row, self.lines[drag["source"]],
            round(point.x() - drag["press"].x() * editor.width() / self.width()),
            round(point.y() - drag["offset"] * row.height / self._rows[drag["source"]].height))

    def _drag_others(self):
        """预览里除被拖行以外的行号；空栏的占位待办会被拖来的行取代。"""
        drag = self.columns.drag
        if drag["owner"] is self:
            return [i for i in range(len(self.lines)) if i != drag["source"]]
        return [] if self.is_empty_column else list(range(len(self.lines)))

    def _drag_release(self):
        drag = self._drag
        destination = self._drag_hovered() if drag["active"] else None
        if destination is not None:
            self._drag_target()
        commit = destination is not None and (destination is not self or drag["source"] != drag["target"])
        self.cancel_drag(restore=not commit)
        if not commit:
            return
        source, target = drag["source"], drag["target"]
        if destination is self:
            self._commit(ops.move_row(self.lines, source, target, self.caret),
                         see=len(self.columns.editors) > 1)
            return
        row, col = self.caret
        if destination.is_empty_column:
            destination.lines = []
        destination.lines.insert(target, self.lines.pop(source))
        if not self.lines:
            self.lines = [ops.blank("todo")]
        self.reload(caret=(row - (row > source), 0 if row == source else col))
        destination.reload(caret=(target, 0))
        destination.columns.remember(destination)
        destination.setFocus()
        destination.see_caret()
        destination.edited.emit()

    def cancel_drag(self, *, restore=True):
        drag = self._drag
        if drag is None:
            return
        self.columns.drag = None
        self._drag_timer.stop()
        if self.columns.card is not None:
            self.columns.card.hide()
        for editor, scroll in drag["scrolls"].items():
            if restore:
                editor.set_scroll(scroll)
            editor.update()

    # ---- 绘制 ----
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), BACKGROUND)
        if not self._rows:
            return
        if self.columns.drag and self.columns.drag["active"]:
            self._paint_drag(painter, self.columns.drag)
        else:
            first = self._row_at(self.scroll)
            last = self._row_at(self.scroll + self.height())
            self._paint_selection(painter, first, last)
            self._paint_ghosts(painter)
            for index in range(first, last + 1):
                self._paint_row(painter, self._rows[index], self.lines[index], self._row_top(index) - self.scroll)
            self._paint_preedit(painter)
            if self._hover_row is not None and self._hover_row < len(self._rows):
                self._paint_handle(painter, self.width() - 31, self._handle_y())
            if self._caret_on:
                x, y, height = self.caret_box()
                painter.fillRect(QRectF(round(x) - 1, y - self.scroll, CARET_WIDTH, height), TEXT)
        self._paint_fades(painter)

    def _paint_row(self, painter, row, line, y, color=TEXT, strike=STRIKE):
        style = self.style_
        if row.todo:
            size = style.check_size
            draw_checkbox(painter, QRectF(style.check_x, y + row.height // 2 - size // 2, size, size),
                          line["checked"])
        painter.setPen(color)
        for i, (start, end) in enumerate(row.segments):
            top = y + row.text_top(i)
            if start == end or top > self.height() or top + style.line_height < 0:
                continue
            layout = row.shaped(i)
            layout.draw(painter, QPointF(row.left, top))
            if row.todo and line["checked"]:
                middle = top + style.ascent - round(style.ascent * .33)
                painter.fillRect(QRectF(row.left, middle - style.strike // 2,
                                        max(1, layout.lineAt(0).naturalTextWidth()), style.strike), strike)

    def selection_rects(self, first, last):
        """可见行里每个显示行的选区矩形 (左, 上, 右, 下)，视口坐标。"""
        rects = []
        limit = self.width() - BODY_PAD_X - GUTTER
        for index, start, end in ops.highlights(self.lines, self.selection):
            if not first <= index <= last:
                continue
            row, top = self._rows[index], self._row_top(index) - self.scroll
            if end is None:
                rects.append((row.left, top, row.left + self.style_.space, top + row.height))
                continue
            for i, (a, b) in enumerate(row.segments):
                if start >= b or end <= a:
                    continue
                left = round(row.x_of(i, max(start, a)))
                # 选区接着软换行时，底色一直画到右内边距。
                right = limit if end > b else min(limit, round(row.x_of(i, end)))
                upper, lower = row.bounds(i)
                if right > left:
                    rects.append((left, top + upper, right, top + lower))
        return rects

    def _paint_selection(self, painter, first, last):
        rects = self.selection_rects(first, last)
        for left, top, right, bottom in rects:
            painter.fillRect(left, top, right - left, bottom - top, SELECTION)
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        for x, y, size, top, left, concave in selection_corner_pieces(rects, self.style_.corner):
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            painter.fillRect(x, y, size, size, SELECTION if concave else BACKGROUND)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setClipRect(x, y, size, size)
            painter.setBrush(BACKGROUND if concave else SELECTION)
            center = QPointF(x + (size if left != concave else 0), y + (size if top else 0))
            painter.drawEllipse(center, size, size)
            painter.setClipping(False)
        painter.restore()

    def _paint_ghosts(self, painter):
        """被删的勾选框随空位一起压扁、变淡，下面的行顶上来时正好消失。"""
        removal = self._removal
        if not removal:
            return
        left = removal["left"]
        size = round(self.style_.check_size * left)
        if size < 2:
            return
        bottom = self._row_top(removal["row"]) if removal["row"] < len(self._rows) else (
            BODY_PAD_Y + self._tops[-1] + removal["extra"])
        painter.save()
        painter.setOpacity(left)
        for x, y, checked in removal["ghosts"]:
            if removal["gap"]:
                y = bottom - (removal["next_top"] - y) * left
            draw_checkbox(painter, QRectF(round(x - size / 2), round(y - size / 2) - self.scroll, size, size),
                          checked)
        painter.restore()

    def _paint_preedit(self, painter):
        if not self.composing or not self._preedit["text"]:
            return
        index, col = self.caret
        row, end = self._rows[index], col + len(self._preedit["text"])
        top = self._row_top(index) - self.scroll
        for i, (a, b) in enumerate(row.segments):
            if col < b and end > a:
                left, right = row.x_of(i, max(a, col)), row.x_of(i, min(b, end))
                painter.fillRect(QRectF(left, top + row.text_top(i) + self.style_.ascent + 1, right - left, 1), TEXT)

    def _paint_handle(self, painter, center_x, center_y):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(HANDLE)
        for dy in (-4, 0, 4):
            painter.drawRoundedRect(QRectF(center_x - 5, center_y + dy - .5, 10, 1), .5, .5)
        painter.restore()

    def _card(self, painter, left, top, right, bottom, height, radius, fill, outline=None):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(outline), 1) if outline else Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        inset = .5 if outline else 0
        radius = min(radius, height / 3)
        painter.drawRoundedRect(QRectF(left, top, right - left, bottom - top).adjusted(
            inset, inset, -inset, -inset), radius, radius)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

    def _paint_drag(self, painter, drag):
        owner, width = drag["owner"], self.width()
        muted = mix(BACKGROUND, TEXT, .25)
        if drag["destination"] is self:
            order = self._drag_others()
            order.insert(drag["target"], None)
        else:
            order = [None if self is owner and i == drag["source"] else i for i in range(len(self.lines))]
        y = BODY_PAD_Y - self.scroll
        for index in order:
            held = index is None
            row = owner._drag_row(self) if held else self._rows[index]
            line = owner.lines[drag["source"]] if held else self.lines[index]
            if y < self.height() and y + row.height > 0:
                if held:
                    self._card(painter, 5, y + 2, width - 5, y + row.height - 2, row.height, 9,
                               mix(BACKGROUND, "#B6C4D7", .22))
                self._paint_row(painter, row, line, y, muted if held else TEXT, muted if held else STRIKE)
                self._paint_handle(painter, width - 43, y + row.height / 2)
            y += row.height
        if len(self.columns.editors) == 1:
            self.paint_card(painter, self._rows[drag["source"]], self.lines[drag["source"]],
                            round(self._pointer.y() - drag["offset"]))

    def paint_card(self, painter, row, line, y):
        width, height = self.width(), row.height
        self._card(painter, 6, y + 5, width - 4, y + height, height, 10, mix(BACKGROUND, "#677588", .18))
        self._card(painter, 3, y + 1, width - 7, y + height - 4, height, 10, BACKGROUND, "#AAB7C8")
        self._paint_row(painter, row, line, y)
        self._paint_handle(painter, width - 43, y + height / 2)

    def _paint_fades(self, painter):
        height = self.fade_height
        clear = QColor(255, 255, 255, 0)
        for top, visible in ((0, self.scroll > 0),
                             (self.height() - height, self.scroll + self.height() < self.content_height)):
            if visible and height:
                gradient = QLinearGradient(0, top, 0, top + height)
                gradient.setColorAt(0, clear if top else BACKGROUND)
                gradient.setColorAt(1, BACKGROUND if top else clear)
                painter.fillRect(0, top, self.width(), height, QBrush(gradient))
