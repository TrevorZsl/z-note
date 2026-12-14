"""清除记录与回收站窗口：左侧列表，右侧预览，可还原、永久删除和批量管理。"""
from collections import Counter

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from .editor import STRIKE, draw_checkbox
from .panel import INK, QUIET, STRONG, TEXT, Panel, ScrollView, Text, pointer_work_area, ui_scale
from .popups import NOTE_BG, NOTE_BORDER, Button, Control, MessageBox, draw_rows, ui_font, wrap

SELECTED = "#E9EDF2"
DANGER = "#A44A42"
BOX = 22
EMPTY = {"archives": "还没有清除的待办", "deletedNotes": "回收站为空"}
HINTS = {"archives": "清除的已完成待办会保存在这里，按便签整理。",
         "deletedNotes": "永久删除便签后，已清除的待办记录仍会保留。"}


class Pane(QWidget):
    """圆角描边的底板，内放滚动区和滑块。"""

    def __init__(self, parent, content):
        super().__init__(parent)
        self.view = ScrollView(self, content)

    def place(self, x, y, width, height):
        """直接排好内部，窗口还没显示时也有正确的宽度。"""
        self.setGeometry(x, y, width, height)
        self.view.setGeometry(12, 12, max(1, width - 30), max(1, height - 30))
        self.view.thumb.setGeometry(width - 15, 14, 8, max(1, height - 38))

    def wheelEvent(self, event):
        self.view.wheelEvent(event)

    def mousePressEvent(self, event):
        event.ignore()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(NOTE_BORDER, 1))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 12, 12)


