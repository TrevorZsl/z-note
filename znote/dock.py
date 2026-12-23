"""右侧收纳：主入口、便签书签和一键隐藏按钮，各是一个贴边的小窗口。"""
import math
import time

from PySide6.QtCore import QPoint, QPointF, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFontMetrics, QGuiApplication, QPainter
from PySide6.QtWidgets import QApplication, QWidget

from . import motion, platform
from .panel import ui_scale
from .popups import NOTE_BG, ContextMenu, SideTooltip, ui_font
from .widgets import load_icon

OVERHANG = 24   # 窗口右端伸出屏幕，可见部分只保留系统绘制的左圆角


def work_area():
    """主显示器去掉任务栏后的范围：(左, 上, 右, 下)。"""
    area = QGuiApplication.primaryScreen().availableGeometry()
    return area.left(), area.top(), area.left() + area.width(), area.top() + area.height()


def screen_on_right():
    """主屏右边是否紧挨着另一块屏幕。"""
    primary = QGuiApplication.primaryScreen().geometry()
    beside = QRect(primary.width(), 0, 1, primary.height())
    return any(screen.geometry().intersects(beside) for screen in QGuiApplication.screens())


def note_label(note):
    """标题，没有时取第一行有内容的正文。"""
    title = (note.get("title") or "").strip()
    if title:
        return title
    for key in ("lines", "lines2"):
        for line in note.get(key) or []:
            for text in line.get("text", "").splitlines():
                if text.strip():
                    return text.strip()
    return ""


def moved(event, press):
    delta = event.globalPosition().toPoint() - press
    return max(abs(delta.x()), abs(delta.y())) >= 5


class EdgeWindow(QWidget):
    """贴在屏幕右边缘的圆角小窗口。"""

    def __init__(self, dock, width, height):
        Flag = Qt.WindowType
        super().__init__(None, Flag.Tool | Flag.FramelessWindowHint | Flag.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)    # 切到其他应用时不隐藏
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dock, self.base_width, self.bar_height = dock, width, height
        self.extension = 0      # 悬停时向左多伸出的宽度
        self.slide_offset = 0   # 展开/收起时向右缩回屏幕边缘的距离
        self.y_position = 0     # 未裁切时的上边缘
        self._clipped = 0       # 滚动到边缘时，上方被裁掉的高度
        self._press = None
        platform.round_window(self, small=True)

    @property
    def visible_width(self):
        return self.base_width + self.extension

    def place_at(self, y, batch=None, *, lift=True):
        shown = self.isVisible()
        self.move_to(y, batch=batch)
        if not shown:
            self.show()
        if lift or not shown:
            platform.lift(self, topmost=True)

    def move_to(self, y, *, viewport=None, batch=None):
        self.y_position = round(y)
        self.reposition(viewport, batch)

    def reposition(self, viewport=None, batch=None):
        top, bottom = self.y_position, self.y_position + self.bar_height
        if viewport is not None:
            top, bottom = max(top, viewport[0]), min(bottom, viewport[1])
        if self._clipped != top - self.y_position:
            self._clipped = top - self.y_position
            self.update()
        edge = QGuiApplication.primaryScreen().geometry().width()
        slide = min(self.visible_width, max(0, round(self.slide_offset)))
        # 滑动时只平移，宽度不变：逐帧改宽度会重建画布而掉帧。
        width = self.visible_width + OVERHANG
        if screen_on_right():   # 右端只到屏幕边缘，不露到右边的屏幕上；系统阴影不会跨屏
            slide = min(slide, self.visible_width - 1)
            width = self.visible_width - slide
        rect = QRect(edge - self.visible_width + slide, top, width, bottom - top)
        if batch is not None and self.isVisible():
            batch.append((self, rect))  # 已显示的窗口稍后一次性提交
        else:
            self.setGeometry(rect)

    def wheelEvent(self, event):
        pixels = event.pixelDelta().y()
        if pixels:  # 触控板连续发送小位移，攒够一行再移动一行
            self.dock.trackpad_pixels += pixels
            rows = int(self.dock.trackpad_pixels / self.dock._row_step)
            self.dock.trackpad_pixels -= rows * self.dock._row_step
            self.dock.wheel(120 * rows)
        else:
            self.dock.wheel(event.angleDelta().y())

    def closeEvent(self, event):
        event.ignore()      # 点过之后按 Alt+F4 也不消失

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.translate(0, -self._clipped)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.draw(painter)

    def draw_icon(self, painter, icon, x, y):
        size = icon.deviceIndependentSize()
        painter.drawPixmap(QPointF(round(x - size.width() / 2), round(y - size.height() / 2)), icon)


