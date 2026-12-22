"""应用层：便签的新建、显隐、归档和删除，托盘、全局快捷键与保存。"""
from copy import deepcopy
from datetime import datetime
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import uuid

from PySide6.QtCore import QObject, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

import storage
import updater
from version import APP_VERSION

from . import hotkeys, motion, platform
from . import lines as ops
from .dock import SideDock
from .editor import EditorStyle
from .fonts import FONT_CHOICES, families, load_fonts
from .history import HistoryWindow
from .note_window import NoteWindow
from .panel import pointer_work_area
from .popups import MessageBox, set_ui_font, ui_font
from .settings import SettingsWindow
from .visibility import NoteMotion
from .widgets import load_icon


def _now(timespec="microseconds"):
    return datetime.now().isoformat(timespec=timespec)


def _line(kind, text=""):
    return {"type": kind, "text": text, "checked": False}


class TrayMenu(QMenu):
    """与便签右键菜单同色，间距随系统缩放；macOS 的托盘菜单由系统绘制，不受影响。

    文字统一靠左；右侧放快捷键（action.data()，小一号灰色）或勾选图标，全部自己画。
    """

    def refit(self):
        """换字体或快捷键后重新计算行高和宽度。"""
        scale = platform.default_dpi() / 96

        def px(value):
            return f"{round(value * scale)}px"
        self.setFont(ui_font(10))
        metrics, small = QFontMetrics(self.font()), QFontMetrics(ui_font(9))
        pad = max(0, round(28 * scale) - metrics.height()) // 2     # 行高与设置窗口一致
        side, gap, check = round(15 * scale), round(32 * scale), round(16 * scale)
        self._right, self._check = side, load_icon("check", size=check, state="active")
        self._shortcut_width = max((small.horizontalAdvance(action.data())
                                    for action in self.actions() if action.data()), default=0)
        self.setStyleSheet(f"""
            QMenu {{ background: #FFFFFF; color: #2B2F36; padding: {px(6)} {px(5)}; }}
            QMenu::item {{ padding: {pad}px {side}px {pad}px {side}px; border-radius: {px(7)}; }}
            QMenu::item:selected {{ background: #F2F3F5; }}
            QMenu::separator {{ height: 1px; margin: {px(5)} {px(9)}; background: #E2E4E8; }}
            QMenu::indicator {{ width: 0px; height: 0px; }}
        """)
        # 左右留白加名称与右侧内容（快捷键列或勾选图标）的间隔。不能用 sizeHint 推算：它会缓存旧的列宽。
        self.setMinimumWidth(round(10 * scale) + 2 * side + max(
            metrics.horizontalAdvance(action.text()) + (
                gap + self._shortcut_width if action.data()
                else gap + check if action.isCheckable() else 0)
            for action in self.actions() if not action.isSeparator()))

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setFont(ui_font(9))
        painter.setPen(QColor("#6B7280"))
        check_size = round(self._check.deviceIndependentSize().width())
        for action in self.actions():
            rect = self.actionGeometry(action)
            if action.data():
                # 快捷键按最宽项统一左起点，避免末位字母宽窄不一导致前缀参差。
                left = rect.right() + 1 - self._right - self._shortcut_width
                painter.drawText(QRect(left, rect.top(), rect.right() + 1 - left, rect.height()),
                                 Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, action.data())
            elif action.isChecked():
                x = rect.right() + 1 - self._right - check_size + check_size // 8   # 抵消图标内置留白，与快捷键右缘对齐
                y = rect.top() + (rect.height() - check_size) // 2
                painter.drawPixmap(x, y, self._check)


