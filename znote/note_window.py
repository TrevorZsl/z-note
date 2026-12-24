"""便签窗口：工具栏、标题、正文各栏、底栏和四边八向拉伸。"""
from datetime import datetime
import json

from PySide6.QtCore import QMimeData, QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QGuiApplication, QInputMethodEvent, QPainter, QPalette,
                           QPen)
from PySide6.QtWidgets import QLineEdit, QStyle, QStyleOptionFrame, QWidget

from . import lines as ops
from . import platform
from .editor import LINES_MIME, Columns, NoteEditor, from_utf16
from .popups import ContextMenu, Tooltip
from .widgets import ToolButton, VerticalThumb, load_icon

BACKGROUND, BORDER = QColor("#FFFFFF"), QColor("#DFE2E6")
RADIUS = 20
EDGE = 7              # 窗口边缘可拖拽调大小的宽度
CORNER = RADIUS + 4   # 四角斜向拉伸热区
INSET = RADIUS + 4
COLUMN_GAP = 14
MIN_TWO_COLUMN_WIDTH, MIN_HEIGHT = 520, 230
# 工具栏按钮（宽 30）和它后面的间距，左侧从左往右、右侧从右往左。
LEFT_BUTTONS = ("pin", 4), ("arrow-down-to-line", 10)
RIGHT_BUTTONS = ("minus", 7), ("plus", 10), ("trash", 10)
TOOLBAR_LEFT, TOOLBAR_RIGHT, TOOLBAR_COLUMNS = INSET + 3, INSET + 8, 41    # 41：双栏按钮和间距
END = (1 << 30, 1 << 30)    # 光标放到正文末尾，由编辑器收到有效范围


class _TitleEdit(QLineEdit):
    """标题输入框；组词中的拼音也算进宽度。"""

    def __init__(self, chip):
        super().__init__(chip.note.get("title", ""), chip)
        self.preedit, self._preedit_cursor = "", 0
        self.setFrame(False)
        self.setFont(chip.font())
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        palette = self.palette()
        for role, color in ((QPalette.ColorRole.Base, "#FFFFFF"), (QPalette.ColorRole.Text, "#1F2328"),
                            (QPalette.ColorRole.Highlight, "#E2E8F0"),
                            (QPalette.ColorRole.HighlightedText, "#1F2328")):
            palette.setColor(role, QColor(color))
        self.setPalette(palette)
        self.textChanged.connect(chip.refit)
        self.cursorPositionChanged.connect(chip.refit)

    def inputMethodEvent(self, event):
        if not self.preedit and event.preeditString():
            self._original = self.text(), self.selectionStart(), self.selectionLength(), self.cursorPosition()
        composing, self.preedit = self.preedit, event.preeditString()
        self._preedit_cursor = next((item.start for item in event.attributes()
                                     if item.type == QInputMethodEvent.AttributeType.Cursor), len(self.preedit))
        super().inputMethodEvent(event)
        if composing and not self.preedit and not event.commitString():
            self.restore()
        self.parent().refit()

    def restore(self):
        """取消组词：Qt 在组词开始时已删掉选中的文字，这里放回来。"""
        self.preedit = ""
        text, start, length, cursor = self._original
        self.setText(text)
        self.setCursorPosition(cursor)
        if start >= 0:
            self.setSelection(start, length)

    def _visible(self):
        """标题放不下而横向滚动时，返回 (可画范围, 完整露出的字的范围)，否则返回 None。"""
        option = QStyleOptionFrame()
        self.initStyleOption(option)
        area = self.style().subElementRect(QStyle.SubElement.SE_LineEditContents, option, self)
        text, cursor = self.text(), from_utf16(self.text(), self.cursorPosition())
        text = text[:cursor] + self.preedit + text[cursor:]
        if self.preedit:
            cursor += from_utf16(self.preedit, self._preedit_cursor)
        measure = self.fontMetrics().horizontalAdvance
        room = area.width() - 4
        if measure(text) < room or max(map(measure, text)) >= room:   # 放得下，或窄到连一个字都放不下
            return None
        caret = self.cursorRect().x() + 5     # Qt 的光标矩形比光标左缘多出 5 像素
        start, end = area.left(), area.right() + 1
        origin = caret - measure(text[:cursor])
        stops = [origin + measure(text[:index]) for index in range(len(text) + 1)]
        whole = [x for x in stops if start <= x <= end]
        return (start, end), (whole[0], whole[-1]), caret

    def paintEvent(self, event):
        """把两端只露出一部分的字整个盖住。"""
        super().paintEvent(event)
        visible = self._visible()
        if visible is None:
            return
        (start, end), (left, right), caret = visible
        painter = QPainter(self)
        painter.fillRect(start, 0, left - start, self.height(), BACKGROUND)
        right += right == caret     # 留出光标
        painter.fillRect(right, 0, end - right, self.height(), BACKGROUND)

    def center(self):
        """滚动后把看得见的字移到胶囊正中；只在胶囊边框以内显示。"""
        self.grab(QRect(0, 0, 1, 1))    # Qt 在绘制时才更新滚动位置
        visible, chip = self._visible(), self.parent()
        if visible:
            left, right = visible[1]
            self.move(round((chip.width() - left - right) / 2), self.y())
        self.setMask(chip.rect().adjusted(3, 0, -3, 0).translated(-self.pos()))

    def contextMenuEvent(self, event):
        event.accept()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Escape):
            self.parent().commit()
        else:
            super().keyPressEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.parent().commit()


