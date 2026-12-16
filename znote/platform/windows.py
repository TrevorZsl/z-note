"""Windows 专用：无边框窗口、DWM 圆角、置顶置底、全局快捷键和系统动画设置。"""
import ctypes
from ctypes import wintypes
import os
import sys
from types import SimpleNamespace
import winreg

from PySide6.QtCore import QObject, QPoint, Qt, QTimer
from PySide6.QtGui import QCursor, QGuiApplication, QImage, QPixmap
from PySide6.QtWidgets import QWidget

from resize_surface import ResizeSurface

from .. import hotkeys

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_gdi32 = ctypes.WinDLL("gdi32")
_dwmapi = ctypes.WinDLL("dwmapi")
_LONG_PTR = ctypes.c_ssize_t
_WINEVENTPROC = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG,
                                   wintypes.LONG, wintypes.DWORD, wintypes.DWORD)


class _WINDOWPOS(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("hwndInsertAfter", wintypes.HWND),
                ("x", ctypes.c_int), ("y", ctypes.c_int), ("cx", ctypes.c_int), ("cy", ctypes.c_int),
                ("flags", wintypes.UINT)]


class _ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD), ("yHotspot", wintypes.DWORD),
                ("hbmMask", wintypes.HBITMAP), ("hbmColor", wintypes.HBITMAP)]


for _name, _result, *_arguments in (
        ("GetWindowLongPtrW", _LONG_PTR, wintypes.HWND, ctypes.c_int),
        ("SetWindowLongPtrW", _LONG_PTR, wintypes.HWND, ctypes.c_int, _LONG_PTR),
        ("SetWindowPos", wintypes.BOOL, wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
         ctypes.c_int, ctypes.c_int, wintypes.UINT),
        ("BeginDeferWindowPos", wintypes.HANDLE, ctypes.c_int),
        ("DeferWindowPos", wintypes.HANDLE, wintypes.HANDLE, wintypes.HWND, wintypes.HWND, ctypes.c_int,
         ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT),
        ("EndDeferWindowPos", wintypes.BOOL, wintypes.HANDLE),
        ("SystemParametersInfoW", wintypes.BOOL, wintypes.UINT, wintypes.UINT, wintypes.LPVOID, wintypes.UINT),
        ("DefWindowProcW", _LONG_PTR, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM),
        ("CreateWindowExW", wintypes.HWND, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
         ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
         wintypes.HINSTANCE, wintypes.LPVOID),
        ("DestroyWindow", wintypes.BOOL, wintypes.HWND),
        ("GetTopWindow", wintypes.HWND, wintypes.HWND),
        ("GetWindow", wintypes.HWND, wintypes.HWND, wintypes.UINT),
        ("IsWindowVisible", wintypes.BOOL, wintypes.HWND),
        ("IsIconic", wintypes.BOOL, wintypes.HWND),
        ("ShowWindow", wintypes.BOOL, wintypes.HWND, ctypes.c_int),
        ("GetClassNameW", ctypes.c_int, wintypes.HWND, wintypes.LPWSTR, ctypes.c_int),
        ("SetForegroundWindow", wintypes.BOOL, wintypes.HWND),
        ("GetForegroundWindow", wintypes.HWND),
        ("NotifyWinEvent", None, wintypes.DWORD, wintypes.HWND, wintypes.LONG, wintypes.LONG),
        ("GetWindowThreadProcessId", wintypes.DWORD, wintypes.HWND, ctypes.POINTER(wintypes.DWORD)),
        ("SetWinEventHook", wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, _WINEVENTPROC,
         wintypes.DWORD, wintypes.DWORD, wintypes.DWORD),
        ("UnhookWinEvent", wintypes.BOOL, wintypes.HANDLE),
        ("RegisterHotKey", wintypes.BOOL, wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT),
        ("UnregisterHotKey", wintypes.BOOL, wintypes.HWND, ctypes.c_int),
        ("LoadCursorW", wintypes.HANDLE, wintypes.HANDLE, wintypes.HANDLE),
        ("CopyImage", wintypes.HANDLE, wintypes.HANDLE, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT),
        ("GetIconInfo", wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(_ICONINFO)),
        ("DestroyCursor", wintypes.BOOL, wintypes.HANDLE)):
    _function = getattr(_user32, _name)
    _function.restype, _function.argtypes = _result, _arguments
_gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
_dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
_dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]

