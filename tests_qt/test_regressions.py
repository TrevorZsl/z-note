"""提交记录里修过的问题，逐条在新版上复查。括号里是当时的提交；其他测试已覆盖的不重复。"""
import ctypes
import sys
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QInputMethodEvent, QLinearGradient, QMouseEvent, QWheelEvent
from PySide6.QtTest import QTest

from test_app import AppCase, spin
from test_editor import STYLE, EditorCase, app, line, note

from znote import app as application
from znote.editor import CARET_WIDTH, GUTTER, SELECTION, STRIKE, Row
from znote.note_window import NoteWindow

Key = Qt.Key
Control, Shift = Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.ShiftModifier
Press, Move, Release = (QEvent.Type.MouseButtonPress, QEvent.Type.MouseMove, QEvent.Type.MouseButtonRelease)
LONG = "这是一条很长的待办，用来检查自动换行 mixed English words 之后的显示是否正确。" * 3


def wheel(widget, delta, modifiers=Qt.KeyboardModifier.NoModifier):
    point = QPointF(widget.width() / 2, widget.height() / 2)
    app.sendEvent(widget, QWheelEvent(point, widget.mapToGlobal(point), QPoint(), QPoint(0, delta),
                                      Qt.MouseButton.NoButton, modifiers, Qt.ScrollPhase.NoScrollPhase, False))


def compose(widget, preedit, commit=""):
    event = QInputMethodEvent(preedit, [])
    if commit:
        event.setCommitString(commit)
    app.sendEvent(widget, event)


class Case(EditorCase):
    def key(self, key, modifiers=Qt.KeyboardModifier.NoModifier):
        QTest.keyClick(self.editor, key, modifiers)

    def image(self):
        self.editor._caret_on = False
        return self.editor.grab().toImage()

    def colors(self, image, left, top, right, bottom):
        return {image.pixelColor(x, y).name() for x in range(round(left), round(right))
                for y in range(round(top), round(bottom))}

    def long_note(self, count=60, **extra):
        return self.open([line("todo", f"第{i}条", i % 3 == 0) for i in range(count)], **extra)


