"""编辑器与便签窗口的行为测试。运行：python -m unittest discover -s tests_qt"""
import os
import sys
import time
import unittest

if sys.platform == "win32":
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "0")

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QInputMethodEvent, QMouseEvent, QTextCharFormat
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from znote import fonts, hotkeys, motion, platform
from znote.editor import BODY_PAD_Y, EditorStyle, Row, from_utf16, to_utf16
from znote.note_window import NoteWindow
from znote.popups import set_ui_font
from znote.visibility import NoteMotion

app = QApplication.instance() or QApplication([])
fonts.load_fonts()
platform.animations_enabled = lambda: True     # 构建机可能关闭了系统动画
STYLE = EditorStyle(fonts.families("classic"), 11, 96)
set_ui_font(fonts.families("classic"), 96)


def line(kind, text="", checked=False):
    return {"type": kind, "text": text, "checked": checked}


def note(lines, **extra):
    return {"id": "test", "x": 100, "y": 90, "w": 300, "h": 340, "z": "normal",
            "opacity": 1.0, "visible": True, "lines": lines, **extra}


class StubApp:
    """便签窗口需要的应用接口，只记录调用。"""

    def __init__(self):
        self.motion = NoteMotion()
        self.data = {"settings": {"opacity": 1.0}}
        self.calls = []

    def hotkey_text(self, action):
        return hotkeys.text({}, action)

    def schedule_save(self):
        pass

    def __getattr__(self, name):
        return lambda *args, **options: self.calls.append((name, args))


class EditorCase(unittest.TestCase):
    LINES = [line("text", "标题"), line("todo", "第一条待办"), line("todo", "第二条", True), line("text", "结尾")]

    def open(self, lines=None, **extra):
        self.app = StubApp()
        self.window = NoteWindow(self.app, note([dict(item) for item in lines or self.LINES], **extra), STYLE)
        self.addCleanup(self.window.deleteLater)
        self.window.show()
        self.editor = self.window.editor
        self.editor.setFocus()
        app.processEvents()
        return self.editor

    def texts(self):
        return [item["text"] for item in self.editor.lines]

    def mouse(self, kind, x, y):
        buttons = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else Qt.MouseButton.LeftButton
        button = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove else Qt.MouseButton.LeftButton
        point = QPointF(x, y)
        app.sendEvent(self.editor, QMouseEvent(
            kind, point, self.editor.mapToGlobal(point), button, buttons, Qt.KeyboardModifier.NoModifier))

    def drag(self, start, end):
        self.mouse(QEvent.Type.MouseButtonPress, *start)
        self.mouse(QEvent.Type.MouseMove, *end)

    def row_y(self, index):
        return self.editor._row_top(index) - self.editor.scroll + self.editor._rows[index].height / 2

    def wait_removal(self):
        deadline = time.perf_counter() + 2
        while self.editor._removal and time.perf_counter() < deadline:
            app.processEvents()


class LayoutTests(EditorCase):
    def test_utf16_positions_round_trip_with_emoji(self):
        value = "a😀中"
        self.assertEqual([to_utf16(value, i) for i in range(4)], [0, 1, 3, 4])
        self.assertEqual([from_utf16(value, i) for i in (0, 1, 3, 4)], [0, 1, 2, 3])

    def test_wrapping_never_starts_a_row_with_punctuation(self):
        value = "今天要完成很多事情，包括整理资料、写完报告。然后休息，再继续、直到全部做完。" * 4
        for width in range(180, 420, 7):
            segments = Row(STYLE, value, True, width).segments
            self.assertEqual(segments[0][0], 0)
            self.assertEqual(segments[-1][1], len(value))
            for (_, end), (start, _) in zip(segments, segments[1:]):
                self.assertEqual(end, start)
                self.assertNotIn(value[start], "，。、")

    def test_wrapping_breaks_inside_long_latin_words(self):
        value = "W" * 80
        segments = Row(STYLE, value, False, 252).segments
        self.assertGreater(len(segments), 2)
        self.assertEqual(len({end - start for start, end in segments[:-1]}), 1)

    def test_typing_relayouts_only_the_changed_row(self):
        editor = self.open([line("text", f"第{i}行") for i in range(200)])
        before = list(editor._rows)
        QTest.keyClicks(editor, "x")
        self.assertIsNot(editor._rows[0], before[0])
        self.assertTrue(all(a is b for a, b in zip(editor._rows[1:], before[1:])))