def app_icon():
    ratio = QGuiApplication.instance().devicePixelRatio()
    pixmap = QPixmap(round(32 * ratio), round(32 * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(255, 213, 79))
    painter.drawRoundedRect(QRectF(1, 1, 30, 30), 7, 7)
    font = QFont(families("classic"))
    font.setPixelSize(20)
    painter.setFont(font)
    painter.setPen(QColor(70, 58, 20))
    painter.drawText(QRect(0, 0, 32, 31), Qt.AlignmentFlag.AlignCenter, "Z")
    painter.end()
    return QIcon(pixmap)


def migrate(data):
    """把旧数据补齐到当前结构，返回是否需要立即保存。"""
    settings = data["settings"]
    settings.setdefault("sideDock", True)
    settings.setdefault("sideDockY", 0.5)
    settings.setdefault("sideDockHoverExpand", False)
    if settings.get("fontFamily") not in FONT_CHOICES:
        settings["fontFamily"] = "classic"
    if "toggleHotkey" in settings:
        settings.setdefault("hideHotkey", settings.pop("toggleHotkey"))
    data.setdefault("archives", [])
    data.setdefault("deletedNotes", [])
    for note in data["notes"]:
        note.setdefault("editedAt", _now())
    version = data.get("schemaVersion", 1)
    if version < 2:
        settings["opacity"] = 1.0
        for note in data["notes"]:
            note["opacity"] = 1.0
    if version < 3:
        # 旧版 bottom 只是未置顶，升级后保持原来的普通层级。
        for note in data["notes"] + data["deletedNotes"]:
            if note.get("z") == "bottom":
                note["z"] = "normal"
        data["schemaVersion"] = 3
    return version < 3


class App(QObject):
    main_thread = Signal(object)    # 后台线程把回调交给界面线程执行

    def __init__(self):
        super().__init__()
        first_launch = not os.path.exists(storage.DATA_FILE)
        self.data = storage.load_data()
        settings = self.data["settings"]
        changed = migrate(self.data)
        if not settings.get("uiDpi"):
            # 首次运行记录系统 DPI，此后不再跟随系统缩放变化，画面始终一致。
            settings["uiDpi"] = platform.default_dpi()
            changed = True
        if settings["autostart"]:
            try:
                if not platform.autostart_registered():
                    platform.set_autostart(True)
            except OSError:
                pass    # 注册表暂时不可写时保留用户选择，下次启动再试
        load_fonts()
        QApplication.setWindowIcon(app_icon())
        self._apply_font()
        self.main_thread.connect(self._run, Qt.ConnectionType.QueuedConnection)
        self.settings_window = self.history_window = None
        self.available_update, self.update_checked = None, False
        self._update_cancel = self._last_update_check = None
        self._quitting = False

        self.notes = {}
        self._cascade = 0
        self.motion = NoteMotion(self)
        self.dock = None
        self._dock_refresh = QTimer(self, singleShot=True, interval=0, timeout=self._refresh_dock)
        self._save = QTimer(self, singleShot=True, interval=700, timeout=self.save_now)
        self._restore_notes(show_welcome=first_launch)
        self.dock = SideDock(self)
        self.request_dock_refresh()
        self._guard = platform.BottomGuard(self.notes.values, self)
        if changed:
            self.save_now()
        self._hotkeys = platform.GlobalHotkeys(self._hotkey_pressed)
        for action in hotkeys.GLOBAL:
            self._hotkeys.register(action, self.hotkey_text(action))
        self._start_tray()
        self._first_check = QTimer(self, singleShot=True, interval=10_000, timeout=self._check_at_startup)
        self._first_check.start()
        platform.handle_system_quit(lambda: self._quitting or self.quit())

    def _run(self, callback):
        callback()

    # ---- 便签管理 ----
    def _restore_notes(self, *, show_welcome):
        screen = QGuiApplication.primaryScreen().geometry()
        settings, top = self.data["settings"], platform.screen_top()
        if show_welcome:
            self.data["notes"].append({
                "id": str(uuid.uuid4()), "x": screen.width() - 480, "y": 90, "w": 440, "h": 580,
                "title": "使用指南", "z": "top", "opacity": settings["opacity"], "color": settings["color"],
                "visible": True, "editedAt": _now(),
                "lines": [_line("text", "快速上手"), _line("todo", "勾选这条待办"),
                          _line("text", "底部加号：添加待办"), _line("text", "顶部减号：隐藏便签"),
                          _line("text", "右侧书签：找回便签"), _line("text"), _line("text", "其他操作"),
                          _line("text", f"{self.hotkey_text('convert')} 切换待办"),
                          _line("text", "右键编辑 · 拖动排序"), _line("text", "点标题改名"),
                          _line("text", "托盘可显示全部便签")]})
            self.data["welcomeVersion"] = APP_VERSION
            self.save_now()
        for note in self.data["notes"]:
            note["x"] = min(max(0, note["x"]), max(0, screen.width() - 120))
            note["y"] = min(max(top, note["y"]), max(0, screen.height() - 60))
            # 旧数据太窄会挤掉工具栏。
            note["w"] = max(note.get("w", 320), 520 if note.get("twoColumn") else 300)
            note["h"] = max(note.get("h", 300), 240)
            if note.get("z") not in ("normal", "bottom", "top"):
                note["z"] = "normal"
            # 保持透明直到全部就绪，再一起淡入。
            self._open(note, transparent=True)
        windows = list(self.notes.values())
        if settings["showOnStartup"]:
            self.show_all()
        else:
            for window in windows:
                if window.note.get("visible", True):
                    window.show()
                    platform.apply_z(window)
        shown = [window for window in windows if window.note.get("visible", True)]
        self.motion.change_all(shown, True, first_show=True, show_window=False)
        for window in windows:
            if window not in shown:
                window.setWindowOpacity(window.note["opacity"])
                window.warm_layout()
        if not windows:
            # 没有任何便签时也提前触发一次粗体字体解析，避免首次新建便签卡顿。
            QFontMetrics(ui_font(10, True)).height()

    def _open(self, note, *, transparent=False):
        window = self.notes[note["id"]] = NoteWindow(self, note, self.style, transparent=transparent)
        return window

    def _free_center(self, width, height):
        """鼠标所在屏幕的正中；已有便签正好在那里时依次错开。"""
        area = pointer_work_area()
        x, y = area.center().x() - width // 2, area.center().y() - height // 2
        taken = {(note["x"], note["y"]) for note in self.data["notes"] if note.get("visible", True)}
        offset = next((step for step in range(0, 144, 24) if (x + step, y + step) not in taken), 0)
        return x + offset, y + offset

    def new_note(self, *, animate=False, cascade=True, centered=False):
        """cascade：连续新建时依次错开；全局快捷键新建则正好落在光标处；centered：放在屏幕中间。"""
        width, height = 440, 477
        if centered:
            x, y = self._free_center(width, height)
        else:
            offset = 24 * (self._cascade % 6) if cascade else 0
            self._cascade += cascade
            cursor, screen = QCursor.pos(), QGuiApplication.primaryScreen().geometry()
            x = min(cursor.x() + offset, screen.width() - 240)
            y = min(cursor.y() + offset, screen.height() - 200)
        settings = self.data["settings"]
        note = {"id": str(uuid.uuid4()), "x": x, "y": y, "w": width, "h": height,
                "z": "normal", "opacity": settings["opacity"], "color": settings["color"],
                "visible": True, "editedAt": _now(), "lines": [ops.blank("todo")]}
        self.data["notes"].append(note)
        window = self._open(note, transparent=animate)
        if animate:
            self.motion.change(window, True, duration=motion.NOTE_LOCAL, first_show=True, activate=True)
        else:
            window.reveal()
        window.editors[0].setFocus()
        self.schedule_save()
        return window

    def animate_note(self, window, visible):
        self.motion.change(window, visible, duration=motion.NOTE_SINGLE, temporary_raise=visible,
                           offset=self.dock.motion_offset(window.note["id"], self.motion.rect(window)),
                           activate=visible)
        self.schedule_save()
        self.request_dock_refresh()

    def show_all(self, *, animate=False):
        if animate:
            self.motion.change_all(self.notes.values(), True, temporary_raise=True)
        else:
            for window in self.notes.values():
                window.reveal(temporary_raise=True)
        if self.notes:
            platform.activate(next(reversed(self.notes.values())))
        self.schedule_save()

    def hide_all(self):
        self.motion.change_all(
            self.notes.values(), False,
            offset_for=lambda window: self.dock.hide_all_offset(self.motion.rect(window)),
        )
        self.schedule_save()
        self.request_dock_refresh()

    # ---- 收纳 ----
    def request_dock_refresh(self):
        self._dock_refresh.start()

    def _refresh_dock(self):
        self.dock.refresh()

    def toggle_docked_note(self, note_id):
        window = self.notes.get(note_id)
        if window is not None:
            self.animate_note(window, not window.note.get("visible", True))

    def toggle_side_dock(self):
        self.motion.finish_all()
        enabled = not self.data["settings"].get("sideDock", True)
        self.data["settings"]["sideDock"] = enabled
        for window in self.notes.values():
            window.cancel_dock_reveal()
            if not enabled:
                window.reveal_from_dock_mode()
        self._dock_action.setChecked(enabled)
        self.schedule_save()
        self.request_dock_refresh()

    def toggle_side_dock_hover(self):
        enabled = not self.data["settings"].get("sideDockHoverExpand", False)
        self.data["settings"]["sideDockHoverExpand"] = enabled
        self._dock_hover_action.setChecked(enabled)
        self.dock.sync_hover_mode()
        self.schedule_save()

    def set_opacity(self, percent):
        self.motion.finish_all()
        value = min(100, max(50, 10 * round(percent / 10))) / 100
        self.data["settings"]["opacity"] = value
        for window in self.notes.values():
            window.note["opacity"] = value
            if not window.resizing:
                window.setWindowOpacity(value)
        if self.settings_window is not None:
            self.settings_window.opacity.set_value(round(value * 100))
        self.schedule_save()

    # ---- 字体 ----
    def _apply_font(self):
        settings = self.data["settings"]
        names = families(settings["fontFamily"])
        self.style = EditorStyle(names, settings["fontSize"], settings["uiDpi"])
        set_ui_font(names, settings["uiDpi"])

    def _update_notes_font(self):
        self._apply_font()
        for window in self.notes.values():
            window.set_style(self.style)
        self._sync_tray()
        self.schedule_save()

    def set_font_size(self, points):
        self.data["settings"]["fontSize"] = points
        self._update_notes_font()

    def set_font_family(self, key):
        self.data["settings"]["fontFamily"] = key
        self._update_notes_font()
        self.dock.refont()
        self.request_dock_refresh()
        for window in (self.settings_window, self.history_window):
            if window is not None:
                window.refont()

    # ---- 归档与删除 ----
    def _store_history(self, change):
        """先把改动写盘，成功后才更新内存；失败时内容原样保留。"""
        candidate = deepcopy(self.data)
        change(candidate)
        try:
            storage.save_data(candidate)
        except Exception as error:
            MessageBox.ask("保存失败", f"内容尚未移动，请重试。\n{error}")
            return False
        for key in ("archives", "deletedNotes"):
            self.data[key] = candidate[key]
        # 保留打开窗口引用的便签对象。
        current = {note["id"]: note for note in self.data["notes"]}
        for note in candidate["notes"]:
            current.setdefault(note["id"], note).update(note)
        self.data["notes"][:] = [current[note["id"]] for note in candidate["notes"]]
        if self.history_window is not None:
            self.history_window.refresh()
        return True

    def archive_done(self, window):
        keys = ("lines", "lines2") if window.note.get("twoColumn") else ("lines",)
        done = [{"col": column, "index": i, "line": deepcopy(line)} for column, key in enumerate(keys)
                for i, line in enumerate(window.note[key]) if line["type"] == "todo" and line["checked"]]
        if not done or window.composing:
            return
        window.chip.commit()    # 点按钮不会让标题失去焦点，先记下正在输入的标题

        def change(data):
            note = next(n for n in data["notes"] if n["id"] == window.note["id"])
            data["archives"].append({
                "id": str(uuid.uuid4()), "noteId": note["id"], "title": note.get("title", ""),
                "editedAt": note.get("editedAt", ""), "clearedAt": _now("seconds"),
                "emptied": len(done) == sum(len(note[key]) for key in keys), "items": done})
            for key in keys:
                note[key] = [line for line in note[key]
                             if not (line["type"] == "todo" and line["checked"])] or [ops.blank()]
        if self._store_history(change):
            window.reload()

    def remove_note(self, window):
        self.motion.finish(window)
        window.chip.commit()
        identity, settings = window.note["id"], self.data["settings"]
        order = settings.get("sideDockOrder", [])
        remaining = [key for key in order if key != identity] if isinstance(order, list) else order

        def change(data):
            note = next(n for n in data["notes"] if n["id"] == identity)
            note["deletedAt"] = _now("seconds")
            data["deletedNotes"].append(note)
            data["notes"].remove(note)
            if remaining != order:
                data["settings"]["sideDockOrder"] = remaining
        if self._store_history(change):
            if remaining != order:
                settings["sideDockOrder"] = remaining
            del self.notes[identity]
            window.hide()
            window.deleteLater()
            self.request_dock_refresh()

    def recover_note(self, note_id):
        def change(data):
            note = next(n for n in data["deletedNotes"] if n["id"] == note_id)
            data["deletedNotes"].remove(note)
            note.pop("deletedAt", None)
            note["visible"] = True
            data["notes"].append(note)
        if self._store_history(change):
            self._open(next(n for n in self.data["notes"] if n["id"] == note_id)).reveal()

    def delete_records(self, mode, field, keys):
        """永久删除清除记录（archives）或回收站便签（deletedNotes）。"""
        def change(data):
            data[mode] = [record for record in data[mode] if record[field] not in keys]
        if self._store_history(change) and mode == "deletedNotes":
            self.request_dock_refresh()

    # ---- 窗口 ----
    def open_settings(self):
        if self.settings_window is None:
            self.settings_window = SettingsWindow(self)
        self.check_for_update()
        self.settings_window.present()

    def open_history(self):
        if self.history_window is None:
            self.history_window = HistoryWindow(self)
        self.history_window.present()

    # ---- 更新 ----
    def _check_at_startup(self):
        if self._last_update_check is None:     # 打开设置时可能已经检查过
            self.check_for_update()

    def check_for_update(self, *, manual=False):
        """后台检查；自动检查每天最多一次。"""
        if not platform.INSTALLS_UPDATES or self._quitting or self._update_cancel is not None:
            return
        now = time.monotonic()
        if not manual and self._last_update_check is not None and now - self._last_update_check < 86_400:
            return
        self._last_update_check = now
        cancel = self._update_cancel = threading.Event()
        known = self.available_update is not None

        def work():
            try:
                result = "checked", updater.check_update(cancel, require_confirmed_no_update=known)
            except updater.Cancelled:
                result = "cancelled", "已取消更新。"
            except Exception as error:
                result = "error", str(error)
            self.main_thread.emit(lambda: self._receive_update_check(cancel, *result))

        threading.Thread(target=work, daemon=True).start()

    def _receive_update_check(self, cancel, kind, value):
        if cancel is not self._update_cancel:
            return
        self._update_cancel = None
        if self._quitting or cancel.is_set():
            return
        if kind == "checked":
            self.available_update, self.update_checked = value, True
            self._sync_tray()
        if self.settings_window is not None:
            self.settings_window.update_row.receive_check(kind, value)

    def install_update(self, path, release, checksum):
        updater.verify_installer(path, release, checksum)
        if any(window.composing for window in self.notes.values()):
            raise updater.UpdateError("请先完成便签中的输入法组词，再安装更新。")
        self._settle()
        storage.save_data(self.data)
        storage.backup_before_update()
        command = [str(path)]
        if getattr(sys, "frozen", False):
            command += ["/SP-", "/SILENT", "/NORESTART", "/ZNOTEUPDATE=1", f"/DIR={Path(sys.executable).parent}"]
        # 安装后启动的新版不能沿用当前进程的临时解压目录。
        subprocess.Popen(command, cwd=str(path.parent), env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"))
        self.quit(saved=True)

    # ---- 托盘与快捷键 ----
    def hotkey_text(self, action):
        return hotkeys.text(self.data["settings"], action)

    def update_hotkey(self, action, value):
        """改用新的组合键；不能用时返回原因，原绑定继续有效。"""
        settings = self.data["settings"]
        error = hotkeys.conflict(settings, action, value)
        if error:
            return error
        if action in hotkeys.GLOBAL and self._hotkeys.active().get(action) != value \
                and not self._hotkeys.register(action, value):
            return "此快捷键已被系统或其他应用占用，请换一个组合键。"
        if self.hotkey_text(action) != value:
            settings[{**hotkeys.GLOBAL, **hotkeys.LOCAL}[action][0]] = value
            self.save_now()
            self._sync_tray()
        return None

    def reset_hotkeys(self):
        previous = self._hotkeys.active()
        defaults = {action: default for action, (_, default) in hotkeys.GLOBAL.items()}
        if previous != defaults:
            for action in previous:
                self._hotkeys.release(action)
            if not all(self._hotkeys.register(action, value) for action, value in defaults.items()):
                for action in defaults:
                    self._hotkeys.release(action)
                restored = [self._hotkeys.register(action, value) for action, value in previous.items()]
                return ("默认快捷键被系统或其他应用占用，原快捷键已保留。" if all(restored)
                        else "默认快捷键被占用，且部分原快捷键未能恢复，请重新设置。")
        for setting, default in (*hotkeys.GLOBAL.values(), *hotkeys.LOCAL.values()):
            self.data["settings"][setting] = default
        self.save_now()
        self._sync_tray()
        return None

    def _hotkey_pressed(self, action):
        window = self.settings_window
        if window is not None and window.capturing:
            # 系统截走了已注册的组合键，录制时把它当作按键输入。
            window.apply_hotkey(window.capturing, self.hotkey_text(action))
            return
        {"new": lambda: self.new_note(animate=True, cascade=False), "hide": self.hide_all,
         "show": lambda: self.show_all(animate=True)}[action]()

    def _start_tray(self):
        self._menu = TrayMenu()
        platform.track_tray_menu(self._menu)
        self._hotkey_actions = {}
        for action, run in (("new", lambda: self.new_note(animate=True, centered=True)),
                            ("show", lambda: self.show_all(animate=True)), ("hide", self.hide_all)):
            item = self._hotkey_actions[action] = self._menu.addAction("")
            item.triggered.connect(lambda _checked=False, run=run: run())
        self._menu.addSeparator()
        self._dock_action = self._menu.addAction("收纳模式")
        self._dock_action.setCheckable(True)
        self._dock_action.setChecked(self.data["settings"]["sideDock"])
        self._dock_action.triggered.connect(lambda _checked: self.toggle_side_dock())
        self._dock_hover_action = self._menu.addAction("悬停展开收纳")
        self._dock_hover_action.setCheckable(True)
        self._dock_hover_action.setChecked(self.data["settings"]["sideDockHoverExpand"])
        self._dock_hover_action.triggered.connect(lambda _checked: self.toggle_side_dock_hover())
        self._menu.addAction("清除记录与回收站…", self.open_history)
        self._settings_action = self._menu.addAction("", self.open_settings)
        self._menu.addSeparator()
        self._menu.addAction("退出", lambda: self.quit())
        self._sync_tray()
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip("z-note 便签")
        self.tray.setContextMenu(self._menu)
        self.tray.show()

    def _sync_tray(self):
        for action, item in self._hotkey_actions.items():
            if hotkeys.MAC:
                item.setText(f"{hotkeys.LABELS[action]}  {self.hotkey_text(action)}")
            else:
                item.setText(hotkeys.LABELS[action])
                item.setData(self.hotkey_text(action))
        self._settings_action.setText("设置（有更新）…" if self.available_update else "设置…")
        if not hotkeys.MAC:
            self._menu.refit()

    # ---- 保存与退出 ----
    def schedule_save(self):
        self._save.start()

    def save_now(self):
        self._save.stop()
        try:
            storage.save_data(self.data)
        except Exception:
            pass    # 磁盘暂时不可写时保留内存内容，下次改动再存

    def _settle(self):
        self.motion.finish_all()
        for window in self.notes.values():
            window.settle()

    def quit(self, saved=False):
        """saved：更新安装前已经保存并备份过，不再重写。"""
        self._quitting = True
        self._first_check.stop()
        if self._update_cancel is not None:
            self._update_cancel.set()
        for window in (self.settings_window, self.history_window):
            if window is not None:
                window.hide()
        if self.settings_window is not None:
            self.settings_window.shut()
        self._dock_refresh.stop()
        self.dock.stop()
        if not saved:
            self._settle()
            self.save_now()
        self._save.stop()
        self._guard.stop()
        self._hotkeys.stop()
        self.tray.hide()
        QApplication.quit()
