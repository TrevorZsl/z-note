"""设置窗口：启动、外观、快捷键、更新和数据位置。"""
import math
import sys
import threading
import webbrowser

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

import storage
import updater
from version import APP_VERSION

from . import hotkeys, platform
from .fonts import FONT_CHOICES
from .panel import INK, QUIET, STRONG, TEXT, CheckBox, Panel, ScrollView, Text, pointer_work_area, ui_scale
from .popups import NOTE_BG, NOTE_BORDER, Button, Control, MessageBox, Tooltip

RADIUS = 20
LINE_HEIGHT = 1.27      # 界面版雅黑的行高与字号之比
FOCUSED = QColor("#94A3B8")
LEFT_MIDDLE = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft


def rounded_box(painter, widget, radius, color=NOTE_BORDER, shift=0.0):
    """shift=0.5 时边线正好落在一个像素上。"""
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(color, 1))
    painter.setBrush(NOTE_BG)
    painter.drawRoundedRect(QRectF(widget.rect()).adjusted(1 + shift, 1 + shift, shift - 1, shift - 1),
                            radius, radius)


class Slider(QWidget):
    """带刻度的滑杆，按刻度一格一格吸附。"""
    INSET = 12

    def __init__(self, parent, minimum, maximum, step, value, changed):
        super().__init__(parent)
        self.minimum, self.maximum, self.step, self._changed = minimum, maximum, step, changed
        self.value = self._snap(value)
        self._pressed = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def _snap(self, value):
        value = self.minimum + round((value - self.minimum) / self.step) * self.step
        return min(self.maximum, max(self.minimum, value))

    def set_value(self, value):
        value = self._snap(value)
        if value != self.value:
            self.value = value
            self.update()
            self._changed(value)

    def mousePressEvent(self, event):
        self._pressed = event.button() == Qt.MouseButton.LeftButton
        self.mouseMoveEvent(event)

    def mouseMoveEvent(self, event):
        if self._pressed:
            fraction = (event.position().x() - self.INSET) / max(1, self.width() - 2 * self.INSET)
            self.set_value(self.minimum + fraction * (self.maximum - self.minimum))

    def mouseReleaseEvent(self, event):
        self._pressed = False

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            self.set_value(self.value + (self.step if event.key() == Qt.Key.Key_Right else -self.step))
        else:
            super().keyPressEvent(event)

    def focusInEvent(self, event):
        self.update()

    focusOutEvent = focusInEvent

    def paintEvent(self, event):
        painter = QPainter(self)
        left, right, middle = self.INSET, self.width() - self.INSET, self.height() / 2
        x = left + (right - left) * (self.value - self.minimum) / (self.maximum - self.minimum)
        count = (self.maximum - self.minimum) // self.step
        for index in range(count + 1):
            tick = left + (right - left) * index / count
            painter.fillRect(QRectF(round(tick), middle + 12, 1, 3), QColor("#8E9CAC" if tick <= x else "#D8DEE5"))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        for end, color in ((right, "#E9EDF1"), (x, "#7D8C9D")):
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(QRectF(left, middle - 3, end - left, 6), 3, 3)
        painter.setBrush(QColor("#E6EAF0"))
        painter.drawEllipse(QPointF(x, middle + 1), 9, 9)
        painter.setPen(QPen(QColor("#64748B" if self.hasFocus() else "#9CA9B8"), 1))
        painter.setBrush(NOTE_BG)
        painter.drawEllipse(QPointF(x, middle), 8.5, 8.5)