NOSIZE, NOMOVE, NOZORDER, NOACTIVATE = 0x0001, 0x0002, 0x0004, 0x0010
STAY = NOSIZE | NOMOVE | NOACTIVATE
HWND_TOP, HWND_BOTTOM, HWND_TOPMOST, HWND_NOTOPMOST = 0, 1, -1, -2

INSTALLS_UPDATES = True
_guard = None   # 正在运行的 BottomGuard


def animations_enabled():
    allowed = wintypes.BOOL()
    return bool(_user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(allowed), 0) and allowed.value)


def default_dpi():
    return round(QGuiApplication.primaryScreen().logicalDotsPerInch())


def screen_top():
    return 0


def claim_instance(name):
    """占用单实例互斥量；已有实例时返回 False。安装程序靠同名互斥量判断旧版是否已退出。"""
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateMutexW.restype = wintypes.HANDLE
    _kernel32.CreateMutexW(None, False, name)    # 句柄不关闭，进程退出时由系统释放
    return ctypes.get_last_error() != 183   # ERROR_ALREADY_EXISTS


def handle_system_quit(_quit):
    """Windows 没有统一的退出命令，只能从托盘退出。"""


def track_tray_menu(menu):
    """通知 Windows 自绘菜单的开关，让鼠标移出图标时托盘面板保持展开。"""
    # EVENT_SYSTEM_MENUPOPUPSTART / EVENT_SYSTEM_MENUPOPUPEND，目标是菜单窗口本身。
    menu.aboutToShow.connect(lambda: _user32.NotifyWinEvent(0x0006, int(menu.winId()), 0, 0))
    menu.aboutToHide.connect(lambda: _user32.NotifyWinEvent(0x0007, int(menu.winId()), 0, 0))


def round_window(widget, small=False):
    """圆角、细边框和阴影交给 DWM；small 用于密集的书签，缩小叠加的阴影。"""
    corner = ctypes.c_int(3 if small else 2)  # DWMWCP_ROUNDSMALL / DWMWCP_ROUND
    _dwmapi.DwmSetWindowAttribute(int(widget.winId()), 33, ctypes.byref(corner), ctypes.sizeof(corner))


_cursors = {}


def drag_cursor(shape):
    """拖动和拉伸用的光标，取系统光标的 75%。"""
    if shape not in _cursors:
        Shape = Qt.CursorShape
        identity = {Shape.SizeAllCursor: 32646, Shape.SizeHorCursor: 32644, Shape.SizeVerCursor: 32645,
                    Shape.SizeFDiagCursor: 32642, Shape.SizeBDiagCursor: 32643}[shape]
        size = max(12, _user32.GetSystemMetrics(13) * 3 // 4)
        handle = _user32.CopyImage(_user32.LoadCursorW(None, identity), 2, size, size, 0)
        info, image = _ICONINFO(), QImage()
        if handle and _user32.GetIconInfo(handle, ctypes.byref(info)):
            image = QImage.fromHICON(handle)
            _gdi32.DeleteObject(info.hbmMask)
            _gdi32.DeleteObject(info.hbmColor)
        if handle:
            _user32.DestroyCursor(handle)
        _cursors[shape] = QCursor(shape) if image.isNull() else QCursor(
            QPixmap.fromImage(image), info.xHotspot, info.yHotspot)
    return _cursors[shape]


# ---- 便签窗口 ----
def prepare_window(widget):
    """可拉伸样式只用来取得阴影，非客户区由 window_message 去掉；隐藏的所有者让便签不进任务栏。"""
    hwnd = int(widget.winId())
    round_window(widget)
    # 每张便签独立成组，激活一张时不能连带前移其他便签。
    owner = _user32.CreateWindowExW(0, "STATIC", None, 0x80000000, 0, 0, 0, 0, None, None, None, None)
    if not owner:
        raise ctypes.WinError(ctypes.get_last_error())
    widget._owner_hwnd = owner
    widget.destroyed.connect(lambda: _user32.DestroyWindow(owner))
    _user32.SetWindowLongPtrW(hwnd, -16, _user32.GetWindowLongPtrW(hwnd, -16) | 0x00040000)
    _user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, STAY | NOZORDER | 0x0020)