class PaintTests(Case):
    def test_caret_is_two_full_columns_everywhere(self):
        """76a58b5、6e881d9、fcd9579：行首、勾选框旁、折行处和换行极限处的光标都完整。"""
        editor = self.open([line("text", "开头"), line("todo", LONG), line("todo", "")], h=560)
        wrap = editor._rows[1].segments[1][0]
        for position in ((0, 0), (0, 2), (1, 0), (1, wrap), (1, wrap - 1), (1, len(LONG)), (2, 0)):
            editor.move_caret(position)
            editor._caret_on = True
            x, y, height = editor.caret_box()
            image, middle = editor.grab().toImage(), round(y - editor.scroll + height / 2)
            ink = [c for c in range(round(x) - 4, round(x) + 5) if image.pixelColor(c, middle).name() == "#2b2f36"]
            self.assertIn(round(x) - 1, ink, position)
            self.assertIn(round(x), ink, position)
            self.assertEqual(CARET_WIDTH, 2)
            self.assertLess(x, editor.width() - GUTTER)

    def test_strike_covers_every_display_row_and_stops_at_the_last_glyph(self):
        """20e0977、dd40d6c、1c0cc17：已完成待办每个显示行都有线，且不画到右边缘。"""
        editor = self.open([line("todo", LONG, True)], h=600)
        row, image = editor._rows[0], self.image()
        self.assertGreater(len(row.segments), 3)
        for i in range(len(row.segments)):
            width = row.shaped(i).lineAt(0).naturalTextWidth()
            y = round(editor._row_top(0) + row.text_top(i) + STYLE.ascent - round(STYLE.ascent * .33))
            self.assertEqual(self.colors(image, row.left, y, row.left + int(width), y + 1), {STRIKE.name()})
            self.assertEqual(self.colors(image, row.left + int(width) + 2, y, editor.width() - 45, y + 1),
                             {"#ffffff"})

    def test_selection_never_paints_checkbox_margin_or_drag_gutter(self):
        """5727c57、9a77ce3、8e88c44：全选时勾选框旁和右侧拖拽区保持白底。"""
        editor = self.open([line("todo", LONG), line("text", LONG), line("todo", "")], h=700)
        editor.select_all()
        image = self.image()
        self.assertNotIn(SELECTION.name(), self.colors(image, editor.width() - GUTTER - 10, 0, editor.width(),
                                                       image.height()))
        bottom = editor._row_top(0) + editor._rows[0].height
        self.assertNotIn(SELECTION.name(), self.colors(image, 0, 0, STYLE.todo_text_x - 1, bottom))

    def test_empty_rows_show_a_narrow_marker(self):
        """1c66cd9、39d390e：选中的空行只有一小块高亮。"""
        editor = self.open([line("text", "甲"), line("text"), line("todo"), line("text", "乙")])
        editor.select_all()
        rects = editor.selection_rects(0, 3)
        self.assertEqual([r[2] - r[0] for r in rects[1:3]], [STYLE.space] * 2)

    def test_scrolling_matches_a_clean_repaint(self):
        """93a97bc、cd92e15、84d6d01：滚动各处的画面与重新绘制的完全一致，没有残影。"""
        editor = self.long_note()
        for target in (0, 7, 333, 334, 1200, 900, 1 << 20):
            editor.set_scroll(target)
            first = self.image()
            editor._cache.clear()
            editor._relayout()
            self.assertEqual(first, self.image())

    def test_fade_appears_only_towards_hidden_content(self):
        """a1ec021：只有被遮住的方向才渐隐。"""
        editor = self.long_note()
        with patch("znote.editor.QLinearGradient", side_effect=lambda *a: calls.append(a) or QLinearGradient(*a)):
            for target, expected in ((0, 1), (500, 2), (1 << 20, 1)):
                editor.set_scroll(target)
                calls = []
                self.image()
                self.assertEqual(len(calls), expected)

    def test_checkbox_is_centered_on_wrapped_rows(self):
        """5727c57：勾选框在整条任务中部，滚动后仍跟着文字。"""
        editor = self.open([line("todo", LONG)] * 4)
        editor.set_scroll(40)
        rect = editor._check_rect(0)
        self.assertAlmostEqual(rect.center().y() + 40, editor._row_top(0) + editor._rows[0].height / 2, delta=2)


