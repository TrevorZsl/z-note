"""拖动排序的过程和画面：手里的卡片、其他行让位、松手后归位。

每一行看到的位置 = 排版位置 + 偏移。排版或滚动一变，先把位置差补进偏移，画面不动，
再让偏移回到 0。换位、松手、放弃都走这一条。数据只在松手时由编辑器写入一次。
"""
import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from . import motion
from .motion import Spring

WINDOW_EDGE = 7             # 窗口边缘的拉伸区，拖到这里就算离开便签
INK = 24, 30, 42            # 阴影和细边的颜色
SHADOWS = (.15, 15, 4.5), (.09, 2.5, .75)   # (不透明度, 模糊, 下移)，尺寸按 96 DPI
CARD_PAD = 28               # 卡片图四周留给阴影的宽度
CARD_HANDLE = QColor("#6B7380")
PIXEL_REST, FADE_REST = (.5, 20), (.004, .2)    # 位置、不透明度离终点多近算静止


def rubber(y, room, scale):
    """卡片拖出正文上下边时带阻力；行比正文区还高时直接跟手。"""
    def give(over):
        return 7 * scale * (1 - math.exp(-over / (30 * scale)))
    if room < 0:
        return y
    return -give(-y) if y < 0 else room + give(y - room) if y > room else y


def _shadow(painter, rect, radius, blur, alpha):
    """由外到内叠圆角矩形，累计出高斯模糊的截面。"""
    def level(inset):
        return .5 * (1 + math.erf(inset / (blur / 2) / math.sqrt(2)))
    steps, reach, half = max(8, round(blur * .75)), blur * 1.5, rect.height() / 2
    peak, before = 2 * level(half) - 1, 0.0     # 卡片比模糊范围矮时，中间也达不到最深
    for i in range(steps + 1):
        inset = -reach + 2 * reach * i / steps
        if half - inset <= .5:
            break
        now = level(inset) * peak
        painter.setBrush(QColor(*INK, round(255 * alpha * (now - before) / (1 - before))))
        before = now
        corner = max(1, min(radius - min(inset, 0), half - inset))
        painter.drawRoundedRect(rect.adjusted(inset, inset, -inset, -inset), corner, corner)


def _pixmap(width, height, ratio, color):
    pixmap = QPixmap(math.ceil(width * ratio), math.ceil(height * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(color)
    return pixmap


class CardImage:
    """画好的卡片。文字单独画在不透明的底上，字形和正文里的一致；
    外框在文字处留空，两张图合起来淡入时文字不会变淡。"""

    def __init__(self, editor, line, row):
        width, height, scale = editor.width(), row.height, editor.style_.dpi / 96
        ratio = editor.devicePixelRatioF()
        self.pad = pad = math.ceil(CARD_PAD * scale)
        body = QRectF(-2 * scale, .5 * scale, width + 4 * scale, height - scale)
        radius = min(5.5 * scale, height / 3)

        # 阴影左右拉伸也不变，只生成一小段再拉开。
        side = 2 * pad
        slim = _pixmap(2 * side + 2, height + 2 * pad, ratio, Qt.GlobalColor.transparent)
        painter = QPainter(slim)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.translate(pad, pad)
        span = body.adjusted(0, 0, 2 * side + 2 - 2 * pad - width, 0)
        for alpha, blur, drop in SHADOWS:
            _shadow(painter, span.translated(0, drop * scale), radius, blur * scale, alpha)
        painter.end()

        full, tall = width + 2 * pad, height + 2 * pad
        self.frame = _pixmap(full, tall, ratio, Qt.GlobalColor.transparent)
        painter = QPainter(self.frame)
        for x, w, source, source_w in ((0, side, 0, side), (side, full - 2 * side, side, 1),
                                       (full - side, side, side + 2, side)):
            if w > 0:
                painter.drawPixmap(QRectF(x, 0, w, tall), slim, QRectF(
                    source * ratio, 0, source_w * ratio, tall * ratio))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(*INK, 18), 1))
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawRoundedRect(body.translated(pad, pad), radius, radius)

        left, top = 10, math.ceil(2 * scale)    # 避开圆角和细边
        self.inner = QRectF(left, top, max(1, width - 2 * left), max(1, height - 2 * top))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        painter.fillRect(self.inner.translated(pad, pad), Qt.GlobalColor.transparent)
        painter.end()
        self.text = _pixmap(self.inner.width(), self.inner.height(), ratio, QColor("#FFFFFF"))
        painter = QPainter(self.text)
        painter.translate(-self.inner.topLeft())
        editor.paint_card_row(painter, line, row, CARD_HANDLE)
        painter.end()