def apply_z(widget):
    """按 note["z"] 和临时前移状态设置原生层级。"""
    hwnd, z = int(widget.winId()), widget.note["z"]
    _user32.SetWindowPos(hwnd, HWND_TOPMOST if z == "top" else HWND_NOTOPMOST, 0, 0, 0, 0, STAY)
    # “显示桌面”悬停时的 Peek 会让窗口变透明，置底便签不参与。
    excluded = wintypes.BOOL(z == "bottom")
    _dwmapi.DwmSetWindowAttribute(hwnd, 12, ctypes.byref(excluded), ctypes.sizeof(excluded))
    _user32.SetWindowLongPtrW(hwnd, -8, widget._owner_hwnd)
    # 工具窗口会被最小化后的激活顺序跳过；APPWINDOW 会强制进任务栏。
    _user32.SetWindowLongPtrW(hwnd, -20, _user32.GetWindowLongPtrW(hwnd, -20) & ~(0x80 | 0x40000))
    if z == "bottom" and not widget.temporarily_raised:
        _user32.SetWindowPos(hwnd, HWND_BOTTOM, 0, 0, 0, 0, STAY)


def lift(widget, topmost=False):
    hwnd = int(widget.winId())
    _user32.SetWindowPos(hwnd, HWND_TOPMOST if topmost else HWND_TOP, 0, 0, 0, 0, STAY)
    if topmost and not _user32.GetWindowLongPtrW(hwnd, -20) & 0x8:
        # 置底便签正处于激活状态时，系统会忽略直接置顶，先取消置顶才会生效。
        _user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, STAY)
        _user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, STAY)


def move_windows(batch):
    """一次提交多个已显示窗口的位置；batch 为 [(窗口, 矩形)]。"""
    handle = _user32.BeginDeferWindowPos(len(batch)) if batch else None
    for widget, rect in batch:
        if handle:
            handle = _user32.DeferWindowPos(handle, int(widget.winId()), None, *rect.getRect(),
                                            NOZORDER | NOACTIVATE)
    if batch and not (handle and _user32.EndDeferWindowPos(handle)):
        for widget, rect in batch:  # 批量提交失败时逐个移动
            widget.setGeometry(rect)


def unpin(widget):
    """从置顶层放回普通层。"""
    _user32.SetWindowPos(int(widget.winId()), HWND_NOTOPMOST, 0, 0, 0, 0, STAY)


def is_topmost(widget):
    return bool(_user32.GetWindowLongPtrW(int(widget.winId()), -20) & 0x8)


def activate(widget):
    _user32.SetForegroundWindow(int(widget.winId()))


def window_message(widget, message):
    """便签 nativeEvent 的处理结果；None 表示交给 Qt。"""
    msg = wintypes.MSG.from_address(int(message))
    kind, hwnd, wparam, lparam = msg.message, msg.hWnd, msg.wParam, msg.lParam
    if kind == 0x0083 and wparam:  # WM_NCCALCSIZE：整个窗口都是客户区
        return 0
    if kind == 0x0085:  # WM_NCPAINT
        return 0
    if kind == 0x0086:  # WM_NCACTIVATE：保持浅色细边框
        return _user32.DefWindowProcW(hwnd, kind, 0, -1)
    if kind == 0x0084:  # WM_NCHITTEST：八个方向的拉伸由便签自己处理
        return 1
    bottom = widget.note["z"] == "bottom"
    if bottom and widget.note.get("visible", True):
        # 显示桌面、最小化全部都不能收走置底便签。
        hidden_by_shell = kind == 0x0018 and not wparam and not widget.resizing
        minimized = (kind == 0x0005 and wparam == 1) or (kind == 0x0047 and _user32.IsIconic(hwnd))
        if hidden_by_shell or minimized:
            if _guard is not None:
                _guard.request()
            return 0
        if kind == 0x0112 and wparam & 0xFFF0 == 0xF020:  # SC_MINIMIZE
            return 0
    if kind == 0x0112 and wparam & 0xFFF0 == 0xF000:  # SC_SIZE
        return 0
    if kind == 0x0046:  # WM_WINDOWPOSCHANGING
        position = ctypes.cast(lparam, ctypes.POINTER(_WINDOWPOS)).contents
        if not position.flags & NOSIZE:
            position.flags |= 0x0100  # SWP_NOCOPYBITS：尺寸改变时不搬运旧像素
        if bottom and not widget.temporarily_raised and not position.flags & NOZORDER:
            position.hwndInsertAfter = _bottom_insert_after(hwnd)
    return None