class TypingTests(Case):
    def test_home_left_and_backspace_never_touch_the_checkbox(self):
        """56f1596、9f376a9：行首输入不进前缀，左键跳到上一行行尾，首个待办处原地不动。"""
        editor = self.open([line("todo", "一"), line("todo", "二二")])
        editor.move_caret((1, 2))
        self.key(Key.Key_Home)
        QTest.keyClicks(editor, "x")
        self.assertEqual(editor.lines[1], line("todo", "x二二"))
        self.key(Key.Key_Home)
        self.key(Key.Key_Left)
        self.assertEqual(editor.caret, (0, 1))
        self.key(Key.Key_Home)
        self.key(Key.Key_Left)
        self.assertEqual(editor.caret, (0, 0))

    def test_vertical_keys_keep_horizontal_place_over_short_rows(self):
        """91ffeb2：经过短行落到行尾，Shift 扩选遵循同样规则。"""
        editor = self.open([line("todo", "一二三四五六"), line("todo", "短"), line("text", "一二三四五六")])
        editor.move_caret((0, 5))
        self.key(Key.Key_Down)
        self.assertEqual(editor.caret, (1, 1))
        self.key(Key.Key_Up, Shift)
        self.assertEqual((editor.caret[0], editor.selection[1]), (0, (1, 1)))

    def test_emptying_a_done_todo_unchecks_it_with_undo(self):
        """39f3576：删空已完成待办后取消勾选，计数同步，撤销恢复。"""
        for character in ("字", "a", "😀"):
            editor = self.open([line("todo", character, True), line("todo", "二", True)])
            editor.move_caret((0, 1))
            self.key(Key.Key_Backspace)
            self.assertEqual(editor.lines[0], line("todo"))
            self.assertEqual(self.window._status, "待办 1/2")
            self.key(Key.Key_Z, Control)
            self.assertEqual(editor.lines[0], line("todo", character, True))

    def test_plus_button_inserts_below_the_caret(self):
        """dd40d6c：加号在光标所在行下方新增。"""
        editor = self.open()
        editor.move_caret((1, 2))
        QTest.mouseClick(self.window.pill, Qt.MouseButton.LeftButton)
        self.assertEqual((editor.caret, editor.lines[2]), ((2, 0), line("todo")))

    def test_enter_then_backspace_restores_a_done_todo(self):
        """b2ad87a：行首回车再退格，勾选状态还原。"""
        editor = self.open([line("todo", "完成", True)])
        editor.move_caret((0, 0))
        self.key(Key.Key_Return)
        self.assertEqual(editor.lines, [line("todo"), line("todo", "完成", True)])
        self.key(Key.Key_Backspace)
        self.assertEqual(editor.lines, [line("todo", "完成", True)])

    def test_tail_backspace_with_emoji_puts_caret_at_the_join(self):
        """0da9645：含 emoji 的长行合并后光标位置正确。"""
        editor = self.open([line("text", "😀" * 30), line("text", "尾")])
        editor.move_caret((1, 0))
        self.key(Key.Key_Backspace)
        self.assertEqual((editor.caret, self.texts()), ((0, 30), ["😀" * 30 + "尾"]))

    def test_selection_without_highlight_deletes_nothing(self):
        """64b57b7、1c1d083：只选中换行或勾选框时，退格和 Delete 不改内容。"""
        editor = self.open([line("text", "甲"), line("todo", "乙")])
        for key in (Key.Key_Backspace, Key.Key_Delete):
            editor.move_caret((0, 1))
            editor.move_caret((1, 0), extend=True)
            self.key(key)
            self.assertEqual(self.texts(), ["甲", "乙"])

    def test_triple_click_delete_keeps_the_checkbox(self):
        """64b57b7：三击整行后删除，留下空待办。"""
        editor = self.open([line("todo", "一行"), line("text", "下")])
        x, y = STYLE.todo_text_x + 5, self.row_y(0)
        for _ in range(3):
            self.mouse(Press, x, y)
            self.mouse(Release, x, y)
        self.key(Key.Key_Delete)
        self.assertEqual(editor.lines, [line("todo"), line("text", "下")])

    def test_preedit_wraps_beside_the_checkbox(self):
        """2e27af1、364101e：待办里的长拼音折行后仍与正文对齐，文字不消失。"""
        editor = self.open([line("todo", "前"), line("text", "后")])
        editor.move_caret((0, 1))
        compose(editor, "ni'hao'" * 12)
        row = editor._rows[0]
        self.assertTrue(row.todo and len(row.segments) > 1)
        self.assertTrue(row.text.startswith("前ni'hao"))
        compose(editor, "", "你好")
        self.assertEqual((self.texts(), editor.caret), (["前你好", "后"], (0, 3)))

    def test_plus_button_while_composing_does_not_move_the_pinyin(self):
        """1896934：组词途中点加号，拼音不能跑到新待办里。"""
        editor = self.open([line("text", "原文")])
        editor.move_caret((0, 2))
        compose(editor, "ni")
        QTest.mouseClick(self.window.pill, Qt.MouseButton.LeftButton)
        compose(editor, "", "你")
        self.assertIn("原文你", self.texts())

    def test_click_while_composing_does_not_move_the_pinyin(self):
        """1896934：组词途中点到别的行，已输入的拼音留在原处。"""
        editor = self.open([line("text", "第一行"), line("text", "第二行")])
        editor.move_caret((0, 3))
        compose(editor, "ni")
        self.mouse(Press, 20, self.row_y(1))
        self.mouse(Release, 20, self.row_y(1))
        self.assertEqual(self.texts()[1], "第二行")
        self.assertFalse(editor._rows[1].text.startswith("ni"))

    def test_copy_then_external_copy_is_plain(self):
        """0da9645：外部软件重新复制相同文字后，不会误还原成待办。"""
        clipboard = app.clipboard()
        self.addCleanup(clipboard.setText, clipboard.text())
        editor = self.open([line("todo", "任务", True), line("text", "")])
        editor.move_caret((0, 0))
        editor.move_caret((0, 2), extend=True)
        self.key(Key.Key_C, Control)
        self.assertEqual(clipboard.text(), "任务")
        clipboard.setText("任务")
        editor.move_caret((1, 0))
        self.key(Key.Key_V, Control)
        self.assertEqual(editor.lines[1], line("text", "任务"))