class DragCard(QWidget):
    """盖在正文上面的卡片，可以越出编辑器的边界和两栏之间的空隙。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()

    def place(self, image, x, y, opacity):
        """x、y 是行的左上角在窗口内的位置。"""
        self._content = image, x, y, opacity
        left, top = math.floor(x) - image.pad, math.floor(y) - image.pad
        size = image.frame.deviceIndependentSize()
        self.setGeometry(left, top, math.ceil(size.width()) + 1, math.ceil(size.height()) + 1)
        if self.isHidden():
            self.show()
            self.raise_()
        self.update()

    def paintEvent(self, event):
        image, x, y, opacity = self._content
        painter = QPainter(self)
        painter.setOpacity(opacity)
        painter.translate(x - self.x(), y - self.y())
        painter.drawPixmap(QPointF(-image.pad, -image.pad), image.frame)
        painter.drawPixmap(image.inner.topLeft(), image.text)


class _Held:
    """手里的一行。落点是 destination 栏的第 slot 格。"""

    def __init__(self, owner, source, pointer):
        self.owner, self.source, self.line = owner, source, owner.lines[source]
        self.destination, self.slot = owner, source
        self.press = pointer
        self.rows, self.images = {owner: owner._rows[source]}, {}
        self.lift, self.slip_x, self.slip_y = Spring(), Spring(), Spring()
        self.speed, self.carry = Spring(), 0.0  # 自动滚动的速度和不足一像素的余量
        self.trail = []                         # 最近的 (时刻, y)，算松手速度
        self.x = self.y = 0.0                   # 行左上角在窗口内的位置

    def row(self, editor):
        """被拖的行按该栏宽度排版。"""
        if editor not in self.rows:
            self.rows[editor] = editor.measure(self.line)
        return self.rows[editor]

    def image(self, editor):
        if editor not in self.images:
            self.images[editor] = CardImage(editor, self.line, self.row(editor))
        return self.images[editor]


class _Landing:
    """松手后正在归位的一行；纵向偏移和其他行一样记在 shifts 里。"""

    def __init__(self, line, editor, image, x, lift):
        self.line, self.editor, self.image = line, editor, image
        self.shift_x, self.lift = Spring(x), lift


class RowDrag:
    """一张便签各栏共用的拖动。"""

    def __init__(self, columns):
        self.columns = columns
        self.held = self.landing = None
        self.shifts, self.fades = {}, {}    # id(行) → 纵向偏移、不透明度
        self.busy = False                   # 从按下到落稳，期间由这里决定各行的位置
        self.card = self._landing_card = self._timer = None
        self._still = False                 # 系统关闭了动画
        self._clock = self._last = self._quiet = 0.0
        self._shown = None

    # ---- 位置 ----
    def gap(self, editor):
        """拖来的行给这一栏多出的高度。"""
        held = self.held
        if held is None or held.destination is not editor or held.owner is editor or editor.is_empty_column:
            return 0
        return held.row(editor).height

    def _layout(self, editor):
        """[(行, 排版, 顶边)]，不含手里的行，已让出空位；视口坐标，未加偏移。"""
        held, y = self.held, editor.pad_y - editor.scroll
        rows = list(zip(editor.lines, editor._rows))
        gap = held.slot if held and held.destination is editor else None
        if gap is not None and held.owner is not editor and editor.is_empty_column:
            return [(*rows[0], y)]  # 占位待办原地淡出，不参与排版
        result = []
        for line, row in rows:
            if held and line is held.line:
                continue
            if len(result) == gap:
                y += held.row(editor).height
            result.append((line, row, y))
            y += row.height
        return result

    def _seen(self):
        """每一行此刻看到的 (位置, 速度)。"""
        result = {}
        for editor in self.columns.editors:
            for line, _, top in self._layout(editor):
                shift = self.shifts.get(id(line))
                result[id(line)] = (top + shift.x, shift.v) if shift else (top, 0.0)
        return result

    def _carry_over(self, before):
        """排版已经变了：把差值补进偏移，画面留在原处。"""
        self.shifts = {}
        if self._still:
            return
        for editor in self.columns.editors:
            limit = editor.height()     # 相差超过一屏时从一屏外滑回
            for line, _, top in self._layout(editor):
                y, speed = before.get(id(line), (top, 0.0))
                if y != top or speed:
                    self.shifts[id(line)] = Spring(max(-limit, min(limit, y - top)), speed)

    def visible_rows(self, editor):
        """[(行, 排版, 顶边, 不透明度)]，只含看得见的行，浮起的行不在内。"""
        floating = self.landing and self.landing.line
        result, height = [], editor.height()
        for line, row, top in self._layout(editor):
            if line is floating:
                continue
            shift, fade = self.shifts.get(id(line)), self.fades.get(id(line))
            y = top + (shift.x if shift else 0)
            if y < height and y + row.height > 0:
                result.append((line, row, self._snap(editor, y), fade.x if fade else 1.0))
        return result

    def floats(self, editor):
        """浮起的行 [(行, 排版, x, y, 是否在手里)]，坐标相对这一栏。"""
        result = []
        for line, home, x, y, held in self._floating():
            row = self.held.row(home) if held else home._rows[self._index(home, line)]
            result.append((line, row, x - editor.x(), y - editor.y(), held))
        return result

    def _floating(self):
        if self.landing:
            landing, editor = self.landing, self.landing.editor
            shift = self.shifts.get(id(landing.line))
            top = editor._row_top(self._index(editor, landing.line)) - editor.scroll
            if self.held:
                top = next(y for line, _, y in self._layout(editor) if line is landing.line)
            yield (landing.line, editor, editor.x() + self._snap(editor, landing.shift_x.x),
                   editor.y() + self._snap(editor, top + (shift.x if shift else 0)), False)
        if self.held:
            held = self.held
            yield (held.line, held.destination, self._snap(held.owner, held.x), self._snap(held.owner, held.y), True)

    @staticmethod
    def _index(editor, line):
        return next(i for i, item in enumerate(editor.lines) if item is line)

    @staticmethod
    def _snap(editor, value):
        """取整到物理像素，文字和勾选框一起动。"""
        ratio = editor.devicePixelRatioF()
        return round(value * ratio) / ratio

    # ---- 手势 ----
    def press(self, owner, source):
        parent = owner.parentWidget()
        if self.card is None:
            self.card, self._landing_card = DragCard(parent), DragCard(parent)
            self._timer = QTimer(parent, timerType=Qt.TimerType.PreciseTimer, timeout=self._tick)
        self._still = not owner._animations()
        line = owner.lines[source]
        y, _ = self._seen()[id(line)]
        x = 0.0
        held = _Held(owner, source, owner._pointer)
        if self.landing and self.landing.line is line:     # 归位途中接住
            x, held.lift = self.landing.shift_x.x, self.landing.lift
            held.images[owner] = self.landing.image
            self.landing = None
            self.card, self._landing_card = self._landing_card, self.card
            self._landing_card.hide()
        self.shifts.pop(id(line), None)
        held.grab_x, held.grab_y = owner._pointer.x() - x, owner._pointer.y() - y
        held.scrolls = {editor: editor.scroll for editor in self.columns.editors}
        self.held = held
        self.busy, self._quiet = True, 0.0
        if self._still:
            held.lift.x = 1.0
        else:
            target_x, target_y = self._pointer_position()
            held.slip_x.x, held.slip_y.x = owner.x() + x - target_x, owner.y() + y - target_y
        self._place()
        self._last = time.monotonic()
        self._timer.start(motion.frame_interval(owner.screen().refreshRate()))
        self._draw()

    def _pointer_position(self):
        """指针要求卡片所在的位置，窗口坐标。单栏只上下动。"""
        held = self.held
        editor, point = held.destination, held.owner.mapToParent(held.owner._pointer)
        room = editor.height() - held.row(editor).height
        y = rubber(point.y() - editor.y() - held.grab_y, room, editor.style_.dpi / 96)
        x = point.x() - held.grab_x if len(self.columns.editors) > 1 else editor.x()
        return x, editor.y() + y

    def _place(self):
        """按指针更新卡片位置和落点。拖到便签外面时空位回到原处。"""
        held = self.held
        point = held.owner.mapToParent(held.owner._pointer)
        edge = WINDOW_EDGE
        held.away = not held.owner.parentWidget().rect().adjusted(edge, edge, -edge, -edge).contains(point.toPoint())
        editor = held.owner if held.away else min(
            self.columns.editors, key=lambda e: max(e.x() - point.x(), point.x() - e.x() - e.width(), 0))
        previous = held.destination
        held.destination = editor
        x, y = self._pointer_position()
        held.x, held.y = x + held.slip_x.x, y + held.slip_y.x
        held.destination = previous
        slot = held.source if held.away else self._nearest(editor, held.y - editor.y() + editor.scroll)
        if (editor, slot) == (previous, held.slot):
            return
        before = self._seen()
        held.destination, held.slot = editor, slot
        if editor is not previous:
            previous.set_scroll(previous.scroll)    # 空位移走后，可滚动的高度变小
        self._carry_over(before)

    def _nearest(self, editor, y):
        """离卡片上沿最近的格子。新格子要近出一截才换，停在分界线上不会来回跳。"""
        held = self.held
        current = held.slot if held.destination is editor else None
        if held.owner is not editor and editor.is_empty_column:
            return 0
        top, distances = editor.pad_y, []
        for line, row in zip(editor.lines, editor._rows):
            if line is not held.line:
                distances.append(abs(top - y))
                top += row.height
        distances.append(abs(top - y))
        best = min(range(len(distances)), key=distances.__getitem__)
        if current is not None and distances[best] + 4 * editor.style_.dpi / 96 >= distances[current]:
            return current
        return best

    def release(self, commit):
        """松手。换了位置时由 commit(目标栏, 原行号, 新行号) 写入数据。"""
        self._place()
        held = self.held
        if held.destination is held.owner and held.slot == held.source:
            self.cancel()
            return
        self._land(held.destination, lambda: commit(held.destination, held.source, held.slot))

    def cancel(self):
        """放弃：各行滑回原处，滚动位置还原。"""
        held = self.held

        def put_back():
            for editor, scroll in held.scrolls.items():
                editor.set_scroll(scroll)
        self._land(held.owner, put_back)

    def _land(self, editor, change):
        held, before = self.held, self._seen()
        x, y, image = held.x, held.y, held.image(held.destination)
        scale = editor.style_.dpi / 96
        speed = 0.0
        if held.trail and held.trail[-1][0] > held.trail[0][0]:
            (t0, y0), (t1, y1) = held.trail[0], held.trail[-1]
            speed = max(-200 * scale, min(200 * scale, (y1 - y0) / (t1 - t0)))
        self.held = self.landing = None     # 上一行还在归位时直接到位
        change()
        self.busy, self._quiet = True, 0.0
        self._carry_over(before)
        self._landing_card.hide()
        if self._still:
            self.card.hide()
            self.settle()
            return
        for column in self.columns.editors:     # 拖空的栏补上的占位待办淡入
            if column.is_empty_column and id(column.lines[0]) not in before:
                self.fades[id(column.lines[0])] = Spring()
        top = editor._row_top(self._index(editor, held.line)) - editor.scroll
        shift = y - editor.y() - top
        if shift * speed < 0:       # 朝空位去的速度不超过弹簧能刹住的程度，不会冲过头
            speed = math.copysign(min(abs(speed), motion.GLIDE * abs(shift)), speed)
        self.shifts[id(held.line)] = Spring(shift, speed)
        self.landing = _Landing(held.line, editor, image, x - editor.x(), held.lift)
        # 换用另一层，手里那层立即空出来。
        self.card, self._landing_card = self._landing_card, self.card
        self._last = time.monotonic()
        self._timer.start(motion.frame_interval(editor.screen().refreshRate()))
        self._draw()

    def settle(self):
        """立即结束归位，停在最终位置。手里还拿着时不动。"""
        if not self.busy or self.held:
            return
        self.landing, self.shifts, self.fades = None, {}, {}
        self.busy = False
        self._timer.stop()
        self.card.hide()
        self._landing_card.hide()
        for editor in self.columns.editors:
            editor._restart_blink()
            editor.update()

    # ---- 逐帧 ----
    def _tick(self):
        now = time.monotonic()
        elapsed, self._last = min(.05, now - self._last), now
        self.advance(elapsed)

    def _step(self, spring, target, rate, dt, rest):
        if self._still:
            spring.x, spring.v = float(target), 0.0
        else:
            spring.step(target, rate, dt, rest)

    def advance(self, dt):
        """推进 dt 秒。位置只取决于经过的时间，与出帧快慢无关。"""
        self._clock += dt
        held, landing = self.held, self.landing
        for key, shift in list(self.shifts.items()):
            self._step(shift, 0, motion.GLIDE, dt, PIXEL_REST)
            if not shift.x and not shift.v:
                del self.shifts[key]
        hidden = held.destination.lines[0] if held and held.destination is not held.owner \
            and held.destination.is_empty_column else None
        if hidden is not None:
            self.fades.setdefault(id(hidden), Spring(1.0))
        for key, fade in list(self.fades.items()):
            target = 0 if hidden is not None and key == id(hidden) else 1
            self._step(fade, target, motion.LIFT, dt, FADE_REST)
            if target and fade.x == 1 and not fade.v:
                del self.fades[key]
        if landing:
            self._step(landing.lift, 0, motion.GLIDE, dt, FADE_REST)
            self._step(landing.shift_x, 0, motion.GLIDE, dt, PIXEL_REST)
            if not landing.lift.x and not landing.shift_x.x and id(landing.line) not in self.shifts:
                self.landing = None
                self._landing_card.hide()
        if held:
            self._step(held.lift, 1, motion.LIFT, dt, FADE_REST)
            self._step(held.slip_x, 0, motion.GLIDE, dt, PIXEL_REST)
            self._step(held.slip_y, 0, motion.GLIDE, dt, PIXEL_REST)
            self._auto_scroll(dt)
            self._place()
            held.trail.append((self._clock, held.y))
            while self._clock - held.trail[0][0] > .06:
                held.trail.pop(0)
        elif not (self.landing or self.shifts or self.fades):
            self._quiet += dt
            if self._quiet >= motion.CARET_BACK:
                self.settle()
                return
        self._draw()

    def _auto_scroll(self, dt):
        held, editor = self.held, self.held.destination
        scale, y = editor.style_.dpi / 96, held.owner.mapToParent(held.owner._pointer).y() - editor.y()
        zone = min(32 * scale, editor.height() / 4)
        depth = (y - zone) / zone if y < zone else (y - editor.height() + zone) / zone if (
            y > editor.height() - zone) else 0
        moved = abs(held.owner._pointer.y() - held.press.y()) > 4 * scale
        wanted = math.copysign(min(2, depth * depth) * 150 * scale, depth) if moved and not held.away else 0
        held.speed.step(wanted, 16, dt, PIXEL_REST)
        held.carry += held.speed.x * dt
        step = int(held.carry)
        held.carry -= step
        if step and editor.set_scroll(editor.scroll + step):
            editor.revealed.emit()

    def _draw(self):
        """只在画面有变化时重画。"""
        floating = [(item[2], item[3]) for item in self._floating()]
        lifts = self.held and self.held.lift.x, self.landing and self.landing.lift.x
        shown = (floating, lifts, [s.x for s in self.shifts.values()], [f.x for f in self.fades.values()],
                 [e.scroll for e in self.columns.editors], self.held and (self.held.destination, self.held.slot))
        if shown == self._shown:
            return
        self._shown = shown
        for _, editor, x, y, held in self._floating():
            if held:
                self.card.place(self.held.image(editor), x, y, self.held.lift.x)
            else:
                self._landing_card.place(self.landing.image, x, y, self.landing.lift.x)
        for editor in self.columns.editors:
            editor.update()
