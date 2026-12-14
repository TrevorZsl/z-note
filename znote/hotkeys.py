"""快捷键的名称、默认值和解析。文字格式与已保存的设置一致，如 Ctrl+Alt+N。"""
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence

GLOBAL = {"new": ("newHotkey", "Ctrl+Alt+N"),
          "hide": ("hideHotkey", "Ctrl+Alt+H"),
          "show": ("showHotkey", "Ctrl+Alt+S")}
LOCAL = {"convert": ("convertHotkey", "Ctrl+Shift+L")}
KEYS = {**{chr(k): k for k in range(65, 91)},
        **{str(k): 48 + k for k in range(10)},
        **{f"F{k}": 111 + k for k in range(1, 25)},
        "Space": 32, "Tab": 9, "Enter": 13, "Backspace": 8,
        "Insert": 45, "Delete": 46, "Home": 36, "End": 35,
        "PgUp": 33, "PgDn": 34, "Left": 37, "Up": 38, "Right": 39, "Down": 40}


def parse(value):
    """返回 (修饰键, Windows 虚拟键码)；修饰键为 Alt 1、Ctrl 2、Shift 4。"""
    parts = value.split("+")
    modifiers = sum({"Ctrl": 2, "Alt": 1, "Shift": 4}[part] for part in parts[:-1])
    return modifiers, KEYS[parts[-1]]


def text(settings, action):
    setting, default = {**GLOBAL, **LOCAL}[action]
    return settings.get(setting, default)


def matches(event, value):
    if sys.platform != "win32" or not event.nativeVirtualKey():
        portable = value.replace("PgDn", "PgDown").replace("Enter", "Return")
        return QKeySequence(event.keyCombination()) == QKeySequence(portable)
    # 按键码比较，Shift 改变字符时仍能匹配。
    Modifier = Qt.KeyboardModifier
    held = sum(value for flag, value in ((Modifier.ControlModifier, 2), (Modifier.AltModifier, 1),
                                         (Modifier.ShiftModifier, 4)) if event.modifiers() & flag)
    return (held, event.nativeVirtualKey()) == parse(value)