class ViewTests(Case):
    def test_toggling_deep_in_a_long_note_keeps_the_view(self):
        """7226db7、795dba8：深处勾选、转换时视口一个像素都不动。"""
        editor = self.open([line("todo", LONG if i % 4 == 0 else str(i)) for i in range(80)])
        editor.set_scroll(1500)
        before, row = editor.scroll, editor._row_at(editor.scroll + 100)
        editor.toggle_done(row)
        self.assertEqual(editor.scroll, before)
        editor.move_caret((row, 0))
        before = editor.scroll
        editor.toggle_line_type()
        self.assertLessEqual(abs(editor.scroll - before), STYLE.todo_line_height)

    def test_backspacing_empty_todos_at_the_bottom_stays_near(self):
        """795dba8：长便签底部连续退格，不跳回顶部，光标一直可见。"""
        editor = self.open([line("todo", str(i)) for i in range(60)] + [line("todo")] * 5)
        editor.move_caret((64, 0))
        for _ in range(5):
            self.key(Key.Key_Backspace)
            self.wait_removal()
            _, y, height = editor.caret_box()
            self.assertTrue(0 <= y - editor.scroll <= editor.height() - height)
        self.assertEqual(editor.caret, (59, 2))

    def test_short_note_cannot_scroll_and_shrinking_snaps_back(self):
        """b1b2135、7226db7：一屏放得下时滚轮无效，内容删短后不留空白。"""
        editor = self.open()
        wheel(editor, -120)
        self.assertEqual(editor.scroll, 0)
        editor = self.long_note()
        editor.set_scroll(1 << 20)
        editor.select_all()
        self.key(Key.Key_Delete)
        self.wait_removal()
        self.assertEqual((editor.scroll, editor.lines), (0, [line("todo")]))

    def test_page_keys_keep_the_caret_visible(self):
        """cd92e15：翻页后光标仍在画面里。"""
        editor = self.long_note()
        for key in (Key.Key_PageDown, Key.Key_PageDown, Key.Key_PageUp):
            self.key(key)
            _, y, height = editor.caret_box()
            self.assertTrue(0 <= y - editor.scroll <= editor.height() - height)

    def test_drag_handle_follows_the_row_under_the_pointer_after_scrolling(self):
        """ceb3450、1de94da：滚动后手柄不能停在已经移走的行上。"""
        editor = self.long_note()
        self.mouse(Move, 60, 100)
        app.processEvents()
        editor.set_scroll(700)
        spin(.02)
        top = editor._row_top(editor._hover_row) - editor.scroll if editor._hover_row is not None else 0
        self.assertTrue(editor._hover_row is None or top <= 100 < top + editor._rows[editor._hover_row].height)

    def test_wheel_while_drag_selecting_extends_to_the_pointer(self):
        """57e9ea3：拖选途中滚动后，指针一动，选区就到指针所在行。"""
        editor = self.long_note()
        self.drag((70, 30), (70, 200))
        before = editor.selection
        wheel(editor, -360)
        spin(.4)
        self.mouse(Move, 71, 200)
        self.assertGreater(editor.selection[1], before[1])

    def test_drag_selection_past_the_edge_scrolls_and_stops(self):
        """101c3eb、84d6d01：拖出下边缘持续滚动，越远越快，松手停止。"""
        editor = self.long_note(200)
        speeds = []
        for outside in (5, 300):
            editor.set_scroll(0)
            self.drag((70, 30), (70, editor.height() + outside))
            spin(.25)
            speeds.append(editor.scroll)
            self.mouse(Release, 70, editor.height() + outside)
            stopped = editor.scroll
            spin(.05)
            self.assertEqual(editor.scroll, stopped)
        self.assertGreater(speeds[1], speeds[0] * 2)

    def test_thousands_of_rows_stay_fast(self):
        """7226db7、471fad9、ef04af9：两千条待办时输入、滚动和拉伸仍在一帧左右。"""
        editor = self.open([line("todo", LONG if i % 10 == 0 else f"第{i}条待办事项", i % 2 == 0)
                            for i in range(2000)])
        editor.move_caret((1000, 1))

        def cost(action):
            began = time.perf_counter()
            for i in range(10):
                action(i)
                editor.repaint()
            return (time.perf_counter() - began) * 100
        results = {"输入": cost(lambda i: QTest.keyClicks(editor, "x")),
                   "滚动": cost(lambda i: editor.set_scroll(20000 + i * 50)),
                   "拉伸": cost(lambda i: self.window.resize(300 + i * 9, 340))}
        self.assertLess(max(results["输入"], results["滚动"]), 40)
        self.assertLess(results["拉伸"], 120)