def _cloaked(hwnd):
    value = wintypes.DWORD()
    _dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(value), ctypes.sizeof(value))
    return value.value


def _bottom_insert_after(note_hwnd):
    """置底便签该插在哪个窗口后面：桌面之上、其他窗口之下。
    直接用 HWND_BOTTOM 会在 Win+D 后落到桌面后面。"""
    reference = _guard.reference if _guard is not None else None
    previous, topmost = HWND_TOP, None
    reference_seen = reference is None
    name = ctypes.create_unicode_buffer(256)
    hwnd = _user32.GetTopWindow(None)
    while hwnd:
        if hwnd == reference:
            reference_seen = True
        if (hwnd != note_hwnd and _user32.IsWindowVisible(hwnd) and not _user32.IsIconic(hwnd)
                and not _cloaked(hwnd)):
            _user32.GetClassNameW(hwnd, name, len(name))
            if name.value in ("Progman", "WorkerW"):
                if not reference_seen:
                    # “显示桌面”把桌面提到普通窗口之上，便签暂时跟上去，排在其他置顶窗口之下。
                    return topmost or HWND_TOPMOST
                if previous == HWND_TOP and _user32.GetWindowLongPtrW(note_hwnd, -20) & 0x8:
                    return HWND_NOTOPMOST  # 桌面回落后离开临时的置顶层
                return previous
            if _user32.GetWindowLongPtrW(hwnd, -20) & 0x8:
                topmost = hwnd
            else:
                previous = hwnd
        hwnd = _user32.GetWindow(hwnd, 2)  # GW_HWNDNEXT
    return HWND_BOTTOM  # 资源管理器可能正在重启


class BottomGuard(QObject):
    """监听系统窗口变化，让置底便签始终贴在桌面上。"""

    def __init__(self, notes, parent=None):
        super().__init__(parent)
        global _guard
        self._notes = notes
        self._pending = QTimer(self, singleShot=True, interval=30, timeout=self.refresh)
        # 独立的隐藏窗口标记普通窗口层的位置，它的句柄和顺序不会变。
        self.reference = _user32.CreateWindowExW(0, "STATIC", None, 0x88000000, 0, 0, 0, 0,
                                                 None, None, None, None)
        self._hooks = []

        @_WINEVENTPROC
        def on_event(_hook, event, _hwnd, object_id, child_id, _thread, _time):
            if event < 0x8000 or (object_id in (0, -4) and child_id == 0):
                self.request()

        self._callback = on_event
        for first, last in ((0x0003, 0x0003), (0x0016, 0x0017), (0x8002, 0x8004)):
            flags = 0 if first == 0x0003 else 2  # 前台变化也包括自己的窗口
            hook = _user32.SetWinEventHook(first, last, None, on_event, 0, 0, flags)
            if not hook:
                self.stop()
                raise ctypes.WinError(ctypes.get_last_error())
            self._hooks.append(hook)
        _guard = self

    def request(self):
        if not self._pending.isActive():
            self._pending.start()

    def stop(self):
        global _guard
        _guard = None
        self._pending.stop()
        for hook in self._hooks:
            _user32.UnhookWinEvent(hook)
        self._hooks = []
        if self.reference:
            _user32.DestroyWindow(self.reference)
            self.reference = None

    @staticmethod
    def _app_in_front():
        hwnd = _user32.GetForegroundWindow()
        if not hwnd:
            return True  # 激活切换的空档，先保持前移
        while hwnd:
            process = wintypes.DWORD()
            _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process))
            if process.value == os.getpid():
                return True
            hwnd = _user32.GetWindow(hwnd, 4)  # GW_OWNER，输入法窗口也算
        return False

    def refresh(self):
        notes = list(self._notes())
        if any(note.temporarily_raised for note in notes) and not self._app_in_front():
            for note in notes:
                if not note.dock_revealing:
                    note.temporarily_raised = False
        for note in notes:
            if note.note["z"] != "bottom" or not note.note.get("visible", True) or note.resizing:
                continue
            hwnd = int(note.winId())
            if _user32.IsIconic(hwnd) or not _user32.IsWindowVisible(hwnd):
                _user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
            if note.temporarily_raised:
                continue
            anchor = _bottom_insert_after(hwnd)
            special = (HWND_TOP, HWND_BOTTOM, HWND_NOTOPMOST)
            on_top = anchor == HWND_TOPMOST or (
                anchor not in special and bool(_user32.GetWindowLongPtrW(anchor, -20) & 0x8))
            flags = STAY | 0x0200 | 0x0400
            # 先换到对应的层，再插到该层最后一个窗口后面；不改变便签保存的置底状态。
            if on_top != bool(_user32.GetWindowLongPtrW(hwnd, -20) & 0x8):
                _user32.SetWindowPos(hwnd, HWND_TOPMOST if on_top else HWND_NOTOPMOST, 0, 0, 0, 0, flags)
            # 有些系统窗口拒绝插入，改用它上面的下一个窗口。
            while not _user32.SetWindowPos(hwnd, anchor, 0, 0, 0, 0, flags):
                if anchor in (*special, HWND_TOPMOST):
                    break
                anchor = _user32.GetWindow(anchor, 3)  # GW_HWNDPREV
                if anchor == hwnd:
                    anchor = _user32.GetWindow(anchor, 3)
                if not anchor:
                    break
                if not on_top and _user32.GetWindowLongPtrW(anchor, -20) & 0x8:
                    anchor = HWND_NOTOPMOST