class Bookmark(EdgeWindow):
    """一张便签的书签：点击显示或隐藏，拖动排序，右键移到回收站。"""
    TITLE_X, RIGHT_PADDING, HOVER_EXTENSION = 24, 6, 12

    def __init__(self, dock, note_id):
        super().__init__(dock, dock.bookmark_width, dock.bookmark_height)
        self.note_id = note_id
        self.label = self._text = ""
        self.note_visible = self.hovered = self._menu_open = False
        self._hover = QTimer(self, interval=16, timerType=Qt.TimerType.PreciseTimer, timeout=self._hover_frame)
        # 只有标题被截断或缩写时才提示全名，并多停留一会儿再出现。
        self.tip = SideTooltip(self, lambda: self.label if self._text != self.label and dock.idle(transition=False)
                               else "", work_area)

    def set_label(self, label, visible, compact=None):
        """compact：位置不够时使用的缩写，例如 #12。"""
        measure = QFontMetrics(self.dock.font()).horizontalAdvance
        limit = self.base_width - self.TITLE_X - self.RIGHT_PADDING
        text = label
        if compact and measure(text) > limit:
            text = text.replace(" ", "", 1)
            if measure(text) > limit:
                text = compact
        if measure(text) > limit:
            while text and measure(text + "…") > limit:
                text = text[:-1]
            text += "…"
        if (self.label, self._text, self.note_visible) != (label, text, visible):
            self.label, self._text, self.note_visible = label, text, visible
            self.update()

    def draw(self, painter):
        painter.fillRect(0, 0, self.width(), self.bar_height, NOTE_BG if self.note_visible else QColor("#F0F3F7"))
        painter.setFont(self.dock.font())
        painter.setPen(QColor("#1F2328"))
        painter.drawText(QRect(self.TITLE_X, 0, self.width(), self.bar_height),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._text)
        if self.note_visible:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#7A838E"))
            painter.drawEllipse(QPointF(15, self.bar_height // 2), 2.5, 2.5)

    # ---- 悬停伸出 ----
    def slide(self, target):
        if self.dock.sorting is self or self.dock.scrolling or self.dock.animating:
            return
        self._hover.stop()
        if target == self.extension:
            return
        self._slide = self.extension, target, time.perf_counter()
        self._hover.start()
        self._hover_frame()

    def _hover_frame(self):
        origin, target, began = self._slide
        progress = min(1, (time.perf_counter() - began) / motion.DOCK_HOVER)
        self.extension = round(origin + (target - origin) * motion.ease_out(progress, 2))
        self.reposition()
        if progress == 1:
            self._hover.stop()

    def settle(self):
        """停止伸缩动画，直接到位。"""
        self._hover.stop()
        self.extension = self.HOVER_EXTENSION if self.hovered else 0

    def set_hovered(self, hovered):
        self.hovered = hovered
        self.slide(self.HOVER_EXTENSION if hovered else 0)

    def enterEvent(self, event):
        self.set_hovered(True)
        self.dock.pointer_entered_item()

    def leaveEvent(self, event):
        if not self._menu_open:
            self.set_hovered(False)

    # ---- 点击、排序与菜单 ----
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            self.open_menu()
        elif event.button() == Qt.MouseButton.LeftButton and not self.dock.scrolling:
            self._press = event.globalPosition().toPoint(), event.position().y() + self._clipped

    def mouseMoveEvent(self, event):
        dock = self.dock
        if dock.sorting is self:
            dock.preview_sort(self, event.globalPosition(), self._press[1])
        elif self._press and moved(event, self._press[0]):
            if dock.expanded and not dock.animating:
                self._hover.stop()
                self.tip.cancel()
                dock.sorting = self
                platform.lift(self, topmost=True)
                dock.preview_sort(self, event.globalPosition(), self._press[1])
            else:
                self._press = None

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self.dock.sorting is self:
            self.dock.finish_sort(self, event.globalPosition())
        elif self._press:
            self._press = None
            self.dock.app.toggle_docked_note(self.note_id)

    def open_menu(self):
        dock = self.dock
        if not dock.idle():
            return
        self._press = None
        self.tip.cancel()

        def delete():
            note = dock.app.notes.get(self.note_id)
            if note is not None:
                dock.app.remove_note(note)

        def right_click_again(point):
            # 再次右键本书签只关闭；右键其他书签则切换到它的菜单。
            other = QApplication.widgetAt(point)
            if isinstance(other, Bookmark) and other is not self:
                other.open_menu()

        def closed():
            self._menu_open = False
            if dock.bookmarks.get(self.note_id) is self and QApplication.widgetAt(QCursor.pos()) is not self:
                self.set_hovered(False)

        # 菜单以书签完全伸出后的左缘为准、垂直居中，不盖住书签，切换书签时位置一致。
        edge = QGuiApplication.primaryScreen().geometry().width()
        anchor = QPoint(edge - self.base_width - self.HOVER_EXTENSION - 6, self.y() + self.height() // 2)
        # 菜单打开后书签会收到“离开”，这里保持伸出，关闭后再按鼠标位置决定是否缩回。
        self._menu_open = True
        self.set_hovered(True)
        ContextMenu(anchor, [("移到回收站", delete)], {}, dock, compact=True,
                    on_right_click=right_click_again, closed=closed)


class HideAllButton(EdgeWindow):
    """书签组最下面的一键隐藏按钮，点击等同“隐藏所有便签”。"""

    def __init__(self, dock):
        super().__init__(dock, 40, dock.bookmark_height)
        self._icon = load_icon("panel-right-close", 20, "active")
        self.tip = SideTooltip(self, lambda: "隐藏所有便签" if dock.idle(transition=False) else "", work_area)

    def draw(self, painter):
        painter.fillRect(0, 0, self.width(), self.bar_height, NOTE_BG)
        # 左侧有系统阴影，视觉中心偏左，图标右移 2px 补偿。
        self.draw_icon(painter, self._icon, self.base_width / 2 + 2, self.bar_height / 2)

    def enterEvent(self, event):
        self.dock.pointer_entered_item()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.dock.idle():
            self._press = event.globalPosition().toPoint()

    def mouseMoveEvent(self, event):
        if self._press and moved(event, self._press):
            self._press = None

    def mouseReleaseEvent(self, event):
        pressed, self._press = self._press, None
        if pressed and self.dock.idle():
            self.dock.app.hide_all()


class SideDock(EdgeWindow):
    """主入口，管理书签组的展开、滚动和排序。"""
    ENTRY_GAP, ROW_GAP, MAX_BOOKMARKS = 10, 4, 15

    def __init__(self, app):
        font = ui_font(10)
        metrics = QFontMetrics(font)
        text = max(metrics.horizontalAdvance(label) for label in ("z-note", "展开", "收起"))
        width = max(88, text + 42)  # 左侧留给三角，右侧保留文字留白
        self.bookmark_width = round(width * 1.14)
        self.bookmark_height = max(32, metrics.height() + 10)
        super().__init__(self, width, max(34, metrics.height() + 16))
        self.trackpad_pixels = 0
        self.setFont(font)
        self.app = app
        self.expanded = False
        self._expand_progress = 0.0  # 0 收起，1 展开；用于错峰侧滑与三角平滑旋转
        self.sorting = None     # 正在拖动排序的书签
        self.bookmarks = {}
        self._rows = []
        self._offset = 0        # 书签组第一行在全部便签中的序号
        self._capacity = 1
        self._dragged = False
        self._drag_anchor = None
        self._disclosure = load_icon("disclosure-right", 9), load_icon("disclosure-down", 9)
        precise = {"interval": motion.TICK_MS, "timerType": Qt.TimerType.PreciseTimer}
        self._transition = QTimer(self, timeout=self._transition_frame, **precise)
        self._scroll = QTimer(self, timeout=self._scroll_frame, **precise)
        self._empty = QTimer(self, singleShot=True, interval=1200, timeout=SideTooltip.hide)
        self._hover_open = QTimer(self, singleShot=True, interval=round(motion.DOCK_HOVER_OPEN * 1000),
                                  timeout=self._open_on_hover)
        self._hover_watch = QTimer(self, interval=50, timeout=self._check_hover_leave)
        self._outside_since = None
        self._hover_opened_at = None
        self._hover_suppressed = False
        self.hide_all_button = HideAllButton(self)
        # 接上、拔掉或重新排列屏幕后，窗口右端要不要伸出去会变。
        for screen in QGuiApplication.screens():
            screen.geometryChanged.connect(self._screens_changed)
        QGuiApplication.instance().screenAdded.connect(self._screen_added)
        QGuiApplication.instance().screenRemoved.connect(self._screens_changed)

    def _screen_added(self, screen):
        screen.geometryChanged.connect(self._screens_changed)
        self._screens_changed()

    def _screens_changed(self, *_):
        self.app.request_dock_refresh()

    def refont(self):
        """只换字体，书签尺寸不变。"""
        self.setFont(ui_font(10))
        for bookmark in self.bookmarks.values():
            bookmark.update()

    @property
    def animating(self):
        return self._transition.isActive()

    @property
    def scrolling(self):
        return self._scroll.isActive()

    def idle(self, *, transition=True):
        return self.sorting is None and not self.scrolling and not (transition and self.animating)

    def draw(self, painter):
        painter.fillRect(0, 0, self.width(), self.bar_height, NOTE_BG)
        text = "z-note" if self.hover_expand_enabled else (
            "收起" if self.expanded else "展开" if self.underMouse() and self._rows else "z-note")
        center = self.base_width // 2 + 8
        # 补偿英文小写字形的视觉中心偏下。
        area = QRect(center - self.base_width, -2 if text == "z-note" else 0, 2 * self.base_width, self.bar_height)
        painter.setFont(self.font())
        painter.setPen(QColor("#1F2328"))
        painter.drawText(area, Qt.AlignmentFlag.AlignCenter, text)
        progress = self._expand_progress
        if 0 < progress < 1:
            eased = motion.ease_out(progress, 3)
            icon = self._disclosure[0]
            size = icon.deviceIndependentSize()
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.translate(19, self.bar_height / 2 - eased)
            painter.rotate(90 * eased)
            painter.drawPixmap(QPointF(-size.width() / 2, -size.height() / 2), icon)
            painter.restore()
        else:
            opened = progress >= 1
            self.draw_icon(painter, self._disclosure[opened], 19, self.bar_height / 2 - opened)

    # ---- 数据 ----
    def _sync_blank_numbers(self):
        """没有标题和内容的便签显示为“便签 N”，返回各便签的编号。"""
        data = self.app.data
        settings = data["settings"]
        previous = settings.get("sideDockBlankNumbers", {})
        retained = {note["id"] for key in ("notes", "deletedNotes") for note in data[key]}
        numbers = {identity: number for identity, number in previous.items()
                   if identity in retained and type(number) is int and number > 0
                   } if isinstance(previous, dict) else {}
        if settings.get("sideDock", True):
            # 只有仍显示为“便签 N”的便签占号（含隐藏的）。新编号取占号中的最大值 + 1；
            # 还原或重新变空的便签，原号未被占用时沿用。
            used, waiting = set(), []
            for note in data["notes"]:
                if note_label(note):
                    continue
                number = numbers.get(note["id"])
                if number is not None and number not in used:
                    used.add(number)
                else:
                    waiting.append(note["id"])
            for number, identity in enumerate(waiting, max(used, default=0) + 1):
                numbers[identity] = number
        if numbers != previous:
            settings["sideDockBlankNumbers"] = numbers
            self.app.schedule_save()
        return numbers

    def refresh(self):
        settings = self.app.data["settings"]
        remaining = {note["id"]: note for note in self.app.data["notes"] if note["id"] in self.app.notes}
        order = settings.get("sideDockOrder", [])
        ordered = [remaining.pop(key) for key in (order if isinstance(order, list) else ())
                   if isinstance(key, str) and key in remaining]
        active = [note["id"] for note in ordered]
        if active != order:
            settings["sideDockOrder"] = active
            self.app.schedule_save()
        self._rows = ordered + list(remaining.values())
        self._sync_blank_numbers()
        if not settings.get("sideDock", True):
            self._stop_hover()
            self._hover_suppressed = False
            self._hide_empty_tip()
            self._transition.stop()
            self.expanded, self._expand_progress, self._offset = False, 0.0, 0
            self._clear_bookmarks()
            self.hide()
            return
        if self._rows:
            self._hide_empty_tip()
        else:
            self._stop_hover()
            self._hover_suppressed = False
            self.expanded, self._expand_progress = False, 0.0
            self._transition.stop()
        self.update()
        if not self.animating:
            self._layout(self._drag_anchor if self._dragged and self._press else None)

    def _bookmark_for(self, note):
        identity = note["id"]
        if identity not in self.bookmarks:
            self.bookmarks[identity] = Bookmark(self, identity)
        window, label, compact = self.bookmarks[identity], note_label(note), None
        if not label:
            numbers = self.app.data["settings"].get("sideDockBlankNumbers", {})
            # 滚动或动画可能赶在排队的刷新之前绘制，此时编号还没分配。
            number = numbers[identity] if identity in numbers else self._sync_blank_numbers()[identity]
            label, compact = f"便签 {number}", f"#{number}"
        window.set_label(label, note.get("visible", True), compact)
        return window

    def _remove_bookmark(self, identity):
        window = self.bookmarks.pop(identity)
        window.tip.cancel()
        window.hide()
        window.deleteLater()

    def _clear_bookmarks(self):
        self._cancel_scroll()
        self.sorting = None
        for identity in list(self.bookmarks):
            self._remove_bookmark(identity)
        self._hide_button()

    def _hide_button(self):
        self.hide_all_button.tip.cancel()
        self.hide_all_button.hide()

    # ---- 布局 ----
    @property
    def _row_step(self):
        return self.bookmark_height + self.ROW_GAP

    @property
    def _first_row(self):
        return self._bar_y + self.bar_height + self.ENTRY_GAP

    def _layout(self, y=None, *, animate=False):
        self._cancel_scroll()
        if self.sorting is not None:
            self.sorting._press = None
            self.sorting.settle()
            self.sorting = None
        self._transition.stop()
        _, work_top, _, work_bottom = work_area()
        travel = max(1, work_bottom - work_top - self.bar_height - 16)
        ratio = min(1, max(0, self.app.data["settings"].get("sideDockY", 0.5)))
        self._anchor_y = work_top + 8 + round(travel * ratio) if y is None else y
        button = self.hide_all_button
        if not self.expanded:
            self._bar_y = int(min(work_bottom - 8 - self.bar_height, max(work_top + 8, self._anchor_y)))
            if animate:
                windows = sorted(self.bookmarks.values(), key=lambda window: window.y_position)
                if button.isVisible():
                    windows.append(button)
                if windows or self.y_position != self._bar_y:
                    self._animate_layout([(window, window.y_position) for window in windows])
                    return
            self._expand_progress = 0.0
            self._offset = 0
            self._clear_bookmarks()
            self.place_at(self._bar_y)
            self.update()
            return
        # 一键隐藏按钮固定占书签组最下面一行；它出现或消失时书签的容量和位置都不变。
        button_room = self.ENTRY_GAP + button.bar_height
        room = work_bottom - work_top - 16 - self.bar_height - self.ENTRY_GAP - button_room
        self._capacity = max(1, min(self.MAX_BOOKMARKS, (room + self.ROW_GAP) // self._row_step))
        self._offset = min(max(0, self._offset), max(0, len(self._rows) - self._capacity))
        page = self._rows[self._offset:self._offset + self._capacity]
        group = (self.bar_height + self.ENTRY_GAP + len(page) * self._row_step - self.ROW_GAP + button_room)
        self._bar_y = int(max(work_top + 8, min(self._anchor_y, work_bottom - 8 - group)))
        if y is not None:
            self._anchor_y = self._bar_y
        for identity in self.bookmarks.keys() - {note["id"] for note in page}:
            self._remove_bookmark(identity)
        slots = [(self._bookmark_for(note), self._first_row + i * self._row_step) for i, note in enumerate(page)]
        if any(note.get("visible", True) for note in self._rows):
            slots.append((button, self._first_row + len(page) * self._row_step - self.ROW_GAP + self.ENTRY_GAP))
        else:
            self._hide_button()
        if animate:
            self._animate_layout(slots)
            return
        batch = []
        self._expand_progress = 1.0
        # 拖动主入口时窗口层级不变，已显示的书签不必每次移动都重新置顶。
        lift = y is None
        self.place_at(self._bar_y, batch, lift=lift)
        for window, target in slots:
            window.slide_offset = 0
            window.setWindowOpacity(1)
            window.place_at(target, batch, lift=lift)
        platform.move_windows(batch)
        self.update()

    def _animate_layout(self, slots):
        start_y = self.y_position
        start_progress = self._expand_progress
        opening = self.expanded
        moving = []
        for window, target in slots:
            if isinstance(window, Bookmark):
                window._hover.stop()
                window.tip.cancel()
            elif window is self.hide_all_button:
                window.tip.cancel()
            if not window.isVisible():
                window.slide_offset = window.visible_width
                window.setWindowOpacity(0)
                window.place_at(target)
            moving.append((window, window.y_position, target))
        platform.lift(self, topmost=True)
        self.update()
        base = motion.DOCK_OPEN if opening else motion.DOCK_CLOSE
        remaining = abs((1.0 if opening else 0.0) - start_progress)
        duration = base * max(0.25, remaining)
        self._move = start_y, self._bar_y, start_progress, duration, moving, time.perf_counter()
        self._transition.start()

    def _transition_frame(self):
        start_y, end_y, start_progress, duration, moving, began = self._move
        opening = self.expanded
        elapsed = (time.perf_counter() - began) / duration
        if elapsed >= 1:
            self._expand_progress = 1.0 if opening else 0.0
            self._layout()
            if opening:
                self._restore_hover()
            return
        target_progress = 1.0 if opening else 0.0
        progress = start_progress + (target_progress - start_progress) * elapsed
        self._expand_progress = progress
        bar_ease = motion.ease_out(elapsed, 4 if opening else 3)
        batch = []
        if start_y != end_y:
            self.move_to(start_y + (end_y - start_y) * bar_ease, batch=batch)
        count = len(moving)
        stagger_span = min(motion.DOCK_STAGGER, 0.085 * max(0, count - 1))
        item_window = 1.0 - stagger_span
        for index, (window, origin_y, target_y) in enumerate(moving):
            delay = (index / max(1, count - 1)) * stagger_span if count > 1 else 0.0
            local = min(1.0, max(0.0, (progress - delay) / item_window))
            if opening:
                motion_t = motion.ease_out(local, 4)
                opacity = min(1.0, local / 0.45) if local > 0 else 0.0
            else:
                back = 1.0 - local
                motion_t = 1.0 - (0.35 * back + 0.65 * back * back)
                opacity = max(0.0, 1.0 - (back ** 1.4) * 0.85) if local > 0 else 0.0
            slide = round((1.0 - motion_t) * window.visible_width)
            y = origin_y + (target_y - origin_y) * bar_ease if origin_y != target_y else target_y
            if abs(window.windowOpacity() - opacity) > 1e-3:
                window.setWindowOpacity(opacity)
            if window.slide_offset != slide or window.y_position != round(y):
                window.slide_offset = slide
                window.move_to(y, batch=batch)
        platform.move_windows(batch)
        self.update()

    # ---- 滚动 ----
    def wheel(self, delta):
        if (not self.expanded or not delta or self._press or self.sorting
                or any(window._press for window in self.bookmarks.values())):
            return
        steps = -int(delta / 120) or (-1 if delta > 0 else 1)
        target = min(max(0, self._offset + steps), max(0, len(self._rows) - self._capacity))
        if target == self._offset:
            return
        if not self.scrolling:
            if self.animating:
                self._layout()
            for window in self.bookmarks.values():
                window._hover.stop()
                window.tip.cancel()
            self._scroll_position = self._offset
            self._scroll_pixels = self._offset * self._row_step
            self._scroll.start()
        self._scroll_origin, self._scroll_began = self._scroll_position, time.perf_counter()
        self._offset = target

    def _scroll_frame(self):
        elapsed = min(1, (time.perf_counter() - self._scroll_began) / motion.DOCK_SCROLL)
        self._scroll_position = self._offset if elapsed == 1 else (
            self._scroll_origin + (self._offset - self._scroll_origin) * motion.ease_out(elapsed, 3))
        shift = round(self._scroll_position * self._row_step)
        if shift != self._scroll_pixels:
            self._scroll_pixels = shift
            self._show_scrolled(shift)
        if elapsed == 1:
            self._scroll.stop()
            self._restore_hover()

    def _show_scrolled(self, shift):
        first, top = shift // self._row_step, self._first_row
        viewport = top, top + self._capacity * self._row_step - self.ROW_GAP
        visible, entering, batch = set(), [], []
        for i, note in enumerate(self._rows[first:first + self._capacity + 1], first):
            y = top + i * self._row_step - shift
            if y >= viewport[1] or y + self.bookmark_height <= top:
                continue
            visible.add(note["id"])
            if note["id"] in self.bookmarks:
                self.bookmarks[note["id"]].move_to(y, viewport=viewport, batch=batch)
            else:
                entering.append((note, y))
        platform.move_windows(batch)
        for identity in self.bookmarks.keys() - visible:
            self._remove_bookmark(identity)
        for note, y in entering:
            window = self._bookmark_for(note)
            window.move_to(y, viewport=viewport)
            window.show()
            platform.lift(window, topmost=True)

    def _cancel_scroll(self):
        if self.scrolling:
            self._scroll.stop()
            for window in self.bookmarks.values():
                window.settle()

    def _restore_hover(self):
        under_pointer = QApplication.widgetAt(QCursor.pos())
        for window in self.bookmarks.values():
            window.tip.cancel()
            window.set_hovered(window is under_pointer)
            if window.hovered:
                window.tip.start()

    # ---- 排序 ----
    def _page_at_drop(self, bookmark, point):
        page = self._rows[self._offset:self._offset + self._capacity]
        y = round(point.y()) - self._first_row
        edge = QGuiApplication.primaryScreen().geometry().width()
        left = edge - self.bookmark_width - Bookmark.HOVER_EXTENSION
        if left <= point.x() < edge and 0 <= y < len(page) * self._row_step - self.ROW_GAP:
            source = next(i for i, note in enumerate(page) if note["id"] == bookmark.note_id)
            page.insert(y // self._row_step, page.pop(source))
        return page

    def preview_sort(self, bookmark, point, grip):
        batch = []
        for i, note in enumerate(self._page_at_drop(bookmark, point)):
            window, y = self.bookmarks[note["id"]], self._first_row + i * self._row_step
            if window is not bookmark and window.y_position != y:
                window.move_to(y, batch=batch)
        bookmark.move_to(max(0, point.y() - grip), batch=batch)
        platform.move_windows(batch)

    def finish_sort(self, bookmark, point):
        page = self._page_at_drop(bookmark, point)
        visible = slice(self._offset, self._offset + len(page))
        if page == self._rows[visible]:
            self._layout()
            return
        rows = self._rows.copy()
        rows[visible] = page
        self.app.data["settings"]["sideDockOrder"] = [note["id"] for note in rows]
        self.refresh()
        self.app.schedule_save()

    # ---- 悬停展开与自动回收 ----
    @property
    def hover_expand_enabled(self):
        return bool(self.app.data["settings"].get("sideDockHoverExpand", False))

    def _stop_hover(self):
        self._hover_open.stop()
        self._hover_watch.stop()
        self._outside_since = None
        self._hover_opened_at = None

    def sync_hover_mode(self):
        """切换「悬停展开收纳」开关后同步定时器。"""
        self.update()
        if not self.hover_expand_enabled or not self.app.data["settings"].get("sideDock", True) or not self._rows:
            self._stop_hover()
            self._hover_suppressed = False
            return
        if self.expanded:
            self._outside_since = None
            if not self._hover_watch.isActive():
                self._hover_watch.start()

    def _keep_open_rect(self):
        """展开期间覆盖主入口、书签列、空隙与一键隐藏按钮的连续保持区。"""
        edge = QGuiApplication.primaryScreen().geometry().width()
        scale = ui_scale()
        h_margin, v_margin = round(12 * scale), round(10 * scale)
        left = edge - self.bookmark_width - Bookmark.HOVER_EXTENSION - h_margin
        page_count = min(self._capacity, max(0, len(self._rows) - self._offset))
        bottom = self._bar_y + self.bar_height
        if page_count:
            bottom = self._first_row + page_count * self._row_step - self.ROW_GAP
            if any(note.get("visible", True) for note in self._rows):
                bottom += self.ENTRY_GAP + self.hide_all_button.bar_height
        top = min(self._bar_y, self.y_position) - v_margin
        bottom = max(bottom, self.y_position + self.bar_height) + v_margin
        return QRect(left, top, edge - left, max(1, bottom - top))

    def _busy_with_interaction(self):
        return (self.sorting is not None or self._press is not None or self.scrolling
                or self.hide_all_button._press is not None
                or any(b._press is not None or b._menu_open for b in self.bookmarks.values()))

    def _pointer_in_dock(self, point=None):
        pos = QCursor.pos() if point is None else point
        if self._keep_open_rect().contains(pos):
            return True
        under = QApplication.widgetAt(pos)
        return under is self or under is self.hide_all_button or under in self.bookmarks.values()

    def _expand_from_hover(self, *, by_hover=True):
        self._hover_open.stop()
        self._outside_since = None
        self._hover_suppressed = False
        if not self.expanded:
            self.expanded = True
            self._hover_opened_at = time.perf_counter() if by_hover else None
            self._layout(animate=True)
        if not self._hover_watch.isActive():
            self._hover_watch.start()

    def _open_on_hover(self):
        if (not self.hover_expand_enabled or self.expanded or not self._rows
                or self._press is not None or self._hover_suppressed):
            return
        if self.geometry().contains(QCursor.pos()):
            self._expand_from_hover(by_hover=True)

    def pointer_entered_item(self):
        if not self.hover_expand_enabled:
            return
        if self.expanded:
            self._outside_since = None
            if not self._hover_watch.isActive():
                self._hover_watch.start()
        elif self.animating and self._rows and not self._hover_suppressed:
            self._expand_from_hover(by_hover=True)

    def _check_hover_leave(self):
        if not self.hover_expand_enabled or not self.expanded:
            self._stop_hover()
            return
        if self._busy_with_interaction() or self._pointer_in_dock():
            self._outside_since = None
            return
        now = time.perf_counter()
        if self._outside_since is None:
            self._outside_since = now
        elif now - self._outside_since >= motion.DOCK_HOVER_LEAVE:
            self._stop_hover()
            self.expanded = False
            self._layout(animate=True)

    # ---- 主入口 ----
    def enterEvent(self, event):
        self.update()
        if not self.hover_expand_enabled or not self._rows or self._press is not None or self._hover_suppressed:
            return
        if self.expanded:
            self._outside_since = None
            if not self._hover_watch.isActive():
                self._hover_watch.start()
        elif self.animating:
            self._expand_from_hover(by_hover=True)
        else:
            self._hover_open.start()

    def leaveEvent(self, event):
        self._hover_open.stop()
        self._hover_suppressed = False
        self._hide_empty_tip()
        self.update()

    def _hide_empty_tip(self):
        if self._empty.isActive():
            self._empty.stop()
            SideTooltip.hide()

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self._hover_open.stop()
        self._outside_since = None
        if self.scrolling:
            self._layout()
        self._press = event.globalPosition().toPoint(), self.y_position
        self._dragged, self._drag_anchor = False, None

    def mouseMoveEvent(self, event):
        if self._press is None:
            return
        if not self._dragged and moved(event, self._press[0]):
            self._dragged = True
            self._hide_empty_tip()
        if self._dragged:
            self._layout(self._press[1] + event.globalPosition().toPoint().y() - self._press[0].y())
            self._drag_anchor = self._anchor_y

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self._press is None:
            return
        self._press = None
        if self._dragged:
            _, top, _, bottom = work_area()
            travel = max(1, bottom - top - self.bar_height - 16)
            self.app.data["settings"]["sideDockY"] = min(1, max(0, (self._anchor_y - top - 8) / travel))
            self.app.schedule_save()
            self._dragged, self._drag_anchor = False, None
        elif not self._rows:
            SideTooltip.show_for(self, "暂无便签", work_area())
            self._empty.start()
        elif self.hover_expand_enabled:
            if not self.expanded:
                self._expand_from_hover(by_hover=False)
            elif (self._hover_opened_at is None
                  or time.perf_counter() - self._hover_opened_at >= motion.DOCK_HOVER_CLICK_GUARD):
                self._stop_hover()
                self._hover_suppressed = True
                self.expanded = False
                self._layout(animate=True)
        else:
            self.expanded = not self.expanded
            self._layout(animate=True)

    # ---- 便签动画 ----
    def motion_offset(self, note_id, rect):
        """便签显示、隐藏时朝自己书签方向偏移的距离，至多 24px；没有可见书签时原地淡入淡出。"""
        bookmark = self.bookmarks.get(note_id)
        if not self.expanded or bookmark is None or not bookmark.isVisible() or not bookmark.windowOpacity():
            return 0, 0
        x, y = rect.x() + rect.width() // 2, rect.y() + rect.height() // 2
        bar_x = bookmark.x() + bookmark.visible_width // 2
        bar_y = bookmark.y() + bookmark.height() // 2
        screen = QGuiApplication.screenAt(QPoint(x, y))
        if screen is None or screen != QGuiApplication.screenAt(QPoint(bar_x, bar_y)):
            return 0, 0
        work = screen.availableGeometry()
        if not work.contains(rect):
            return 0, 0
        dx, dy = bar_x - x, bar_y - y
        scale = 24 / max(24, math.hypot(dx, dy))
        return (min(work.right() - rect.right(), max(work.left() - rect.left(), int(dx * scale))),
                min(work.bottom() - rect.bottom(), max(work.top() - rect.top(), int(dy * scale))))

    def hide_all_offset(self, rect):
        """收纳展开时隐藏全部便签统一向右轻滑至多 24px；收起、跨屏或靠边越界时原地淡出。"""
        if not self.expanded or not self.isVisible():
            return 0, 0
        x, y = rect.x() + rect.width() // 2, rect.y() + rect.height() // 2
        bar_x, bar_y = self.x() + self.visible_width // 2, self.y() + self.height() // 2
        screen = QGuiApplication.screenAt(QPoint(x, y))
        if screen is None or screen != QGuiApplication.screenAt(QPoint(bar_x, bar_y)):
            return 0, 0
        work = screen.availableGeometry()
        if not work.contains(rect):
            return 0, 0
        return min(work.right() - rect.right(), 24), 0

    def stop(self):
        self._stop_hover()
        self._hide_empty_tip()
        self._transition.stop()
        self._expand_progress = 0.0
        self._clear_bookmarks()
        self.hide()