class EditingTests(EditorCase):
    def test_typing_enter_and_undo(self):
        editor = self.open()
        editor.move_caret((1, 5))
        QTest.keyClicks(editor, "ab")
        QTest.keyClick(editor, Qt.Key.Key_Return)
        self.assertEqual(self.texts(), ["标题", "第一条待办ab", "", "第二条", "结尾"])
        self.assertEqual(editor.caret, (2, 0))
        for _ in range(3):
            QTest.keyClick(editor, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.texts(), [item["text"] for item in self.LINES])
        for _ in range(3):
            QTest.keyClick(editor, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.texts(), ["标题", "第一条待办ab", "", "第二条", "结尾"])

    def test_emoji_is_deleted_as_one_character(self):
        editor = self.open([line("text", "a😀👨‍👩‍👧b")])
        editor.move_caret((0, len("a😀👨‍👩‍👧")))
        QTest.keyClick(editor, Qt.Key.Key_Backspace)
        self.assertEqual(self.texts(), ["a😀b"])
        QTest.keyClick(editor, Qt.Key.Key_Backspace)
        self.assertEqual(self.texts(), ["ab"])

    def test_convert_shortcut_keeps_selection_and_repeats(self):
        editor = self.open()
        editor.move_caret((1, 0))
        editor.move_caret((2, 3), extend=True)
        modifiers = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
        QTest.keyClick(editor, Qt.Key.Key_L, modifiers)
        self.assertEqual([item["type"] for item in editor.lines], ["text"] * 4)
        self.assertEqual(editor.selection, ((1, 0), (2, 3)))
        QTest.keyClick(editor, Qt.Key.Key_L, modifiers)
        self.assertEqual([item["type"] for item in editor.lines], ["text", "todo", "todo", "text"])

    def test_structured_clipboard_round_trip(self):
        clipboard = app.clipboard()
        saved = clipboard.text()
        self.addCleanup(clipboard.setText, saved)
        editor = self.open()
        editor.move_caret((1, 0))
        editor.move_caret((2, 3), extend=True)
        editor.copy()
        self.assertEqual(clipboard.text().replace("\r\n", "\n"), "第一条待办\n第二条")
        editor.move_caret((3, 2))
        editor.paste()
        self.assertEqual(editor.lines[4:], [line("todo", "第一条待办"), line("todo", "第二条", True)])

    def test_checkbox_click_toggles_only_the_checkbox(self):
        editor = self.open()
        box = editor._check_rect(1).center()
        QTest.mouseClick(editor, Qt.MouseButton.LeftButton, pos=box)
        self.assertTrue(editor.lines[1]["checked"])
        QTest.mouseClick(editor, Qt.MouseButton.LeftButton, pos=QPoint(box.x() + 60, box.y()))
        self.assertTrue(editor.lines[1]["checked"])


class SelectionTests(EditorCase):
    def test_drag_to_empty_row_selects_it_and_keeps_caret_there(self):
        editor = self.open([line("text", "一"), line("todo"), line("text"), line("text", "四")])
        self.drag((13, self.row_y(0)), (200, self.row_y(2)))
        self.assertEqual(editor.selection, ((0, 0), (3, 0)))
        self.assertEqual(editor.caret, (2, 0))
        QTest.keyClick(editor, Qt.Key.Key_Delete)
        self.assertEqual(self.texts(), ["四"])

    def test_double_click_stays_in_clicked_row(self):
        editor = self.open([line("text", "ab cd"), line("text"), line("text", "ef")])
        point = QPoint(14, round(self.row_y(0)))
        QTest.mouseClick(editor, Qt.MouseButton.LeftButton, pos=point)
        QTest.mouseDClick(editor, Qt.MouseButton.LeftButton, pos=point)
        self.assertEqual(editor.selection, ((0, 0), (0, 2)))
        self.assertEqual(editor.caret, (0, 0))

    def test_vertical_navigation_stays_on_wrapped_display_row(self):
        editor = self.open([line("todo", "换行内容" * 20)])
        segments = editor._rows[0].segments
        self.assertGreater(len(segments), 2)
        editor.move_caret((0, segments[0][1] - 1))
        QTest.keyClick(editor, Qt.Key.Key_Down)
        self.assertEqual(editor._rows[0].segment_of(editor.caret[1]), 1)
        QTest.keyClick(editor, Qt.Key.Key_Up)
        self.assertEqual(editor._rows[0].segment_of(editor.caret[1]), 0)

    def test_selection_rects_stay_left_of_the_drag_gutter(self):
        editor = self.open([line("todo", "换行内容" * 20)])
        editor.select_all()
        rects = editor.selection_rects(0, 0)
        self.assertEqual(len(rects), len(editor._rows[0].segments))
        self.assertTrue(all(right <= editor.width() - 66 for _, _, right, _ in rects))
        self.assertTrue(all(a[3] == b[1] for a, b in zip(rects, rects[1:])))


