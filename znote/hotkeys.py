"""快捷键的名称、默认值和解析。文字格式与已保存的设置一致，如 Ctrl+Alt+N。"""
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence

GLOBAL = {"new": ("newHotkey", "Ctrl+Alt+N"),
          "hide": ("hideHotkey", "Ctrl+Alt+H"),
          "show": ("showHotkey", "Ctrl+Alt+S")}
LOCAL = {"convert": ("convertHotkey", "Ctrl+Shift+L")}
LABELS = {"new": "新建便签", "show": "显示所有便签", "hide": "隐藏所有便签", "convert": "文字／待办切换"}
# 正文编辑已占用的组合键，不允许再分配。
RESERVED = {
    "Ctrl+A": "全选", "Ctrl+C": "复制", "Ctrl+X": "剪切", "Ctrl+V": "粘贴",
    "Ctrl+Z": "撤销", "Ctrl+Y": "重做", "Ctrl+Shift+Z": "重做",
    "Ctrl+Insert": "复制", "Shift+Insert": "粘贴", "Shift+Delete": "剪切",
    "Ctrl+Left": "光标移动", "Ctrl+Right": "光标移动", "Ctrl+Up": "光标移动", "Ctrl+Down": "光标移动",
    "Ctrl+Home": "光标移动", "Ctrl+End": "光标移动",
    "Ctrl+Shift+Left": "选区移动", "Ctrl+Shift+Right": "选区移动", "Ctrl+Shift+Up": "选区移动",
    "Ctrl+Shift+Down": "选区移动", "Ctrl+Shift+Home": "选区移动", "Ctrl+Shift+End": "选区移动",
    "Ctrl+Backspace": "删除文字", "Ctrl+Delete": "删除文字", "Ctrl+D": "删除文字", "Ctrl+H": "删除文字",
    "Ctrl+K": "删除至行尾", "Ctrl+O": "插入换行", "Ctrl+T": "交换字符", "Ctrl+I": "插入制表符",
    "Ctrl+Tab": "切换焦点", "Ctrl+Shift+Tab": "切换焦点",
    "Ctrl+Space": "设置选区起点", "Ctrl+Shift+Space": "扩展选区",
    "Ctrl+PgUp": "水平翻页", "Ctrl+PgDn": "水平翻页"}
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


def from_event(event):
    """把按键事件写成 Ctrl+Alt+N 这样的文字；只按了修饰键或不支持的键时返回 None。"""
    # shortcut: 只认 Windows 键码，移植 macOS 时补上 Qt 键码。
    key = next((name for name, code in KEYS.items() if code == event.nativeVirtualKey()), None)
    if key is None:
        return None
    Modifier = Qt.KeyboardModifier
    held = [name for flag, name in ((Modifier.ControlModifier, "Ctrl"), (Modifier.AltModifier, "Alt"),
                                    (Modifier.ShiftModifier, "Shift")) if event.modifiers() & flag]
    return "+".join([*held, key])


def conflict(settings, action, value):
    """这个组合键不能用于 action 的原因；可以使用时返回 None。"""
    parsed = parse(value)
    for other, label in LABELS.items():
        if other != action and parse(text(settings, other)) == parsed:
            return f"此快捷键已用于另一项功能“{label}”，请换一个组合键。"
    for shortcut, label in RESERVED.items():
        if parse(shortcut) == parsed:
            return f"此快捷键与正文已有的“{label}”快捷键冲突，请换一个组合键。"
    if not parsed[0] & 3 and not 112 <= parsed[1] <= 135:
        return "请使用 Ctrl / Alt 组合键，或 F1–F24 功能键。"
    return None
