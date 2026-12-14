"""快捷键的名称、默认值和解析。文字格式与已保存的设置一致，如 Ctrl+Alt+N；Cmd 只在 macOS 出现。"""
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence

GLOBAL = {"new": ("newHotkey", "Ctrl+Alt+N"),
          "hide": ("hideHotkey", "Ctrl+Alt+H"),
          "show": ("showHotkey", "Ctrl+Alt+S")}
MAC = sys.platform == "darwin"
LOCAL = {"convert": ("convertHotkey", "Cmd+Shift+L" if MAC else "Ctrl+Shift+L")}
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
if MAC:
    RESERVED = {key.replace("Ctrl", "Cmd"): label for key, label in RESERVED.items()} | {"Cmd+Q": "退出"}
    # 按键位置对应的虚拟键码（Carbon kVK_*）。
    KEYS = {**{name: code for code, name in enumerate(
                "A S D F H G Z X C V ? B Q W E R Y T 1 2 3 4 6 5 ? 9 7 ? 8 0 ? O U ? I P".split()) if name != "?"},
            "L": 37, "J": 38, "K": 40, "N": 45, "M": 46,
            **{f"F{k + 1}": code for k, code in enumerate(
                (122, 120, 99, 118, 96, 97, 98, 100, 101, 109, 103, 111, 105, 107, 113, 106, 64, 79, 80, 90))},
            "Space": 49, "Tab": 48, "Enter": 36, "Backspace": 51, "Insert": 114, "Delete": 117, "Home": 115,
            "End": 119, "PgUp": 116, "PgDn": 121, "Left": 123, "Right": 124, "Down": 125, "Up": 126}
else:
    KEYS = {**{chr(k): k for k in range(65, 91)},
            **{str(k): 48 + k for k in range(10)},
            **{f"F{k}": 111 + k for k in range(1, 25)},
            "Space": 32, "Tab": 9, "Enter": 13, "Backspace": 8,
            "Insert": 45, "Delete": 46, "Home": 36, "End": 35,
            "PgUp": 33, "PgDn": 34, "Left": 37, "Up": 38, "Right": 39, "Down": 40}
_MODIFIERS = {"Alt": 1, "Ctrl": 2, "Shift": 4, "Cmd": 8}


def _held(event):
    """按住的修饰键名称，按显示顺序。Qt 在 macOS 上把 ⌘ 报成 Control，把 ⌃ 报成 Meta。"""
    Modifier = Qt.KeyboardModifier
    flags = ((("Cmd", Modifier.ControlModifier), ("Ctrl", Modifier.MetaModifier)) if MAC
             else (("Ctrl", Modifier.ControlModifier),)) + (
                 ("Alt", Modifier.AltModifier), ("Shift", Modifier.ShiftModifier))
    return [name for name, flag in flags if event.modifiers() & flag]


def parse(value):
    """返回 (修饰键, 系统虚拟键码)；修饰键为 Alt 1、Ctrl 2、Shift 4、Cmd 8。"""
    *modifiers, key = value.split("+")
    return sum(_MODIFIERS[name] for name in modifiers), KEYS[key]


def text(settings, action):
    setting, default = {**GLOBAL, **LOCAL}[action]
    return settings.get(setting, default)


def matches(event, value):
    if not event.nativeVirtualKey() and not event.nativeModifiers():    # 不是来自键盘的事件
        names = {"PgDn": "PgDown", "Enter": "Return"} | ({"Cmd": "Ctrl", "Ctrl": "Meta"} if MAC else {})
        return QKeySequence(event.keyCombination()) == QKeySequence(
            "+".join(names.get(part, part) for part in value.split("+")))
    # 按键码比较，Shift 或 Option 改变字符时仍能匹配。
    return (sum(_MODIFIERS[name] for name in _held(event)), event.nativeVirtualKey()) == parse(value)


def from_event(event):
    """把按键事件写成 Ctrl+Alt+N 这样的文字；只按了修饰键或不支持的键时返回 None。"""
    key = next((name for name, code in KEYS.items() if code == event.nativeVirtualKey()), None)
    return None if key is None else "+".join([*_held(event), key])


def conflict(settings, action, value):
    """这个组合键不能用于 action 的原因；可以使用时返回 None。"""
    parsed = parse(value)
    for other, label in LABELS.items():
        if other != action and parse(text(settings, other)) == parsed:
            return f"此快捷键已用于另一项功能“{label}”，请换一个组合键。"
    for shortcut, label in RESERVED.items():
        if parse(shortcut) == parsed:
            return f"此快捷键与正文已有的“{label}”快捷键冲突，请换一个组合键。"
    if not parsed[0] & 11 and not (value[-1:].isdigit() and value.split("+")[-1].startswith("F")):
        return ("请使用 Cmd / Ctrl / Alt 组合键，或 F1–F20 功能键。" if MAC
                else "请使用 Ctrl / Alt 组合键，或 F1–F24 功能键。")
    return None
