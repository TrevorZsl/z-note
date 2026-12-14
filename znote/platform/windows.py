"""Windows 专用：无边框窗口、DWM 圆角和系统动画设置。"""
import ctypes
from ctypes import wintypes
from types import SimpleNamespace

from PySide6.QtCore import QPoint
from PySide6.QtGui import QImage

from resize_surface import ResizeSurface

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_dwmapi = ctypes.WinDLL("dwmapi")
_user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
_user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
_user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
_user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_int, ctypes.c_int, wintypes.UINT]
_user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, wintypes.LPVOID, wintypes.UINT]
_user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.DefWindowProcW.restype = ctypes.c_ssize_t
_dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]


class _WINDOWPOS(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("hwndInsertAfter", wintypes.HWND),
                ("x", ctypes.c_int), ("y", ctypes.c_int), ("cx", ctypes.c_int), ("cy", ctypes.c_int),
                ("flags", wintypes.UINT)]


def animations_enabled():
    allowed = wintypes.BOOL()
    return bool(_user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(allowed), 0) and allowed.value)


def prepare_window(widget):
    """圆角、细边框和阴影交给 DWM；可拉伸样式只用来取得阴影，非客户区由 window_message 去掉。"""
    hwnd = int(widget.winId())
    corner = ctypes.c_int(2)  # DWMWCP_ROUND
    _dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner), ctypes.sizeof(corner))
    _user32.SetWindowLongPtrW(hwnd, -16, _user32.GetWindowLongPtrW(hwnd, -16) | 0x00040000)
    _user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)


def window_message(message):
    """nativeEvent 的处理结果；None 表示交给 Qt。"""
    msg = wintypes.MSG.from_address(int(message))
    if msg.message == 0x0083 and msg.wParam:  # WM_NCCALCSIZE：整个窗口都是客户区
        return 0
    if msg.message == 0x0085:  # WM_NCPAINT
        return 0
    if msg.message == 0x0086:  # WM_NCACTIVATE：保持浅色细边框
        return _user32.DefWindowProcW(msg.hWnd, msg.message, 0, -1)
    if msg.message == 0x0084:  # WM_NCHITTEST：八个方向的拉伸由便签自己处理
        return 1
    if msg.message == 0x0046:  # WM_WINDOWPOSCHANGING：尺寸改变时不搬运旧像素
        position = ctypes.cast(msg.lParam, ctypes.POINTER(_WINDOWPOS)).contents
        if not position.flags & 0x0001:
            position.flags |= 0x0100  # SWP_NOCOPYBITS
    return None


class ResizeFrame(ResizeSurface):
    """拉伸期间代替便签显示：位置、尺寸和画面一次提交，对侧内容不会错位。"""

    def __init__(self, widget):
        self.widget = widget
        hwnd = int(widget.winId())
        note = SimpleNamespace(hwnd=hwnd, d=widget.note)
        super().__init__(note, hwnd, widget.geometry().getRect())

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