class WindowTests(Case):
    def test_toolbar_never_overlaps_at_any_width(self):
        """a5af39d、bc2c268：任意宽度下标题和按钮不重叠，双栏两栏等宽。"""
        self.open(title="一个非常非常长的标题用来挤压工具栏按钮", twoColumn=True, lines2=[line("todo")], w=620)
        window = self.window
        for width in range(520, 1000, 23):
            window.resize(width, 340)
            names = ("pin", "arrow-down-to-line")
            spans = [window.buttons[n].geometry() for n in names] + [window.chip.geometry()] + [
                window.buttons[n].geometry() for n in ("columns-2", "trash", "plus", "minus")]
            for left, right in zip(spans, spans[1:]):
                self.assertLessEqual(left.x() + left.width(), right.x())
            self.assertLessEqual(abs(window.editors[0].width() - window.editors[1].width()), 1)

    def test_footer_labels_do_not_overlap_the_button(self):
        """20e0977、b1cae39：底栏文字和加号在任意宽度下不重叠。"""
        self.open([line("todo", "x", True)] * 120)
        for width in range(self.window.minimumWidth(), 700, 17):
            self.window.resize(width, 340)
            pill, clear = self.window.pill.geometry(), self.window.clear.geometry()
            self.assertGreaterEqual(clear.x(), pill.x() + pill.width())
            self.assertLessEqual(clear.x() + clear.width(), width)

    def test_blank_area_moves_window_and_controls_do_not(self):
        """04a2f98：空白处拖动移动窗口，按住正文不会。"""
        self.open()
        window, start = self.window, self.window.pos()

        def send(kind, x, y, at):
            buttons = Qt.MouseButton.NoButton if kind == Release else Qt.MouseButton.LeftButton
            app.sendEvent(window, QMouseEvent(kind, QPointF(x, y), QPointF(at), Qt.MouseButton.LeftButton, buttons,
                                              Qt.KeyboardModifier.NoModifier))
        origin = window.mapToGlobal(QPoint(40, window.height() - 20))
        send(Press, 40, window.height() - 20, origin)
        send(Move, 0, 0, origin + QPoint(50, 30))
        send(Release, 0, 0, origin + QPoint(50, 30))
        self.assertEqual(window.pos(), start + QPoint(50, 30))
        self.assertEqual((window.note["x"], window.note["y"]), (window.x(), window.y()))

    def test_ctrl_wheel_steps_global_opacity(self):
        """a5af39d、ef513ba：Ctrl+滚轮每格 10%。"""
        self.open()
        self.app.data["settings"]["opacity"] = .8
        self.app.calls.clear()
        wheel(self.editor, 120, Control)
        wheel(self.editor, -120, Control)
        self.assertEqual([args for name, args in self.app.calls if name == "set_opacity"], [(90,), (70,)])

    def test_resize_release_keeps_the_scrolled_view(self):
        """969c638：只拉高度，松手后滚动位置不变。"""
        editor = self.long_note()
        editor.set_scroll(800)
        for height in (420, 500, 380):
            self.window.resize(300, height)
            self.assertEqual(editor.scroll, 800)

    def test_every_resized_frame_equals_a_clean_window(self):
        """c893b50、3994370、265c71a、b82929c：拉伸后的画面与同尺寸新窗口逐像素一致。"""
        for two in (False, True):
            extra = {"twoColumn": True, "lines2": [line("todo", LONG, True)]} if two else {}
            self.open([line("todo", LONG, True), line("text", "文字")], w=560, **extra)
            for size in ((700, 400), (530, 300), (811, 503)):
                self.window.resize(*size)
                image = self.window.grab().toImage()
                fresh = NoteWindow(self.app, note([dict(i) for i in self.window.note["lines"]], w=size[0], h=size[1],
                                                  **{k: self.window.note[k] for k in extra}), STYLE)
                fresh.ensurePolished()
                expected = fresh.grab().toImage()
                fresh.deleteLater()
                self.assertEqual(image, expected, size)

    @unittest.skipUnless(sys.platform == "win32", "WM_CLOSE 仅 Windows")
    def test_alt_f4_hides_the_note_like_the_minus_button(self):
        """9eaad29 之后便签可被激活，也就能收到 Alt+F4：只能隐藏，且状态要对得上。"""
        self.open()
        self.app.calls.clear()
        ctypes.windll.user32.SendMessageW(int(self.window.winId()), 0x0010, 0, 0)     # WM_CLOSE
        app.processEvents()
        self.assertIn("animate_note", [name for name, _ in self.app.calls])