class InputMethodTests(EditorCase):
    def compose(self, text, cursor=None, commit=""):
        attributes = [] if cursor is None else [QInputMethodEvent.Attribute(
            QInputMethodEvent.AttributeType.Cursor, cursor, 1, QTextCharFormat())]
        event = QInputMethodEvent(text, attributes)
        event.setCommitString(commit)
        app.sendEvent(self.editor, event)

    def test_only_confirmed_text_is_saved(self):
        editor = self.open([line("todo", "前后")])
        editor.move_caret((0, 1))
        self.compose("ni'hao", 3)
        self.assertEqual(self.texts(), ["前后"])
        self.assertEqual(editor._rows[0].text, "前ni'hao后")
        self.compose("", commit="你好")
        self.assertEqual(self.texts(), ["前你好后"])
        self.assertEqual(editor.caret, (0, 3))
        self.assertFalse(editor.composing)

    def test_cancel_restores_selected_rows_and_checkboxes(self):
        editor = self.open()
        editor.move_caret((1, 2))
        editor.move_caret((2, 1), extend=True)
        self.compose("pin", 3)
        self.assertEqual(len(editor.lines), 3)
        self.compose("")
        self.assertEqual(editor.lines, self.LINES)
        self.assertEqual(editor.selection, ((1, 2), (2, 1)))


class MotionTests(EditorCase):
    def test_removed_rows_collapse_along_the_original_curve(self):
        editor = self.open()
        follower = editor._row_top(3)
        height = editor._rows[1].height
        editor.move_caret((2, 0))
        editor.lines[1]["text"] = ""
        editor._commit((2, 0))
        QTest.keyClick(editor, Qt.Key.Key_Backspace)
        removal = editor._removal
        self.assertIsNotNone(removal)
        self.assertEqual(editor._row_top(2), follower)  # 首帧前下面的行还在原处
        editor._removal_timer.stop()
        removal["began"] = time.perf_counter() - motion.ROW_REMOVAL / 2
        removal["scroll_to"] = 0
        editor._removal_frame()
        self.assertAlmostEqual(removal["extra"], height * .25, delta=height * .03)
        editor._removal_timer.start()
        self.wait_removal()
        self.assertEqual(editor._row_top(2), follower - height)

    def test_removing_more_than_a_screen_skips_the_motion(self):
        editor = self.open([line("text", str(i)) for i in range(60)])
        editor.move_caret((0, 0))
        editor.move_caret((40, 2), extend=True)
        QTest.keyClick(editor, Qt.Key.Key_Delete)
        self.assertIsNone(editor._removal)
        self.assertEqual(len(editor.lines), 19)

    def test_removing_rows_at_scrolled_bottom_settles_at_the_new_bottom(self):
        editor = self.open([line("todo", str(i)) for i in range(30)])
        editor.move_caret((29, 2))
        self.assertEqual(editor.scroll, editor.content_height - editor.height())
        editor.move_caret((28, 0))
        editor.move_caret((29, 2), extend=True)
        QTest.keyClick(editor, Qt.Key.Key_Delete)
        self.assertIsNotNone(editor._removal)
        self.wait_removal()
        self.assertEqual(editor.scroll, editor.content_height - editor.height())

    def test_wheel_follows_the_time_constant(self):
        total = 36
        self.assertEqual(motion.wheel_step(total, motion.WHEEL_TIME_CONSTANT), 23)
        self.assertEqual(motion.wheel_step(-total, motion.WHEEL_TIME_CONSTANT), -23)
        self.assertEqual(motion.wheel_step(total, 10), 36)


