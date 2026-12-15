"""两个系统的平台接口是否一致，以及 macOS 的按键和数据目录规则。可在任一系统运行。"""
import ast
import os
import sys
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent

from test_editor import EditorCase, line

from znote import hotkeys

ROOT = Path(__file__).resolve().parent.parent


def public_names(name):
    """模块里公开的函数、类（含方法和参数）和常量。"""
    tree = ast.parse((ROOT / "znote" / "platform" / f"{name}.py").read_text(encoding="utf-8"))
    return {node.name: len(node.args.args) for node in tree.body
            if isinstance(node, ast.FunctionDef) and not node.name.startswith("_")}


def load_for(system, path):
    spec = importlib.util.spec_from_file_location("probe", ROOT / path)
    module = importlib.util.module_from_spec(spec)
    with patch("sys.platform", system):
        spec.loader.exec_module(module)
    return module


class PlatformTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "互斥量只在 Windows 上用")
    def test_second_instance_is_refused(self):
        from znote.platform import windows
        name = f"z-note-test-{os.getpid()}"
        self.assertTrue(windows.claim_instance(name))
        self.assertFalse(windows.claim_instance(name))

    def test_both_platforms_offer_the_same_functions(self):
        self.assertEqual(public_names("windows"), public_names("macos"))

    def test_macos_hotkeys_use_option_control_and_command(self):
        mac = load_for("darwin", "znote/hotkeys.py")
        self.assertEqual(mac.parse("Ctrl+Alt+N"), (3, 45))
        self.assertEqual(mac.text({}, "convert"), "Cmd+Shift+L")
        self.assertEqual(len(set(mac.KEYS.values())), len(mac.KEYS))
        for value, allowed in (("Cmd+C", False), ("Cmd+Q", False), ("Shift+A", False), ("A", False),
                               ("Ctrl+Alt+H", False), ("F8", True), ("Cmd+Shift+M", True), ("Ctrl+C", True)):
            self.assertEqual(mac.conflict({}, "new", value) is None, allowed, value)

    def test_windows_hotkey_rules_are_unchanged(self):
        windows = load_for("win32", "znote/hotkeys.py")
        self.assertEqual(windows.parse("Ctrl+Alt+N"), (3, 78))
        for value, allowed in (("Ctrl+C", False), ("Shift+F", False), ("F8", True), ("Shift+F24", True),
                               ("Alt+1", True)):
            self.assertEqual(windows.conflict({}, "new", value) is None, allowed, value)

    def test_macos_data_lives_in_application_support(self):
        self.assertTrue(load_for("darwin", "storage.py").DATA_DIR.replace("\\", "/")
                        .endswith("/Library/Application Support/z-note"))


class MacEditorTests(EditorCase):
    def test_command_and_option_move_like_other_mac_apps(self):
        from znote.editor import NoteEditor
        Key = Qt.Key
        for key, command, option, expected in (
                (Key.Key_Left, True, False, (Key.Key_Home, False)), (Key.Key_Down, True, False, (Key.Key_End, True)),
                (Key.Key_Right, False, True, (Key.Key_Right, True)), (Key.Key_A, True, False, (Key.Key_A, True))):
            self.assertEqual(NoteEditor._mac_move(key, command=command, option=option), expected)

    def test_trackpad_scrolls_exactly_as_far_as_the_fingers(self):
        editor = self.open([line("text", str(i)) for i in range(60)])
        for delta in (-30, -7, 12):
            before, point = editor.scroll, QPointF(20, 20)
            editor.wheelEvent(QWheelEvent(point, point, QPoint(0, delta), QPoint(0, delta * 2),
                                          Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                          Qt.ScrollPhase.ScrollUpdate, False))
            self.assertEqual(editor.scroll, before - delta)


if __name__ == "__main__":
    unittest.main()