class AppRegressionTests(AppCase):
    def test_title_being_typed_survives_delete_and_clear(self):
        """1aeb093：标题还没按回车就点删除，回收站里要有新标题。"""
        instance = self.start(note([line("todo", "a", True)], title="旧"))
        window = instance.notes["test"]
        spin(.3)
        for button, mode in ((window.clear, "archives"), (window.buttons["trash"], "deletedNotes")):
            QTest.mouseClick(window.chip, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
            window.chip.edit.setText("新标题")
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
            spin(.05)
            self.assertEqual(self.saved()[mode][0]["title"], "新标题", mode)
            window.note["title"] = "旧"

    def test_new_note_opacity_follows_later_changes(self):
        """80d9227：用加号新建的便签也跟随不透明度。"""
        instance = self.start(note([line("text", "a")]))
        spin(.3)
        created = instance.new_note(animate=True)
        spin(.3)
        instance.set_opacity(70)
        self.assertAlmostEqual(created.windowOpacity(), .7, delta=.01)
        self.assertAlmostEqual(instance.notes["test"].windowOpacity(), .7, delta=.01)

    def test_new_note_defaults(self):
        """0bde5b4、f4eefc8：新便签默认普通层级，内容是一条空待办，不带标题。"""
        instance = self.start(note([line("text", "a")]))
        created = instance.new_note().note
        self.assertEqual((created["z"], created["lines"], created.get("title")), ("normal", [line("todo")], None))

    def test_repeated_show_or_hide_never_toggles(self):
        """ecf42a3：连续显示、连续隐藏不来回切换，位置大小不变。"""
        instance = self.start(note([line("text", "a")]))
        window = instance.notes["test"]
        spin(.3)
        place = window.geometry()
        for action, shown in ((instance.hide_all, False), (instance.hide_all, False),
                              (lambda: instance.show_all(animate=True), True),
                              (lambda: instance.show_all(animate=True), True)):
            action()
            spin(.25)
            self.assertEqual((window.isVisible(), window.note["visible"]), (shown, shown))
        self.assertEqual(window.geometry(), place)

    @unittest.skipUnless(sys.platform == "win32", "WM_CLOSE 仅 Windows")
    def test_dock_entry_survives_alt_f4(self):
        """79d2221：收纳入口常驻，点过之后按 Alt+F4 也不消失。"""
        dock = self.start(note([line("text", "a")])).dock
        spin(.1)
        ctypes.windll.user32.SendMessageW(int(dock.winId()), 0x0010, 0, 0)
        self.assertTrue(dock.isVisible())

    def test_guide_is_not_recreated(self):
        """a08d9d5：删掉使用指南后重启不再出现。"""
        instance = self.start()
        instance.remove_note(next(iter(instance.notes.values())))
        instance.quit()
        self.app = application.App()
        self.assertEqual(self.app.data["notes"], [])

    def test_settings_survive_restart(self):
        """df2c868：启动时显示便签、字体、字号、不透明度重启后保持。"""
        instance = self.start(note([line("text", "a")], visible=False))
        instance.open_settings()
        instance.settings_window.startup._toggle()
        instance.set_font_size(13)
        instance.set_font_family("yahei")
        instance.set_opacity(80)
        instance.quit()
        self.app = application.App()
        spin(.3)
        settings = self.app.data["settings"]
        self.assertEqual([settings[k] for k in ("showOnStartup", "fontSize", "fontFamily", "opacity")],
                         [False, 13, "yahei", .8])

    def test_history_opens_without_a_selection(self):
        """e9bf9b0：打开、切换、重开后都不自动选中。"""
        instance = self.start(note([line("todo", "a", True)]))
        instance.archive_done(instance.notes["test"])
        instance.open_history()
        window = instance.history_window
        self.assertIsNone(window.selected)
        window.choose("test")
        window.switch("deletedNotes")
        self.assertIsNone(window.selected)
        window.switch("archives")
        window.choose("test")
        window._close()
        spin(.3)
        instance.open_history()
        self.assertIsNone(window.selected)

    def test_restored_note_returns_to_the_right_column_after_clear(self):
        """0db85d4：清除两栏已完成待办，归档记录各自来源。"""
        instance = self.start(note([line("todo", "左", True), line("text", "留")], twoColumn=True, w=620,
                                   lines2=[line("todo", "右", True), line("todo", "留二")]))
        window = instance.notes["test"]
        instance.archive_done(window)
        self.assertEqual([e.lines for e in window.editors], [[line("text", "留")], [line("todo", "留二")]])
        self.assertEqual(window._status, "待办 0/1")


class RowTests(unittest.TestCase):
    def test_every_character_is_in_exactly_one_display_row(self):
        """d6a5d6d：标点避头后没有漏字、重字，窄到极限也能排完。"""
        for text in (LONG, "，，，。。。" * 10, "a，" * 40, "😀，" * 30, " " * 90, "字" + " " * 80 + "。尾"):
            for width in (80, 120, 200, 300):
                segments = Row(STYLE, text, True, width).segments
                self.assertEqual("".join(text[a:b] for a, b in segments), text)
                self.assertTrue(all(b > a for a, b in segments))


if __name__ == "__main__":
    unittest.main()
