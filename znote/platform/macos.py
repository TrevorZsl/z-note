"""macOS 专用：圆角和阴影、窗口层级、全局快捷键、登录时启动和系统动画设置。

shortcut: 目前只在构建机上验证过启动和测试，手感与层级要等真机验收。
"""
import ctypes
import os
from pathlib import Path
import plistlib
import sys

import AppKit
import objc
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import QApplication

from .. import hotkeys

INSTALLS_UPDATES = False    # 没有 macOS 安装包，只提供发布页链接
BOTTOM, NORMAL, TOP = -1, AppKit.NSNormalWindowLevel, AppKit.NSFloatingWindowLevel


def _window(widget):
    return objc.objc_object(c_void_p=int(widget.winId())).window()


def animations_enabled():
    return not AppKit.NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceMotion()


def default_dpi():
    return 96   # Qt 在 macOS 上用逻辑坐标，Retina 由系统换算


def screen_top():
    """便签上边缘的最小位置，不压在菜单栏下面。"""
    return QGuiApplication.primaryScreen().availableGeometry().top()


class _QuitFilter(QObject):
    def __init__(self, quit):
        super().__init__(QCoreApplication.instance())
        self._quit = quit

    def eventFilter(self, _target, event):
        if event.type() != QEvent.Type.Quit:
            return False
        self._quit()
        event.accept()
        QCoreApplication.exit(0)
        return True


def claim_instance(_name):
    return True     # 打包后的 .app 由系统保证只开一个


def handle_system_quit(quit):
    """⌘Q、注销和关机先保存再退出；Qt 默认会逐个关闭窗口，被设置窗口拦下后就退不掉。"""
    QCoreApplication.instance().installEventFilter(_QuitFilter(quit))


def track_tray_menu(_menu):
    """macOS 使用系统托盘菜单，开关通知由系统处理。"""


def round_window(widget, small=False):
    window = _window(widget)
    window.setOpaque_(False)
    window.setBackgroundColor_(AppKit.NSColor.clearColor())
    window.setHasShadow_(True)
    view = window.contentView()
    view.setWantsLayer_(True)
    view.layer().setCornerRadius_(4 if small else 8)
    view.layer().setMasksToBounds_(True)


def drag_cursor(shape):
    return QCursor(shape)


# ---- 便签窗口 ----
def prepare_window(widget):
    round_window(widget)


def apply_z(widget):
    """按 note["z"] 和临时前移状态设置层级。"""
    window, z = _window(widget), widget.note["z"]
    bottom = z == "bottom"
    window.setLevel_(TOP if z == "top" else BOTTOM if bottom and not widget.temporarily_raised else NORMAL)
    # “显示桌面”和调度中心不收走置底便签。
    window.setCollectionBehavior_(AppKit.NSWindowCollectionBehaviorStationary if bottom
                                  else AppKit.NSWindowCollectionBehaviorDefault)


def lift(widget, topmost=False):
    window = _window(widget)
    if topmost:
        window.setLevel_(TOP)
    if widget.isVisible():
        window.orderFrontRegardless()


def unpin(widget):
    _window(widget).setLevel_(NORMAL)


def is_topmost(widget):
    return _window(widget).level() >= TOP


def move_windows(batch):
    for widget, rect in batch:
        widget.setGeometry(rect)


def activate(widget):
    AppKit.NSApp.activateIgnoringOtherApps_(True)
    _window(widget).makeKeyWindow()


def window_message(_widget, _message):
    return None


class BottomGuard(QObject):
    """切换应用后恢复便签和收纳栏的层级：Qt 会把窗口改回默认层，临时前移的置底便签也要放回去。"""

    def __init__(self, notes, parent=None):
        super().__init__(parent)
        self._notes = notes
        QGuiApplication.instance().applicationStateChanged.connect(
            lambda _state: QTimer.singleShot(0, self, self.refresh))     # 等 Qt 改完再设置

    def stop(self):
        self._notes = tuple

    def refresh(self):
        active = QGuiApplication.applicationState() == Qt.ApplicationState.ApplicationActive
        for note in list(self._notes()):
            if not note.dock_revealing:
                note.temporarily_raised = note.temporarily_raised and active
                apply_z(note)
        for widget in QApplication.topLevelWidgets():
            if (widget.isVisible() and widget.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
                    and not is_topmost(widget)):
                _window(widget).setLevel_(TOP)