class GlobalHotkeys(QWidget):
    """在隐藏窗口上注册系统快捷键；triggered(动作) 在按下时调用。"""

    def __init__(self, triggered):
        super().__init__()
        self._triggered = triggered
        self._active = {}   # 动作 → (编号, 组合键)
        self._serial = 0

    def register(self, action, value):
        """新组合注册成功后才释放旧组合；被占用时返回 False，原绑定继续有效。"""
        modifiers, key = hotkeys.parse(value)
        self._serial += 1
        if not _user32.RegisterHotKey(int(self.winId()), self._serial, modifiers | 0x4000, key):
            return False
        self.release(action)
        self._active[action] = self._serial, value
        return True

    def release(self, action):
        if action in self._active:
            _user32.UnregisterHotKey(int(self.winId()), self._active.pop(action)[0])

    def active(self):
        return {action: value for action, (_, value) in self._active.items()}

    def stop(self):
        for action in self.active():
            self.release(action)

    def nativeEvent(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x0312:
                for action, (identity, _) in self._active.items():
                    if identity == msg.wParam:
                        self._triggered(action)
                        return True, 0
        return False, 0


# ---- 开机启动 ----
_AUTOSTART_KEY, _AUTOSTART_NAME = r"Software\Microsoft\Windows\CurrentVersion\Run", "z-note"


def autostart_registered():
    if not getattr(sys, "frozen", False):
        return True
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _AUTOSTART_KEY) as key:
            command, kind = winreg.QueryValueEx(key, _AUTOSTART_NAME)
    except FileNotFoundError:
        return False
    return kind == winreg.REG_SZ and os.path.normcase(command) == os.path.normcase(f'"{sys.executable}"')


def set_autostart(on):
    # 从源码运行时不写注册表，以免覆盖已安装版本的启动项。
    if not getattr(sys, "frozen", False):
        return
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _AUTOSTART_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if on:
                winreg.SetValueEx(key, _AUTOSTART_NAME, 0, winreg.REG_SZ, f'"{sys.executable}"')
            else:
                winreg.DeleteValue(key, _AUTOSTART_NAME)
    except FileNotFoundError:
        if on:
            raise


class ResizeFrame(ResizeSurface):
    """拉伸期间代替便签显示：位置、尺寸和画面一次提交，对侧内容不会错位。"""

    def __init__(self, widget):
        self.widget = widget
        hwnd = int(widget.winId())
        note = SimpleNamespace(hwnd=hwnd, d=widget.note)
        super().__init__(note, hwnd, widget.geometry().getRect(), restore_bottom=not widget.temporarily_raised)

    def show_frame(self, rect):
        self.ensure_capacity(rect.width(), rect.height())
        stride = self.capacity[0] * 4
        pixels = (ctypes.c_ubyte * (stride * self.capacity[1])).from_address(self.bits.value)
        self.widget.render(QImage(pixels, rect.width(), rect.height(), stride,
                                  QImage.Format.Format_RGB32), QPoint())
        self._upload(rect.getRect())

    def finish(self):
        self.widget.repaint()
        _dwmapi.DwmFlush()  # 等真窗口的画面进入合成，再撤掉这一层
        self.close()