class TitleChip(QWidget):
    """标题胶囊：点击原地改名，回车、Esc 或点到别处保存。"""

    def __init__(self, note, font, changed, parent):
        super().__init__(parent)
        self.note, self._changed = note, changed
        self.edit = None
        self._maximum = 22
        self.setFont(font)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        Tooltip(self, lambda: None if self.edit else "点击修改标题")

    def minimum(self):
        """编辑时放得下一个字、平时放得下省略号的宽度。"""
        return max(map(QFontMetrics(self.font()).horizontalAdvance, "国W😀…")) + 36

    def fit(self, maximum):
        self._maximum = maximum
        self.refit()

    def refit(self):
        metrics = QFontMetrics(self.font())
        text = (self.edit.text() + self.edit.preedit) if self.edit else self.note.get("title")
        width = min(self._maximum, max(44, metrics.horizontalAdvance(text or "无标题") + 36))
        self.resize(width, max(28, metrics.height() + 12))
        if self.edit:
            # Windows 11 样式的输入框左右内边距共占 12 像素，另留光标的位置，少了会切字。
            self.edit.setGeometry(10, 5, max(20, width - 20), self.height() - 10)
            self.edit.center()
        self.update()

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self.edit:
            return
        Tooltip.hide()
        self.window().activateWindow()
        self.edit = _TitleEdit(self)
        self.refit()
        self.edit.show()
        self.edit.setFocus()
        self.edit.selectAll()

    def commit(self):
        if self.edit is None:
            return
        if self.edit.preedit:
            self.edit.restore()
        edit, self.edit = self.edit, None
        self.note["title"] = edit.text().strip()
        edit.hide()
        edit.deleteLater()
        self.refit()
        self._changed()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#E2E4E8"), 1))
        painter.setBrush(BACKGROUND)
        radius = min(11, self.height() // 2)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), radius, radius)
        if self.edit:
            return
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


class ClearLabel(QWidget):
    def __init__(self, font, clicked, parent):
        super().__init__(parent)
        self._clicked = clicked
        self.text, self.enabled_look = "清除已完成", False
        self.setFont(font)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def enterEvent(self, event):
        self.update()

    leaveEvent = enterEvent

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._clicked()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(QColor("#454B52" if self.underMouse() else "#6F7780" if self.enabled_look else "#A9AFB6"))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text)


class Divider(QWidget):
    def paintEvent(self, event):
        if self.height() <= 48:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#C9CED5"))
        painter.drawRoundedRect(QRectF(5, 14, 4, self.height() - 28), 2, 2)