class _FontMenu(Control):
    """字体下拉菜单，宽度与选择框一致。"""

    def __init__(self, selector):
        super().__init__(selector, 10)
        Flag = Qt.WindowType
        self.setWindowFlags(Flag.Popup | Flag.FramelessWindowHint | Flag.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setMouseTracking(True)
        self._selector, self._keys = selector, list(FONT_CHOICES)
        self._selected = self._keys.index(selector.key)
        self._row = max(30, self.metrics().height() + 14)
        area = pointer_work_area()
        width, height = min(area.width(), selector.width()), 12 + self._row * len(self._keys)
        origin = selector.mapToGlobal(QPoint())
        y = origin.y() + selector.height() + 4
        if y + height > area.bottom() + 1:
            y = max(area.top(), origin.y() - height - 4)
        self.setGeometry(max(area.left(), min(origin.x(), area.right() + 1 - width)), y, width, height)
        platform.round_window(self)
        selector._attach_menu(self)
        self.show()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.ActivationChange and not self.isActiveWindow():
            self.close()
        super().changeEvent(event)

    def closeEvent(self, event):
        self._selector._detach_menu(self)
        super().closeEvent(event)

    def _at(self, point):
        index = int((point.y() - 6) // self._row)
        return index if 5 <= point.x() < self.width() - 5 and 0 <= index < len(self._keys) else None

    def _select(self, index):
        self._selected = index
        self.update()

    def _activate(self, index):
        self.close()
        self._selector.choose(self._keys[index])

    def mouseMoveEvent(self, event):
        index = self._at(event.position())
        if index is not None:
            self._select(index)

    def mousePressEvent(self, event):
        index = self._at(event.position())
        if index is None:
            # Windows 上同一次按下仍可能被重放到字体框。
            self._selector._dismissed_at = event.timestamp()
            self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay)
            self.close()
        else:
            self._activate(index)

    def keyPressEvent(self, event):
        Key = Qt.Key
        if event.key() in (Key.Key_Up, Key.Key_Down):
            self._select((self._selected + (1 if event.key() == Key.Key_Down else -1)) % len(self._keys))
        elif event.key() in (Key.Key_Return, Key.Key_Enter, Key.Key_Space):
            self._activate(self._selected)
        elif event.key() in (Key.Key_Escape, Key.Key_Tab):
            self.close()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), NOTE_BG)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for index, key in enumerate(self._keys):
            row = QRect(5, 6 + index * self._row, self.width() - 10, self._row)
            if index == self._selected:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#F2F3F5"))
                painter.drawRoundedRect(QRectF(row), 7, 7)
            painter.setPen(QColor(TEXT))
            painter.drawText(row.adjusted(11, 0, 0, 0), LEFT_MIDDLE, FONT_CHOICES[key])
            if key == self._selector.key:
                middle, right = row.top() + self._row / 2, self.width()
                painter.setPen(QPen(QColor(INK), 2))
                painter.drawPolyline(QPolygonF([QPointF(right - 26, middle), QPointF(right - 22, middle + 4),
                                                QPointF(right - 15, middle - 4)]))


class FontSelector(Control):
    def __init__(self, parent, key, changed):
        self.key, self._changed = key, changed
        self._menu = None
        self._dismissed_at = None
        super().__init__(parent, 10)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def _attach_menu(self, menu):
        if self._menu is not None and self._menu is not menu:
            self._menu.close()
        self._menu = menu
        self.update()

    def _detach_menu(self, menu):
        if self._menu is menu:
            self._menu = None
            self.update()

    def _open_menu(self):
        if self._menu is not None and self._menu.isVisible():
            self._menu.close()
            return
        _FontMenu(self)

    def refont(self):
        super().refont()
        metrics = self.metrics()
        # 滑杆与它同宽；最小宽度按字号算，各字体下一致。
        self.resize(max(round(self.font().pixelSize() * 10.5),
                        max(metrics.horizontalAdvance(label) for label in FONT_CHOICES.values()) + 44),
                    metrics.height() + 16)

    def choose(self, key):
        self.key = key
        self.update()
        self._changed(key)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.timestamp() != self._dismissed_at:
            self._open_menu()

    def keyPressEvent(self, event):
        Key = Qt.Key
        if event.key() in (Key.Key_Return, Key.Key_Enter, Key.Key_Space, Key.Key_Down, Key.Key_Up):
            self._open_menu()
        else:
            super().keyPressEvent(event)

    def hideEvent(self, event):
        if self._menu is not None:
            self._menu.close()
        super().hideEvent(event)

    def focusInEvent(self, event):
        self.update()

    focusOutEvent = focusInEvent

    def paintEvent(self, event):
        painter = QPainter(self)
        rounded_box(painter, self, 9, FOCUSED if (self.hasFocus() or self._menu is not None) else NOTE_BORDER)
        painter.setPen(QColor(TEXT))
        painter.drawText(self.rect().adjusted(12, 0, 0, 0), LEFT_MIDDLE, FONT_CHOICES[self.key])
        right, middle = self.width(), self.height() / 2
        painter.setPen(QPen(QColor(INK), 1.5))
        painter.drawPolyline(QPolygonF([QPointF(right - 22, middle - 2), QPointF(right - 17, middle + 3),
                                        QPointF(right - 12, middle - 2)]))