class Row(Control):
    """列表里的一组记录。回收站把编辑时间放在标题下面，同名的清除记录放在右边。"""

    def __init__(self, parent, window, key, name, detail):
        self._window, self.key, self.name, self.detail = window, key, name, detail
        super().__init__(parent, 10)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    @property
    def _recycled(self):
        return self._window.mode == "deletedNotes"

    @property
    def _left(self):
        """勾选框的左边；文字在批量管理时向右让出勾选框。"""
        return 5 if self._recycled else 6

    def fit(self, width):
        title, small = self.metrics(), QFontMetrics(ui_font(9))
        x = self._left + (30 if self._window.batch else 0) + 3
        room = width - x - self._left - 5
        if self._recycled:
            names, details = wrap(self.name, self.font(), room), wrap(self.detail, ui_font(9), room)
            split = 2 + len(names) * title.height() + 6
            height = split + len(details) * small.height() + 6 + 2
            self._parts = [(x, 5, names, TEXT, 10), (x, split + 3, details, INK, 9)]
        elif self.detail is None:
            names = wrap(self.name, self.font(), room)
            height = len(names) * title.height() + 6
            self._parts = [(x, 3, names, TEXT, 10)]
        else:
            names = wrap(self.name, self.font(), width // 2)
            beside = x + round(max(span for _, span in names)) + 6
            details = wrap(self.detail, self.font(), width - beside - self._left - 5)
            height = max(len(names), len(details)) * title.height() + 6
            self._parts = [(left, (height - len(rows) * title.height()) // 2, rows, color, 10)
                           for left, rows, color in ((x, names, TEXT), (beside, details, INK))]
        self.resize(width, height)
        self.update()
        return height

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        x, y = event.position().x() - self._left, event.position().y() - (self.height() - BOX) / 2
        if self._window.batch and 0 <= x <= BOX + 2 and -1 <= y <= BOX + 1:
            self._window.check(self.key, self.key not in self._window.checked)
        else:
            self._window.choose(self.key)

    def paintEvent(self, event):
        painter = QPainter(self)
        if self.key == self._window.selected:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(SELECTED))
            painter.drawRoundedRect(QRectF(self.rect()), 6, 6)
        if self._window.batch:
            draw_checkbox(painter, QRectF(self._left + 1, (self.height() - BOX) // 2, BOX, BOX),
                          self.key in self._window.checked)
        for x, y, rows, color, points in self._parts:
            painter.setFont(ui_font(points))
            painter.setPen(QColor(color))
            draw_rows(painter, x, y, rows)


class Preview(QWidget):
    """右侧预览：先排成一串图形，绘制时只画看得见的部分。"""

    def __init__(self, parent):
        super().__init__(parent)
        self._shapes = []   # (上, 下, 绘制函数)
        self._buttons = []

    def clear(self):
        for button in self._buttons:
            button.hide()
            button.deleteLater()    # 可能正在处理这个按钮的点击
        self._buttons, self._shapes = [], []
        self._font, self._small = ui_font(10), ui_font(9)
        self._line = QFontMetrics(self._font).height()
        self.update()

    def buttons(self, *specs):
        """顶部一排按钮，返回其下内容的起点。"""
        x = 0
        for text, pressed, options in specs:
            button = Button(self, text, pressed, **options)
            button.move(x, 0)
            button.show()
            x += button.width() + 8
            self._buttons.append(button)
        return self._buttons[0].height() + 12

    def _rows(self, x, y, rows, color, font):
        def draw(painter):
            painter.setFont(font)
            painter.setPen(QColor(color))
            draw_rows(painter, x, y, rows)
        self._shapes.append((y, y + len(rows) * QFontMetrics(font).height(), draw))

    def text(self, text, x, y, width, color=TEXT):
        """一段文字，返回下一段的起点。"""
        rows = wrap(text, self._font, width - 16)
        self._rows(x + 7, y + 9, rows, color, self._font)
        return y + 6 + len(rows) * self._line + 6 + 4

    def line(self, line, x, y, width):
        """便签里的一行。"""
        if line["type"] != "todo":
            return self.text(line["text"], x, y, width)
        # 已完成的文字四周留白小一些，与便签正文的删除线位置一致。
        inset = 2 if line["checked"] else 3
        rows = wrap(line["text"], self._font, width - 50)
        left, top, height = x + 38 + inset, y + 6, len(rows) * self._line + 2 * inset
        box = QRectF(x + 6, top + (height - BOX) // 2, BOX, BOX)
        self._shapes.append((top, top + height, lambda painter: draw_checkbox(painter, box, line["checked"])))
        self._rows(left, top + inset, rows, TEXT, self._font)
        if line["checked"]:
            thickness = max(2, round(QFontMetrics(self._font).ascent() * .12))
            for i, (text, _) in enumerate(rows):
                span = QFontMetrics(self._font).horizontalAdvance(text.rstrip())
                bar = QRectF(left, top + inset + i * self._line + (self._line - thickness + 1) // 2, span, thickness)
                self._shapes.append((bar.top(), bar.bottom(),
                                     lambda painter, bar=bar: painter.fillRect(bar, STRIKE)))
        return top + height + 4

    def rule(self, y):
        self._shapes.append((y + 12, y + 13, lambda painter: painter.fillRect(
            QRectF(0, y + 12, self.width(), 1), NOTE_BORDER)))
        return y + 25

    def section(self, title, lines, y, width):
        """双栏便签的一栏：带标题底色的圆角卡片。"""
        top = y + 8
        header = QFontMetrics(self._small).height() + 18
        index = len(self._shapes)
        self._rows(19, top + 10, [(title, 0)], QUIET, self._small)
        y = top + header + 4
        if not lines:
            self._rows(19, y + 9, [("暂无内容", 0)], QUIET, self._font)
            y += self._line + 18
        for line in lines:
            y = self.line(line, 12, y, width - 24)
        bottom = y + 10

        def card(painter):
            path = QPainterPath()
            path.addRoundedRect(QRectF(5.5, top + 1.5, width - 11, bottom - top - 3), 11.5, 11.5)
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setClipPath(path)
            painter.fillRect(QRectF(5, top + 1, width - 10, header - 1), QColor("#F5F7FA"))
            painter.setClipping(False)
            painter.setPen(QPen(NOTE_BORDER, 1))
            painter.drawPath(path)
            painter.restore()
        self._shapes.insert(index, (top, bottom, card))
        return bottom + 12

    def empty(self, text, width, height):
        top = max(0, (height - self._line - 6) // 2)
        left = (width - QFontMetrics(self._font).horizontalAdvance(text)) // 2
        self._rows(left, top + 3, [(text, 0)], QUIET, self._font)

    def mousePressEvent(self, event):
        event.ignore()

    def paintEvent(self, event):
        painter = QPainter(self)
        visible = event.rect()
        for top, bottom, draw in self._shapes:
            if top <= visible.bottom() and bottom >= visible.top():
                draw(painter)


class HistoryWindow(Panel):
    def __init__(self, app):
        super().__init__(app, "清除记录与回收站")
        self.mode, self.selected = "archives", None
        self.close_button.clicked = self._close
        self.batch, self.checked = False, set()
        self.rows = {}
        self.tabs = {mode: Button(self, text, lambda mode=mode: self.switch(mode))
                     for mode, text in (("archives", "已清除待办"), ("deletedNotes", "已删除便签"))}
        self.count = Text(self, "", 10, QUIET)
        self.select_all_button = Button(self, "全选", self.toggle_all)
        self.delete_button = Button(self, "永久删除", self._delete_checked, color=DANGER)
        self.batch_button = Button(self, "批量管理", self.toggle_batch)
        self.hint = Text(self, "", 10, QUIET)
        self.left, self.right = Pane(self, QWidget), Pane(self, Preview)
        area, scale = pointer_work_area(), ui_scale()
        margin = max(8, round(16 * scale))
        self.place(min(round(640 * scale), area.width() - 2 * margin),
                   min(round(480 * scale), area.height() - 2 * margin), area)
        self.refresh()
        self.setFocus()

    # ---- 数据 ----
    def _load(self):
        """把记录按便签归组，最近的在前。"""
        data, mode = self.app.data, self.mode
        sources = {note["id"]: note for note in data["deletedNotes"] + data["notes"]}
        stamp, field = ("clearedAt", "noteId") if mode == "archives" else ("deletedAt", "id")
        self.groups = {}
        for record in sorted(reversed(data[mode]), key=lambda record: record.get(stamp, ""), reverse=True):
            self.groups.setdefault(record[field], []).append(record)
        names = {}
        for key, group in self.groups.items():
            source = sources.get(key, group[0])
            edited = source.get("editedAt") or ""
            names[key] = source.get("title") or "无标题", edited.split(".")[0].replace("T", " ") or "编辑时间未知"
        titles = Counter(name for name, _ in names.values())
        # 清除记录只有重名时才需要用编辑时间区分。
        return {key: (name, edited if mode == "deletedNotes" else " · " + edited if titles[name] > 1 else None)
                for key, (name, edited) in names.items()}

    def refresh(self):
        info = self._load()
        for key, row in list(self.rows.items()):
            if info.get(key) != (row.name, row.detail):
                row.hide()
                row.deleteLater()
                del self.rows[key]
        for key, (name, detail) in info.items():
            if key not in self.rows:
                self.rows[key] = Row(self.left.view.content, self, key, name, detail)
                self.rows[key].show()
        self.rows = {key: self.rows[key] for key in info}
        self.checked &= info.keys()
        self.batch = self.batch and bool(info)
        if self.selected not in info:
            self.selected = None
        self.relayout()

    def _clear_rows(self):
        for row in self.rows.values():
            row.hide()
            row.deleteLater()
        self.rows = {}

    # ---- 布局 ----
    def relayout(self, *, contents=True):
        """contents=False：只更新工具栏。"""
        left, right = 21, self.width() - 21
        y = self.layout_header(left, right, 17) + 18
        x = left
        for mode, tab in self.tabs.items():
            selected = mode == self.mode
            tab.color, tab.fill = (STRONG, SELECTED) if selected else (QUIET, NOTE_BG)
            tab.update()
            tab.move(x, y)
            x += tab.width() + 12
        y = self._layout_batch(x - 12 - left, left, right, y) + 12
        self.hint.set_text(HINTS[self.mode])
        self.hint.fit(right - left)
        self.hint.move(left, y)
        y += self.hint.height() + 12
        column = (right - left) // 3
        height = max(1, self.height() - 17 - y)
        self.left.place(left, y, column - 9, height)
        self.right.place(left + column + 11, y, right - left - column - 11, height)
        if contents:
            self._layout_rows()
            self._show_preview()

    def _layout_batch(self, tabs, left, right, y):
        """右侧的批量按钮；窗口太窄时换到下一行。返回工具栏下边缘。"""
        unit = "组" if self.mode == "archives" else "张"
        everything = bool(self.rows) and len(self.checked) == len(self.rows)
        self.count.set_text(f"已选 {len(self.checked)} {unit}")
        self.select_all_button.set_text("取消全选" if everything else "全选")
        self.batch_button.set_text("取消批量" if self.batch else "批量管理")
        self.batch_button.setEnabled(bool(self.rows))
        self.count.setVisible(self.batch)
        self.select_all_button.setVisible(self.batch)
        self.delete_button.setVisible(self.batch and bool(self.checked))
        height = self.batch_button.height()
        measure = self.count.metrics().horizontalAdvance
        # 按最宽的情况决定是否换行，勾选时工具栏不会跳动。
        needed = tabs + 16 + 3 * 24 + measure("取消全选永久删除取消批量") + measure(f"已选 {len(self.rows)} 组") + 12
        stacked = self.batch and right - left < needed
        if stacked:
            y += height + 8
        x = right
        for button in (self.batch_button, self.delete_button, self.select_all_button):
            if not button.isHidden():
                x -= button.width()
                button.move(x, y)
                x -= 8
        if stacked:
            self.count.move(right - 8 - self.count.width(), y + height)
            return y + height + self.count.height()
        self.count.move(x - self.count.width(), y + (height - self.count.height()) // 2)
        return y + height

    def _layout_rows(self):
        width, y = self.left.view.width(), 4
        for row in self.rows.values():
            row.move(0, y)
            y += row.fit(width) + 8
        self.left.view.resize_content(y - 4)

    def _show_preview(self):
        view, width = self.right.view, self.right.view.width()
        preview = view.content
        preview.clear()
        if self.selected is None:
            preview.empty("请选择一条记录" if self.rows else EMPTY[self.mode], width, view.height())
            view.resize_content(view.height())
            return
        records, key = self.groups[self.selected], self.selected
        if self.mode == "deletedNotes":
            note = records[0]
            y = preview.buttons(("还原", lambda: self.app.recover_note(key), {"color": STRONG, "fill": SELECTED}),
                                ("永久删除", lambda: self._delete_one(key), {"color": DANGER}))
            if note.get("twoColumn"):
                for name, title in (("lines", "左栏"), ("lines2", "右栏")):
                    y = preview.section(title, note.get(name) or [], y, width)
            else:
                for line in note["lines"]:
                    y = preview.line(line, 0, y, width)
        else:
            y = preview.buttons(("永久删除本组", lambda: self._delete_one(key), {"color": DANGER}))
            for record in records:
                y = preview.text("清除于 " + record["clearedAt"].replace("T", " "), 0, y, width, QUIET)
                for item in record["items"]:
                    y = preview.line(item["line"], 0, y, width)
                y = preview.rule(y)
        view.resize_content(y)

    # ---- 选择与批量 ----
    def choose(self, key):
        self.selected = key
        self._repaint_rows()
        self.right.view.set_scroll(0)
        self._show_preview()

    def switch(self, mode):
        self.mode, self.selected, self.batch = mode, None, False
        self.checked.clear()
        self._clear_rows()
        self.left.view.stop_wheel()
        self.left.view.set_scroll(0)
        self.refresh()

    def check(self, key, checked):
        (self.checked.add if checked else self.checked.discard)(key)
        self._checks_changed()

    def toggle_all(self):
        self.checked = set() if len(self.checked) == len(self.rows) else set(self.rows)
        self._checks_changed()

    def _checks_changed(self):
        self.relayout(contents=False)
        self._repaint_rows()

    def _repaint_rows(self):
        for row in self.rows.values():
            row.update()

    def toggle_batch(self):
        self.batch = not self.batch
        self.checked.clear()
        self.relayout()

    # ---- 永久删除 ----
    def _confirm(self, message):
        return MessageBox.ask("永久删除", message, ("永久删除", "取消"), self, permanent=True) == 0

    def _delete(self, keys):
        self.app.delete_records(self.mode, "noteId" if self.mode == "archives" else "id", keys)

    def _delete_checked(self):
        keys = set(self.checked)
        subject = "组清除记录" if self.mode == "archives" else "张便签"
        kept = "已清除的待办记录仍会保留。" if self.mode == "deletedNotes" else ""
        if keys and self._confirm(f"永久删除选中的 {len(keys)} {subject}？此操作无法恢复。{kept}"):
            self._delete(keys)

    def _delete_one(self, key):
        if self._confirm("永久删除这张便签的全部清除记录？此操作无法恢复。" if self.mode == "archives"
                         else "永久删除这张便签？此操作无法恢复，已清除的待办记录仍会保留。"):
            self._delete({key})

    # ---- 窗口 ----
    def wheelEvent(self, event):
        (self.left if event.position().x() < self.right.x() else self.right).wheelEvent(event)

    def present(self):
        if not self.isVisible():
            self.refresh()      # 隐藏期间便签可能改过名
        super().present()

    def _close(self):
        self.dismiss()
        if self.selected is not None:
            self.choose(None)

    def mousePressEvent(self, event):
        self.setFocus()
        super().mousePressEvent(event)