class NoteWindow(QWidget):
    """app 提供保存、新建、删除、归档、显隐和快捷键文字。"""

    def __init__(self, app, note, style, *, transparent=False):
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.app, self.note = app, note
        self.note["color"] = "白"
        self.temporarily_raised = False
        self._grab = None   # 拖动或拉伸：(起始矩形, 起始指针, 边)
        self._frame = None  # 拉伸期间的显示层
        self._cursor_shape = None
        self._reveal_timer = QTimer(self, singleShot=True, timeout=self._end_dock_reveal)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setMinimumHeight(MIN_HEIGHT)
        self.setWindowTitle("z-note")
        self.setWindowOpacity(0 if transparent else note["opacity"])

        title_font = self._use_fonts(style)

        self.buttons = {}
        for name, tip, action in (
                ("pin", lambda: "取消置顶" if note["z"] == "top" else "置顶", lambda: self.toggle_z("top")),
                ("arrow-down-to-line", lambda: "取消置底" if note["z"] == "bottom" else "置底",
                 lambda: self.toggle_z("bottom")),
                ("columns-2", lambda: "切回单栏" if note.get("twoColumn") else "切换双栏", self.toggle_columns),
                ("trash", lambda: "删除便签", lambda: app.remove_note(self)),
                ("plus", lambda: f"新建便签（{app.hotkey_text('new')}）", lambda: app.new_note(animate=True)),
                ("minus", lambda: "隐藏这张便签", lambda: app.animate_note(self, False))):
            button = self.buttons[name] = ToolButton(name, self)
            button.clicked.connect(action)
            Tooltip(button, tip)
        self.chip = TitleChip(note, title_font, self._renamed, self)
        self._fit_minimum()
        self.columns = Columns()
        self.editors, self.thumbs = [], []
        self.divider = Divider(self)
        self.pill = AddPill(self._add_todo, self)
        Tooltip(self.pill, lambda: "添加待办")
        self.clear = ClearLabel(self._small, lambda: app.archive_done(self), self)
        self._add_column("lines")
        if note.get("twoColumn"):
            note.setdefault("lines2", [ops.blank("todo")])
            self._add_column("lines2")

        platform.prepare_window(self)
        platform.apply_z(self)
        self.setGeometry(note["x"], note["y"], note["w"], note["h"])
        self._update_state()
        self.setFocus()     # 显示或激活时光标不自动进正文，免得误敲的键写进便签

    def _use_fonts(self, style):
        """记下底栏字体，返回标题字体。"""
        self.style_ = style
        title_font = QFont(style.font)
        title_font.setPixelSize(round(10 * style.dpi / 72))
        title_font.setBold(True)
        self._small = QFont(style.font)
        self._small.setPixelSize(round(9 * style.dpi / 72))
        return title_font

    def _fit_minimum(self):
        """最窄时工具栏按钮完整，标题框仍放得下一个字；随标题字体变化。"""
        buttons = sum(30 + gap for _, gap in LEFT_BUTTONS + RIGHT_BUTTONS)
        self.setMinimumWidth(TOOLBAR_LEFT + buttons + TOOLBAR_COLUMNS + TOOLBAR_RIGHT + self.chip.minimum())

    def set_style(self, style):
        self.chip.commit()
        self.chip.setFont(self._use_fonts(style))
        self.clear.setFont(self._small)
        for editor in self.editors:
            editor.cancel_drag()
            editor.finish_removal()
            editor.set_style(style)
        self._fit_minimum()
        self._layout()
        self.update()

    # ---- 各栏 ----
    @property
    def editor(self):
        """最近编辑的一栏（窗口未激活时也算），都没有时为左栏。"""
        focused = self.focusWidget()
        return focused if focused in self.editors else self.editors[0]

    @property
    def composing(self):
        return any(editor.composing for editor in self.editors)

    @property
    def grabbed(self):
        return self._grab is not None

    @property
    def resizing(self):
        return self._frame is not None

    def _add_column(self, key):
        editor = NoteEditor(self.note, key, self.style_, self, animations=platform.animations_enabled,
                            columns=self.columns)
        editor.convert_hotkey = lambda: self.app.hotkey_text("convert")
        thumb = VerticalThumb(editor, self)
        editor.edited.connect(self._edited)
        editor.scrolled.connect(thumb.update)
        editor.revealed.connect(thumb.reveal)
        editor.opacity_wheel.connect(lambda step: self.app.set_opacity(
            round(self.app.data["settings"]["opacity"] * 100) + 10 * step))
        editor.menu_requested.connect(self._open_menu)
        self.editors.append(editor)
        self.thumbs.append(thumb)
        editor.show()
        thumb.show()

    def _add_todo(self):
        if self.composing:
            return  # 否则正在输入的拼音会跟着光标跑到新待办里
        self.activateWindow()
        self.editor.add_todo()

    def _open_menu(self, position, actions):
        ContextMenu(position, [*actions, ("复制全部内容", self.copy_all)],
                    {0: self.app.hotkey_text("convert")}, self)

    def copy_all(self):
        """整张便签（含右栏）复制成纯文字，贴到别的便签时仍能认出待办。"""
        lines = [{key: line[key] for key in ("type", "text", "checked")}
                 for editor in self.editors for line in editor.lines]
        if not any(line["text"] for line in lines):
            return  # 空便签不覆盖剪贴板
        data = QMimeData()
        data.setText("\n".join(line["text"] for line in lines))
        if any(line["type"] == "todo" for line in lines):
            data.setData(LINES_MIME, json.dumps(lines, ensure_ascii=False).encode())
        QGuiApplication.clipboard().setMimeData(data)

    def toggle_columns(self):
        if self.composing:
            return
        self.app.motion.finish(self)
        if not self.note.get("visible", True):
            return
        for editor in self.editors:
            editor.cancel_drag()
            editor.finish_removal()
        rect, target = self.geometry(), self.geometry()
        # 换栏和改宽在显示层里一次完成，中间状态不露出来。
        frame = platform.ResizeFrame(self)
        note = self.note
        try:
            if note.get("twoColumn"):
                # 单独的空待办仅作空栏占位；其余内容及空行保留归属，参与往返还原。
                if not self.editors[1].is_empty_column:
                    note["lines"] += [dict(line, mergedColumn=1) for line in note["lines2"]]
                note["twoColumn"] = False
                note.pop("lines2", None)
                self.editors.pop().teardown()
                self.thumbs.pop().deleteLater()
                # 旧双栏数据未记录原宽度，按旧版扩宽比例还原。
                note["w"] = max(self.minimumWidth(), note.pop("singleColumnWidth", round(rect.width() / 1.8)))
                target.setWidth(note["w"])
            else:
                note["singleColumnWidth"] = rect.width()
                right = [dict(line) for line in note["lines"] if line.get("mergedColumn") == 1]
                note["lines"] = [line for line in note["lines"] if line.get("mergedColumn") != 1] or [ops.blank()]
                for line in right:
                    line.pop("mergedColumn")
                note["twoColumn"] = True
                note["lines2"] = right or [ops.blank("todo")]
                self._add_column("lines2")
                # 自动适度加宽，加宽后整体保持在工作区内。
                screen = QGuiApplication.primaryScreen().geometry().width()
                width = min(max(MIN_TWO_COLUMN_WIDTH, round(rect.width() * 1.3)), screen - 24)
                if width > rect.width():
                    note["w"], note["x"] = width, min(rect.x(), max(0, screen - width))
                    target = QRect(note["x"], rect.y(), width, rect.height())
            self.editors[0].reload(caret=END)
            self.columns.reset()
            self.setGeometry(target)
            self._layout()
            self._update_state()
            frame.show_frame(target)
        finally:
            frame.finish()
        self._touched()

    # ---- 状态 ----
    def _touched(self):
        self.note["editedAt"] = datetime.now().isoformat(timespec="microseconds")
        self.app.schedule_save()

    def _renamed(self):
        self._touched()
        self.app.request_dock_refresh()

    def _edited(self):
        self.refresh_status()
        self._touched()
        if not self.note.get("title"):
            self.app.request_dock_refresh()     # 书签显示的是第一行正文

    def refresh_status(self):
        self._layout_footer()
        self.update()

    def _update_state(self):
        for name, active in (("pin", self.note["z"] == "top"), ("arrow-down-to-line", self.note["z"] == "bottom"),
                             ("columns-2", bool(self.note.get("twoColumn")))):
            self.buttons[name].set_active(active)

    def reload(self):
        """数据被整体换掉后重新显示。"""
        for editor in self.editors:
            editor.reload(caret=END)
        self.columns.remember(self.editors[0])
        self.refresh_status()

    def _todo_counts(self):
        todos = [line for editor in self.editors for line in editor.lines if line["type"] == "todo"]
        return sum(line["checked"] for line in todos), len(todos)

    # ---- 显隐与层级 ----
    def nativeEvent(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            result = platform.window_message(self, message)
            if result is not None:
                return True, result
        return False, 0

    def toggle_z(self, state):
        self.app.motion.finish(self)
        self.cancel_dock_reveal()
        previous = self.note["z"]
        self.temporarily_raised = False
        self.note["z"] = "normal" if previous == state else state
        platform.apply_z(self)
        if previous == "bottom" and self.note["z"] == "normal":
            # 置底时窗口可能已经激活，取消后不会再收到激活带来的前移。
            platform.lift(self)
        self._update_state()
        self.app.schedule_save()

    def conceal(self):
        self.app.motion.finish(self, apply_target=False)
        self.cancel_dock_reveal()
        self._cancel_resize()
        self.temporarily_raised = False
        self.note["visible"] = False
        self.hide()
        self.app.schedule_save()
        self.app.request_dock_refresh()

    def reveal(self, temporary_raise=False):
        self.app.motion.finish(self, apply_target=False)
        self.cancel_dock_reveal()
        bottom = self.note["z"] == "bottom"
        self.temporarily_raised = temporary_raise and bottom
        self.note["visible"] = True
        self.show()
        front = not bottom or self.temporarily_raised
        # 先前移到置顶层，再恢复原状态，确保被其他进程覆盖后也能显示到前面。
        if front:
            platform.lift(self, topmost=True)
        platform.apply_z(self)
        if front:
            platform.lift(self)
        self.app.request_dock_refresh()

    def reveal_from_dock_mode(self):
        """关闭收纳时把便签全部前移一秒，再回到各自的层级。"""
        self.reveal()
        self.temporarily_raised = True
        platform.lift(self, topmost=True)
        self._reveal_timer.start(1000)

    @property
    def dock_revealing(self):
        return self._reveal_timer.isActive()

    def cancel_dock_reveal(self):
        if self.dock_revealing:
            self._reveal_timer.stop()
            self._end_dock_reveal()

    def _end_dock_reveal(self):
        self.temporarily_raised = False
        platform.apply_z(self)

    # ---- 布局 ----
    def warm_layout(self):
        """隐藏状态下提前完成布局与正文排版，避免首次显示时同步卡顿。"""
        if self.isVisible():
            return
        self._layout()
        for editor in self.editors:
            if not editor._rows:
                editor._relayout()

    def resizeEvent(self, event):
        self._layout()

    def _layout(self):
        width = self.width()
        # 左右按钮的位置沿用原来的间距。
        x = TOOLBAR_LEFT
        for name, gap in LEFT_BUTTONS:
            self.buttons[name].move(x, 15)
            x += 30 + gap
        right = width - TOOLBAR_RIGHT
        for name, gap in RIGHT_BUTTONS:
            right -= 30
            self.buttons[name].move(right, 15)
            right -= gap
        self.chip.fit(max(22, right - x - TOOLBAR_COLUMNS))
        # 极窄时由双栏按钮让出位置，其余按钮始终完整。
        columns = max(right - 30, x + self.chip.width() + 13)
        self.buttons["columns-2"].setGeometry(columns, 15, max(0, right - columns), 30)
        toolbar = max(48, self.chip.height())
        self.chip.move(x, 6 + (toolbar - self.chip.height()) // 2)

        self._layout_footer()
        top = toolbar + 12
        height = max(20, self.pill.y() - 8 - top)
        available = width - 2 * INSET
        two = len(self.editors) > 1
        self.divider.setVisible(two)
        if not two:
            self.editors[0].setGeometry(INSET, top, available, height)
            self.thumbs[0].setGeometry(width - RADIUS - 10, top + 4, 8, max(12, height - 8))
        else:
            left = (available - COLUMN_GAP) // 2
            for i, (editor, thumb) in enumerate(zip(self.editors, self.thumbs)):
                span = max(1, available - COLUMN_GAP - left) if i else left
                x = INSET + left + COLUMN_GAP if i else INSET
                editor.setGeometry(x, top, span, height)
                # 与分页线两端对齐，滑块不越过分隔线。
                thumb.setGeometry(x + span - 10, top + 13, 8, max(12, height - 26))
            self.divider.setGeometry(INSET + left, top, COLUMN_GAP, max(12, height))
        for thumb in self.thumbs:
            thumb.raise_()

    def _layout_footer(self):
        width, height = self.width(), self.height()
        done, total = self._todo_counts()
        self._status = f"待办 {done}/{total}" if total else ""
        measure = QFontMetrics(self._small).horizontalAdvance
        status = measure(self._status)
        edge = max(12, min(24, round(width * .06)))
        available = width - 2 * edge
        text = "清除已完成"
        label = max(status, measure(text))
        if available - 2 * label - 20 < 64:
            text = "清除完成"
            label = max(status, measure(text))
        gap = min(10, max(6, (available - 2 * label - 36) // 2))
        pill_width = min(112, max(36, available - 2 * label - 2 * gap))
        pill_height = min(max(36, self.chip.height()), pill_width - 4)
        self.pill.setGeometry((width - pill_width) // 2, height - 10 - pill_height, pill_width, pill_height)
        self.clear.text, self.clear.enabled_look = text, done > 0
        size = measure(text), QFontMetrics(self._small).height()
        center = (self.pill.x() + pill_width + width) / 2, self.pill.y() + pill_height / 2
        self.clear.setGeometry(round(center[0] - size[0] / 2), round(center[1] - size[1] / 2), *size)
        self.clear.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), BACKGROUND)
        painter.setPen(BORDER)
        painter.drawRect(0, 0, self.width() - 1, self.height() - 1)
        painter.setFont(self._small)
        painter.setPen(QColor("#666D75"))
        painter.drawText(QRect(0, self.pill.y(), self.pill.x(), self.pill.height()),
                         Qt.AlignmentFlag.AlignCenter, self._status)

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
        if self._cursor_shape != shape:
            self._cursor_shape = shape
            self.setCursor(platform.drag_cursor(shape))

    @staticmethod
    def resized(rect, dx, dy, edges, minimum):
        """按拖动距离算新矩形；对侧边始终不动。"""
        left, right, top, bottom = edges
        width = max(minimum, rect.width() + (dx if right else -dx if left else 0))
        height = max(MIN_HEIGHT, rect.height() + (dy if bottom else -dy if top else 0))
        return QRect(rect.x() + rect.width() - width if left else rect.x(),
                     rect.y() + rect.height() - height if top else rect.y(), width, height)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self.app.motion.finish(self)
        if not self.note.get("visible", True):
            return
        edges = self._edges(event.position())
        self._grab = self.geometry(), event.globalPosition(), edges
        if any(edges):
            self.activateWindow()
            for editor in self.editors:
                editor.finish_removal()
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
        minimum = max(self.minimumWidth(), MIN_TWO_COLUMN_WIDTH if self.note.get("twoColumn") else 0)
        target = self.resized(rect, dx, dy, edges, minimum)
        if target != self.geometry():
            self.setGeometry(target)
            self._frame.show_frame(target)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._end_grab()

    def closeEvent(self, event):
        if event.spontaneous():     # Alt+F4 等同减号；程序退出时的关闭照常进行
            event.ignore()
            self.app.animate_note(self, False)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._cancel_resize()

    def changeEvent(self, event):
        if event.type() == event.Type.ActivationChange and not self.isActiveWindow():
            self._cancel_resize()   # 拉伸途中切走窗口，恢复原来的大小

    def _cancel_resize(self):
        if self._frame is not None:
            self.setGeometry(self._grab[0])
            self._frame.show_frame(self._grab[0])
            self._end_grab()

    def settle(self):
        """退出前收尾：提交正在输入的标题，记下最终位置。"""
        self._end_grab()
        self.chip.commit()
        self.note["x"], self.note["y"] = self.x(), self.y()

    def _end_grab(self):
        if self._grab is None:
            return
        self._grab = None
        if self._frame is not None:
            frame, self._frame = self._frame, None
            frame.finish()
        rect = self.geometry()
        self.note.update(x=rect.x(), y=rect.y(), w=rect.width(), h=rect.height())
        self.app.schedule_save()