class ValueBox(Control):
    """滑杆右侧的数值。"""

    def __init__(self, parent, text):
        self.text = text
        super().__init__(parent, 9)

    def refont(self):
        super().refont()
        self.resize(self.metrics().horizontalAdvance("100%") + 16, self.metrics().height() + 16)

    def set_text(self, text):
        self.text = text
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        rounded_box(painter, self, 7)
        painter.setPen(QColor(QUIET))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text)


class HotkeyBox(Control):
    """点中后清空并等待组合键；失去焦点时显示已保存的值。"""

    def __init__(self, parent, window, action):
        self._window, self.action = window, action
        self.text = window.app.hotkey_text(action)
        super().__init__(parent, 9)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def refont(self):
        super().refont()
        metrics = self.metrics()
        zero = metrics.horizontalAdvance("0")
        columns = math.ceil(metrics.horizontalAdvance("Ctrl+Alt+Shift+Backspace") / zero) + 2
        # 最小宽度取雅黑下的宽度，各字体下一致。
        self.resize(max(round(self.font().pixelSize() * 14.6), columns * zero + 16), metrics.height() + 16)

    def set_text(self, text):
        self.text = text
        self.update()

    def focusInEvent(self, event):
        self.set_text("")
        self._window.show_feedback("请按组合键，Esc 取消。", self.action)

    def focusOutEvent(self, event):
        self.set_text(self._window.app.hotkey_text(self.action))
        self._window.clear_feedback(self.action)

    def mousePressEvent(self, event):
        pass    # 不传给外层，否则会被当成点了别处而结束录制

    def focusNextPrevChild(self, _next):
        return False    # Tab 也交给按键处理，不切换焦点

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._window.setFocus()
            return
        value = hotkeys.from_event(event)
        if value:
            self._window.apply_hotkey(self.action, value)

    def paintEvent(self, event):
        painter = QPainter(self)
        rounded_box(painter, self, 7, FOCUSED if self.hasFocus() else NOTE_BORDER, shift=0.5)
        painter.setPen(QColor("#475569"))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text)


class _Progress(Control):
    """下载进度：一行文字和下面的细进度条。"""
    fraction, text = 0.0, ""

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor(INK))
        painter.drawText(0, self.metrics().ascent(), self.text)
        painter.setPen(Qt.PenStyle.NoPen)
        for width, color in ((self.width(), "#E9EDF1"), (round(self.width() * self.fraction), "#7D8C9D")):
            if width:
                painter.setBrush(QColor(color))
                radius = min(width, 5) / 2
                painter.drawRoundedRect(QRectF(0, self.height() - 5, width, 5), radius, radius)