class ResizeFrame:
    """macOS 的尺寸和画面一起提交，直接重绘便签即可。"""

    def __init__(self, widget):
        self.widget = widget

    def show_frame(self, _rect):
        self.widget.repaint()

    def finish(self):
        self.widget.repaint()


# ---- 全局快捷键 ----
class _EventTypeSpec(ctypes.Structure):
    _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]


class _HotKeyID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
_carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
for _name, _result, *_arguments in (
        ("GetApplicationEventTarget", ctypes.c_void_p),
        ("InstallEventHandler", ctypes.c_int32, ctypes.c_void_p, _HANDLER, ctypes.c_ulong,
         ctypes.POINTER(_EventTypeSpec), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)),
        ("RemoveEventHandler", ctypes.c_int32, ctypes.c_void_p),
        ("RegisterEventHotKey", ctypes.c_int32, ctypes.c_uint32, ctypes.c_uint32, _HotKeyID, ctypes.c_void_p,
         ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)),
        ("UnregisterEventHotKey", ctypes.c_int32, ctypes.c_void_p),
        ("GetEventParameter", ctypes.c_int32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
         ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p)):
    _function = getattr(_carbon, _name)
    _function.restype, _function.argtypes = _result, _arguments


def _code(text):
    return int.from_bytes(text.encode(), "big")


class GlobalHotkeys(QObject):
    """用 Carbon 注册系统快捷键，不需要辅助功能权限；triggered(动作) 在按下时调用。"""

    def __init__(self, triggered):
        super().__init__()
        self._triggered = triggered
        self._active = {}   # 动作 → (编号, 组合键, 引用)
        self._serial = 0
        self._handler = ctypes.c_void_p()
        self._callback = _HANDLER(self._pressed)    # 必须保留引用，否则回调会被回收
        _carbon.InstallEventHandler(_carbon.GetApplicationEventTarget(), self._callback, 1,
                                    ctypes.byref(_EventTypeSpec(_code("keyb"), 5)), None,
                                    ctypes.byref(self._handler))

    def _pressed(self, _next, event, _data):
        pressed = _HotKeyID()
        _carbon.GetEventParameter(event, _code("----"), _code("hkid"), None, ctypes.sizeof(pressed), None,
                                  ctypes.byref(pressed))
        for action, (identity, *_) in self._active.items():
            if identity == pressed.id:
                QTimer.singleShot(0, self, lambda: self._triggered(action))
                break
        return 0

    def register(self, action, value):
        """新组合注册成功后才释放旧组合；失败时返回 False，原绑定继续有效。"""
        modifiers, key = hotkeys.parse(value)
        carbon = sum(code for bit, code in ((1, 0x0800), (2, 0x1000), (4, 0x0200), (8, 0x0100)) if modifiers & bit)
        self._serial += 1
        reference = ctypes.c_void_p()
        if _carbon.RegisterEventHotKey(key, carbon, _HotKeyID(_code("zNot"), self._serial),
                                       _carbon.GetApplicationEventTarget(), 0, ctypes.byref(reference)):
            return False
        self.release(action)
        self._active[action] = self._serial, value, reference
        return True

    def release(self, action):
        if action in self._active:
            _carbon.UnregisterEventHotKey(self._active.pop(action)[2])

    def active(self):
        return {action: value for action, (_, value, _) in self._active.items()}

    def stop(self):
        for action in self.active():
            self.release(action)
        if self._handler:
            _carbon.RemoveEventHandler(self._handler)
            self._handler = ctypes.c_void_p()


# ---- 登录时启动 ----
_AGENT = Path.home() / "Library" / "LaunchAgents" / "com.znote.app.plist"


def autostart_registered():
    if not getattr(sys, "frozen", False):
        return True
    try:
        return plistlib.loads(_AGENT.read_bytes()).get("ProgramArguments") == [sys.executable]
    except (FileNotFoundError, plistlib.InvalidFileException):
        return False


def set_autostart(on):
    if not getattr(sys, "frozen", False):
        return
    if on:
        os.makedirs(_AGENT.parent, exist_ok=True)
        _AGENT.write_bytes(plistlib.dumps({"Label": "com.znote.app", "ProgramArguments": [sys.executable],
                                           "RunAtLoad": True}))
    else:
        _AGENT.unlink(missing_ok=True)