class RowDragTests(EditorCase):
    def start(self, row):
        self.drag((self.editor.width() - 43, self.row_y(row)), (self.editor.width() - 43, self.row_y(row)))

    def test_drag_is_preview_only_then_one_undoable_move(self):
        editor = self.open()
        self.start(1)
        self.mouse(QEvent.Type.MouseMove, editor.width() - 43, self.row_y(3) + 8)
        self.assertEqual(self.texts(), [item["text"] for item in self.LINES])
        self.mouse(QEvent.Type.MouseButtonRelease, editor.width() - 43, self.row_y(3) + 8)
        self.assertEqual(self.texts(), ["标题", "第二条", "结尾", "第一条待办"])
        editor.undo()
        self.assertEqual(self.texts(), [item["text"] for item in self.LINES])

    def test_whole_visible_handle_starts_a_drag(self):
        editor = self.open()
        for x in (54, 43, 31, 20):
            self.mouse(QEvent.Type.MouseButtonPress, editor.width() - x, self.row_y(1))
            self.assertIsNotNone(editor._drag, x)
            self.mouse(QEvent.Type.MouseButtonRelease, editor.width() - x, self.row_y(1))

    def test_escape_cancels_drag_and_restores_scroll(self):
        editor = self.open([line("text", str(i)) for i in range(40)])
        self.start(2)
        self.mouse(QEvent.Type.MouseMove, editor.width() - 43, editor.height() - 2)
        for _ in range(5):
            editor.columns.row_drag.advance(.05)
        self.assertGreater(editor.scroll, 0)
        QTest.keyClick(editor, Qt.Key.Key_Escape)
        self.assertIsNone(editor._drag)
        self.assertEqual(editor.scroll, 0)
        self.assertEqual(self.texts()[:3], ["0", "1", "2"])


class WindowTests(EditorCase):
    def test_eight_directions_keep_the_opposite_edge(self):
        rect = QRect(100, 90, 300, 340)
        for left, right in ((True, False), (False, True), (False, False)):
            for top, bottom in ((True, False), (False, True), (False, False)):
                for dx, dy in ((40, 30), (-40, -30), (900, 900), (-900, -900)):
                    result = NoteWindow.resized(rect, dx, dy, (left, right, top, bottom), 280)
                    self.assertGreaterEqual(result.width(), 280)
                    self.assertGreaterEqual(result.height(), 230)
                    if left:
                        self.assertEqual(result.right(), rect.right())
                    else:
                        self.assertEqual(result.left(), rect.left())
                    if top:
                        self.assertEqual(result.bottom(), rect.bottom())
                    else:
                        self.assertEqual(result.top(), rect.top())

    def test_resize_drag_reflows_and_escape_restores(self):
        self.open()
        window, rect = self.window, self.window.geometry()

        def send(kind, dx):
            point = QPointF(rect.x() + 2 + dx, rect.y() + 150)
            app.sendEvent(window, QMouseEvent(
                kind, QPointF(window.mapFromGlobal(point)), point, Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier))

        send(QEvent.Type.MouseButtonPress, 0)
        send(QEvent.Type.MouseMove, -90)
        self.assertEqual(window.geometry(), rect.adjusted(-90, 0, 0, 0))
        QTest.keyClick(window, Qt.Key.Key_Escape)
        self.assertEqual(window.geometry(), rect)
        self.assertIsNone(window._frame)
        send(QEvent.Type.MouseButtonPress, 0)
        send(QEvent.Type.MouseMove, -40)
        send(QEvent.Type.MouseButtonRelease, -40)
        self.assertEqual((window.note["x"], window.note["w"]), (rect.x() - 40, rect.width() + 40))

    def test_body_starts_below_toolbar_and_ends_above_footer(self):
        editor = self.open()
        self.assertEqual(editor._row_top(0), BODY_PAD_Y)
        self.assertEqual(editor.geometry().bottom() + 1, self.window.pill.y() - 8)


if __name__ == "__main__":
    unittest.main()