class UpdateRow(QWidget):
    """检查更新、下载进度、取消、安装和错误详情。"""

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.state = "idle"         # idle / found（有新版）/ ready（已下载）
        self.busy = self.waiting = self.downloading = self.installing = self.closed = False
        self.cancel = self.release = self.download = self.error = None
        plain = {"points": 9, "pad": (24, 14), "radius": 8, "margin": 1}
        self.button = Button(self, "检查更新", self.act, **plain)
        self.cancel_button = Button(self, "取消", self.cancel_update, **plain)
        self.status = Text(self, "", 9, QUIET, pad=(0, 1))
        self.details = Text(self, "详情", 9, "#475569", pad=(9, 7), clicked=self.show_error)
        self.details.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.details.installEventFilter(self)
        self.link = Text(self, "查看发布页↗", 9, QUIET, clicked=lambda: webbrowser.open(updater.RELEASES_URL))
        self.progress = _Progress(self, 9)
        self.choices = (("点击检查正式版本更新。",) if platform.INSTALLS_UPDATES
                        else ("请到发布页下载新版本。",))
        if app.update_checked:
            self.show_available(app.available_update)

    def eventFilter(self, _widget, event):
        if event.type() == QEvent.Type.KeyPress and event.key() in (
                Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.show_error()
            return True
        return False

    # ---- 布局 ----
    def _fit_text(self, width):
        """依次换用更短的说法，都放不下时截断。"""
        measure = self.status.metrics().horizontalAdvance
        text = next((choice for choice in self.choices if measure(choice) <= width), "")
        if not text and measure("…") <= width:
            text = self.choices[-1]
            while measure(text + "…") > width:
                text = text[:-1]
            text += "…"
        return text

    def arrange(self, width):
        measure = self.status.metrics().horizontalAdvance
        button, cancel, link = self.button, self.cancel_button, self.link
        height, link_width = button.height(), link.width() + 12

        def center(widget, x):
            widget.move(x, (height - widget.height()) // 2)

        self.progress.setVisible(self.downloading)
        button.setVisible(not self.downloading)
        self.status.setVisible(not self.downloading)
        cancel.setVisible(self.busy)
        self.details.setVisible(self.error is not None)
        if self.downloading:
            room = min(max(1, width - link_width - cancel.width() - 24), round(182 * ui_scale()))
            self.progress.resize(room, self.progress.metrics().height() + 7)
            self.progress.text = self._fit_text(room)
            self.progress.update()
            center(self.progress, 0)
            center(cancel, room + 12)
            center(link, width - link.width())
            self.resize(width, height)
            return
        if not platform.INSTALLS_UPDATES:
            button.hide()
            center(link, width - link.width())
            self.status.set_text(self._fit_text(width - link_width))
            center(self.status, 0)
            self.resize(width, height)
            return
        room, x = width - button.width() - 12, button.width() + 12
        button.move(0, 0)
        # 取消、进度和详情来来去去时，发布页链接的位置不变。
        inline = room >= link_width + max(cancel.width() + 12 + measure("50%（5.0 / 10.0 MB）"),
                                          self.details.width() + 6 + measure("下载失败，请重试。"))
        if inline:
            room -= link_width
            center(link, width - link.width())
        else:
            link.move(0, height + 8)
        if self.busy:
            center(cancel, x)
            x += cancel.width() + 12
            room -= cancel.width() + 12
        if self.error is not None:
            room -= self.details.width() + 6
        self.status.set_text(self._fit_text(room))
        center(self.status, x)
        center(self.details, x + self.status.width() + 6)
        self.resize(width, height if inline else height + 8 + link.height())

    def set_status(self, text, *shorter, error=None):
        self.choices, self.error = (text, *shorter), error
        self.arrange(self.width())

    def show_error(self):
        if self.error is not None:
            MessageBox.ask("更新详情", self.error, parent=self.window())

    # ---- 状态 ----
    def show_available(self, release):
        self.release, self.state = release, "found" if release else "idle"
        self.button.set_text("立即更新" if release else "检查更新")
        self.set_status(f"可更新至 v{release.version}" if release else "已是最新版本。")

    def _show_ready(self):
        self.set_status("下载校验完成，可立即安装。", "可立即安装")

    def act(self):
        if self.busy or self.installing:
            return
        if self.state == "ready":
            self._install()
            return
        self.cancel = threading.Event()
        self.busy = True
        self.button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        if self.state == "found":
            self.downloading, self.progress.fraction = True, 0.0
            self.set_status("正在下载更新…")
            threading.Thread(target=self._download, args=(self.release, self.cancel), daemon=True).start()
        else:
            self.waiting = True
            self.set_status("正在检查更新…")
            self.app.check_for_update(manual=True)

    def _install(self):
        if self.error is not None:
            self._show_ready()
        if not getattr(sys, "frozen", False) and MessageBox.ask(
                "安装更新", f"新版 {self.release.version} 已下载并校验完成。\n\n"
                "现在安装吗？将保存并备份便签，退出 z-note 后打开覆盖安装程序，无需卸载。",
                ("确定", "取消"), self.window()) != 0:
            return
        path, checksum = self.download
        self.installing = True
        try:
            self.app.install_update(path, self.release, checksum)
        except Exception as error:
            self.installing = False
            self.set_status("安装启动失败。", "安装失败", error=str(error))

    def _download(self, release, cancel):
        """在后台线程运行，结果交回界面线程。"""
        def post(kind, value):
            self.app.main_thread.emit(lambda: self.receive(cancel, kind, value))

        try:
            value = updater.download_update(release, cancel, lambda done, total: post("progress", (done, total)))
            if cancel.is_set():
                updater.remove_download(value[0])
                raise updater.Cancelled("已取消更新。")
            post("downloaded", value)
        except updater.Cancelled:
            post("cancelled", "已取消更新。")
        except Exception as error:
            post("error", str(error))

    def cancel_update(self):
        self.cancel.set()
        if self.waiting:
            self.receive(self.cancel, "cancelled", "已取消更新。")
            return
        self.cancel_button.setEnabled(False)
        self.set_status("正在取消…")

    def receive_check(self, kind, value):
        """应用层的检查结果；后台检查失败时不打扰。"""
        if self.waiting:
            self.receive(self.cancel, kind, value)
        elif kind == "checked" and not self.busy and self.state != "ready":
            self.show_available(value)

    def receive(self, cancel, kind, value):
        if self.closed or cancel is not self.cancel or cancel.is_set():
            if kind == "downloaded":
                updater.remove_download(value[0])
            if self.closed or cancel is not self.cancel or kind == "progress":
                return
            kind, value = "cancelled", "已取消更新。"
        if kind == "progress":
            done, total = value
            self.progress.fraction = min(1.0, max(0.0, done / total)) if total else 0.0
            percent = f"{self.progress.fraction:.0%}"
            self.set_status(f"{percent}（{done / 1048576:.1f} / {total / 1048576:.1f} MB）", percent)
            return
        checking = self.waiting or self.state == "idle"
        self.busy = self.waiting = self.downloading = False
        self.button.setEnabled(True)
        if kind == "checked":
            self.show_available(value)
        elif kind == "downloaded":
            self.download, self.state = value, "ready"
            self.button.set_text("立即安装")
            self._show_ready()
            self.act()
        else:
            if self.state == "found" and self.release != self.app.available_update:
                self.show_available(self.app.available_update)
            if kind == "error":
                phase = "检查失败" if checking else "下载失败"
                self.set_status(f"{phase}，请重试。", phase, error=value)
            else:
                self.set_status(value)

    def shut(self):
        """窗口关闭：停止下载并清理安装包；安装程序已启动时保留。"""
        if self.closed:
            return
        self.closed = True
        if self.installing:
            return
        if self.cancel is not None:
            self.cancel.set()
        if self.download is not None:
            updater.remove_download(self.download[0])


class _Body(QWidget):
    """设置内容区，画各节之间的分隔线。"""
    rules = ()

    def paintEvent(self, event):
        painter = QPainter(self)
        for y in self.rules:
            painter.fillRect(4, y, self.width() - 8, 1, NOTE_BORDER)


class SettingsWindow(Panel):
    def __init__(self, app):
        super().__init__(app, "设置")
        settings = app.data["settings"]
        self.view = ScrollView(self, _Body)
        body = self.view.content
        self.headings = {name: Text(body, name, 11, STRONG, bold=True)
                         for name in ("常规", "外观", "快捷键", "关于与更新", "数据")}
        self.boot = CheckBox(body, " 开机自启", settings["autostart"], self._toggle_boot)
        self.startup = CheckBox(body, " 启动时显示便签", settings["showOnStartup"], self._toggle_startup)

        self.font_selector = FontSelector(body, settings["fontFamily"], app.set_font_family)
        self.opacity = Slider(body, 50, 100, 10, round(settings["opacity"] * 100), self._opacity_changed)
        self.opacity_value = ValueBox(body, f"{self.opacity.value}%")
        if settings["opacity"] != self.opacity.value / 100:
            app.set_opacity(self.opacity.value)
        self.font_size = Slider(body, 10, 15, 1, settings["fontSize"], self._size_changed)
        self.size_value = ValueBox(body, str(self.font_size.value))
        if settings["fontSize"] != self.font_size.value:
            app.set_font_size(self.font_size.value)
        self._appearance = [(Text(body, "字体"), self.font_selector, None),
                            (Text(body, "不透明度"), self.opacity, self.opacity_value),
                            (Text(body, "字号"), self.font_size, self.size_value)]

        self.reset_button = Button(body, "重置快捷键", self._reset_hotkeys, points=9, pad=(24, 14), radius=8)
        self.hotkeys = {action: HotkeyBox(body, self, action) for action in hotkeys.LABELS}
        self._hotkey_labels = {action: Text(body, label) for action, label in hotkeys.LABELS.items()}
        self.feedback = Text(body, "", 9, QUIET)
        self.feedback.hide()
        self._feedback_action = None

        self.version = Text(body, f"z-note {APP_VERSION}", 9, QUIET)
        self.update_row = UpdateRow(body, app)
        self.path = Text(body, storage.DATA_FILE, 9, QUIET, pad=(0, 1))
        Tooltip(self.path, lambda: storage.DATA_FILE if self.path.text != storage.DATA_FILE else "")

        area, scale = pointer_work_area(), ui_scale()
        margin = max(8, round(16 * scale))
        self.resize(min(round(480 * scale), area.width() - 2 * margin), 1)
        self.relayout()
        self.place(self.width(), self._fitted_height(area, margin), area)
        self.relayout()
        for widget in self.findChildren(QWidget):
            widget.installEventFilter(self)
        self.setFocus()

    # ---- 布局 ----
    def _fitted_height(self, area, margin):
        return min(self.view.y() + self.view.content_height + 10, area.height() - 2 * margin)

    def refont(self):
        """各字体行高不同，窗口高度跟着内容变；上边缘不动，底部放不下时才上移。"""
        super().refont()
        area, margin = self.screen().availableGeometry(), max(8, round(16 * ui_scale()))
        height = self._fitted_height(area, margin)
        self.setFixedSize(self.width(), height)
        self.move(self.x(), min(self.y(), area.bottom() + 1 - margin - height))
        self.relayout()

    @staticmethod
    def _slack(control):
        """控件比界面版雅黑的行高矮多少；补上后换字体时各行位置基本不变。"""
        return max(0, round(control.font().pixelSize() * LINE_HEIGHT) - control.metrics().height())

    def _slot(self, control):
        return control.height() + self._slack(control)

    def relayout(self):
        slack = self._slack(self.close_button)
        top = self.layout_header(RADIUS + 4, self.width() - RADIUS - 16, RADIUS + slack // 2) + slack - slack // 2 + 10
        width = self.width() - 2 * RADIUS - 12      # 始终给滑块留出位置，换行不会来回变化
        self.view.setGeometry(RADIUS, top, width, max(1, self.height() - top - 10))
        self.view.thumb.setGeometry(self.width() - RADIUS - 8, top, 8, self.view.height())
        left, right = 4, width - 4
        y, rules = 2, []

        def section(name, beside=None):
            nonlocal y
            rules.append(y + 14)
            y += 29
            heading = self.headings[name]
            height = max(self._slot(heading), self._slot(beside) if beside else 0)
            heading.move(left, y + (height - heading.height()) // 2)
            if beside:
                beside.move(left + heading.width() + 16, y + (height - beside.height()) // 2)
            y += height + 8

        section("常规")
        for box in (self.boot, self.startup):
            box.move(left, y + 4 + self._slack(box) // 2)
            y += self._slot(box) + 8

        section("外观")
        inset, value_width = Slider.INSET, self.opacity_value.width() + 4
        rail = max(180, self.font_selector.width() + 2 * inset)
        labels = max(label.natural for label, *_ in self._appearance) - 6
        controls = min(right - left, rail + value_width)
        stacked = labels + 16 + rail + value_width > right - left
        height = max(36, self._slot(self.font_selector))
        for label, control, value in self._appearance:
            if stacked:
                label.move(left, y)
                y += label.height() + 4
            else:
                label.move(left, y + (height - label.height()) // 2)
            if value is None:
                control.move(right - controls + inset, y + (height - control.height()) // 2)
            else:
                control.setGeometry(right - controls, y + (height - 36) // 2, controls - value_width, 36)
                value.move(right - value.width(), y + (height - value.height()) // 2)
            y += height + 4

        section("快捷键", self.reset_button)
        if self._feedback_action is None:
            y = self._place_feedback(left, right, y)
        for action, label in self._hotkey_labels.items():
            box, y = self.hotkeys[action], y + 5
            if box.width() + label.natural - 6 + 28 > width:
                label.fit(right - left)
                label.move(left, y)
                y += label.height() + 4
                box.move(right - box.width(), y)
                y += box.height()
            else:
                height = max(self._slot(label), self._slot(box))
                label.move(left, y + (height - label.height()) // 2)
                box.move(right - box.width(), y + (height - box.height()) // 2)
                y += height
            y += 5
            if self._feedback_action == action:
                y = self._place_feedback(max(left, right - box.width()), right, y)

        section("关于与更新")
        heading = self.headings["关于与更新"]
        self.version.move(right - self.version.width(), heading.y() + (heading.height() - self.version.height()) // 2)
        slack = self._slack(self.update_row.button)
        self.update_row.move(left, y + slack // 2)
        self.update_row.arrange(right - left)
        y += self.update_row.height() + slack

        section("数据")
        text = storage.DATA_FILE
        measure = self.path.metrics().horizontalAdvance
        if measure(text) > right - left:
            while text and measure(text + "…") > right - left:
                text = text[:-1]
            text += "…"
        self.path.set_text(text)
        self.path.move(left, y)
        y += self._slot(self.path) + 2 + round(16 * ui_scale())     # 末尾留白
        self.view.content.rules = rules
        self.view.resize_content(y)
        self.view.content.update()

    def _place_feedback(self, left, right, y):
        if self.feedback.isHidden():
            return y
        self.feedback.fit(right - left)
        self.feedback.move(left, y)
        return y + self.feedback.height()

    # ---- 交互 ----
    def eventFilter(self, widget, event):
        # 点到快捷键框以外的地方就结束录制。
        if event.type() == QEvent.Type.MouseButtonPress and not isinstance(widget, HotkeyBox) \
                and widget not in (self.close_button, self.minimize_button):
            self.setFocus()
        return False

    def mousePressEvent(self, event):
        self.setFocus()
        super().mousePressEvent(event)

    def wheelEvent(self, event):
        self.view.wheelEvent(event)

    def present(self):
        super().present()
        # 先盖过其他窗口，再回到普通层级。
        platform.lift(self, topmost=True)
        QTimer.singleShot(300, self, lambda: platform.unpin(self))

    def dismissed(self):
        self.shut()
        self.hide()
        self.deleteLater()

    def shut(self):
        self.update_row.shut()
        if self.app.settings_window is self:
            self.app.settings_window = None

    def _toggle_boot(self, enabled):
        settings = self.app.data["settings"]
        try:
            platform.set_autostart(enabled)
        except OSError as error:
            self.boot.set_checked(settings["autostart"])
            MessageBox.ask("z-note", f"更新开机自启失败。\n{error}", parent=self)
            return
        settings["autostart"] = enabled
        self.app.schedule_save()

    def _toggle_startup(self, enabled):
        self.app.data["settings"]["showOnStartup"] = enabled
        self.app.schedule_save()

    def _opacity_changed(self, value):
        self.opacity_value.set_text(f"{value}%")
        self.app.set_opacity(value)

    def _size_changed(self, value):
        self.size_value.set_text(str(value))
        self.app.set_font_size(value)

    # ---- 快捷键 ----
    @property
    def capturing(self):
        """正在录制的动作。"""
        return next((action for action, box in self.hotkeys.items() if box.hasFocus()), None)

    def show_feedback(self, text, action=None, *, error=False):
        self._feedback_action = action
        self.feedback.set_text(text, "#A44A42" if error else QUIET)
        self.feedback.show()
        self.relayout()

    def clear_feedback(self, action):
        if self._feedback_action == action:
            self.feedback.hide()
            self.relayout()

    def apply_hotkey(self, action, value):
        error = self.app.update_hotkey(action, value)
        if not error:
            self.hotkeys[action].set_text(value)
        self.show_feedback(error or "快捷键已保存并生效。", action, error=bool(error))

    def _reset_hotkeys(self):
        error = self.app.reset_hotkeys()
        for action, box in self.hotkeys.items():
            box.set_text(self.app.hotkey_text(action))
        self.show_feedback(error or "快捷键已恢复默认值。", error=bool(error))
