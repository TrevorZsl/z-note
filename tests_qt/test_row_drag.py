"""行拖动的动效：位置连续、空位等于落点、出帧跟随屏幕刷新率。时间全部由测试推进。"""
import unittest

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtTest import QTest

from test_editor import EditorCase, app, line

from znote import motion, platform
from znote.motion import Spring


class SpringTests(unittest.TestCase):
    def test_every_refresh_rate_follows_the_same_path_without_overshoot(self):
        ends = []
        for rate in (60, 90, 144, 240):
            spring = Spring(51.0)
            for _ in range(rate // 6):
                spring.step(0, motion.GLIDE, 1 / rate, (0, 0))
                self.assertGreaterEqual(spring.x, 0)
            ends.append(spring.x)
        self.assertLess(max(ends) - min(ends), .01)

    def test_timer_follows_the_refresh_rate(self):
        self.assertEqual([motion.frame_interval(rate) for rate in (60, 90, 144, 240, 1000)], [8, 5, 3, 2, 1])


class RowDragMotionTests(EditorCase):
    ROWS = [line("text", f"第{i}行") for i in range(6)]

    def begin(self, lines=None, row=1, **extra):
        editor = self.open(lines or self.ROWS, **extra)
        self.drag_ = editor.columns.row_drag
        self.x = editor.width() - 31
        self.press(row)
        return editor

    def press(self, row):
        self.start = self.row_y(row)
        self.mouse(QEvent.Type.MouseButtonPress, self.x, self.start)
        if self.drag_._timer:
            self.drag_._timer.stop()

    def move(self, dy, dx=0, frames=60):
        self.mouse(QEvent.Type.MouseMove, self.x + dx, self.start + dy)
        self.run_frames(frames)

    def release(self, dy, dx=0):
        self.mouse(QEvent.Type.MouseButtonRelease, self.x + dx, self.start + dy)
        self.drag_._timer.stop()

    def run_frames(self, count):
        for _ in range(count):
            self.drag_.advance(1 / 90)

    def seen(self, editor=None):
        """每一行此刻画在哪里，含浮起的行。"""
        editor = editor or self.editor
        rows = {item["text"]: y for item, _, y, _ in self.drag_.visible_rows(editor)}
        return rows | {item["text"]: y for item, _, _, y, _ in self.drag_.floats(editor)}

    def assert_continuous(self, before, limit=1):
        after = self.seen()
        for text, y in before.items():
            self.assertLessEqual(abs(after[text] - y), limit, text)

    def height(self):
        return self.editor._rows[0].height

    def test_picking_up_moves_nothing_and_shows_the_card_at_once(self):
        editor = self.open(self.ROWS)
        tops = {f"第{i}行": editor._row_top(i) for i in range(6)}
        self.drag_, self.x = editor.columns.row_drag, editor.width() - 31
        self.press(1)
        self.assertEqual(self.seen(), tops)
        self.assertTrue(editor.columns.card.isVisible())
        self.run_frames(30)
        self.assertEqual(self.seen(), tops)

    def test_card_tracks_the_pointer_exactly(self):
        self.begin()
        self.run_frames(30)
        top = self.seen()["第1行"]
        self.move(37, frames=1)
        self.assertEqual(self.seen()["第1行"], top + 37)

    def test_neighbour_yields_past_half_a_row_and_slides(self):
        self.begin()
        half = self.height() / 2
        self.move(half - 2)
        self.assertEqual(self.drag_.held.slot, 1)
        before = self.seen()
        self.move(half + 6, frames=0)
        self.drag_.advance(0)
        self.assertEqual(self.drag_.held.slot, 2)
        self.assertEqual(self.seen()["第2行"], before["第2行"])
        self.run_frames(60)
        self.assertEqual(self.seen()["第2行"], before["第2行"] - self.height())
        self.move(half)     # 退回分界线上不会马上换回去
        self.assertEqual(self.drag_.held.slot, 2)
        self.move(half - 8)
        self.assertEqual(self.drag_.held.slot, 1)

    def test_drop_glides_from_where_it_was_seen(self):
        editor = self.begin()
        self.move(self.height() * 2 + 9)
        before = self.seen()
        self.release(self.height() * 2 + 9)
        self.assertEqual(self.texts(), ["第0行", "第2行", "第3行", "第1行", "第4行", "第5行"])
        self.assertFalse(editor.columns.card.isVisible())
        self.assert_continuous(before)
        last = self.seen()["第1行"]
        for _ in range(60):
            self.run_frames(1)
            now = self.seen()["第1行"]
            self.assertLessEqual(now, last)     # 不回弹
            last = now
        self.assertEqual(last, editor._row_top(3))
        self.assertFalse(self.drag_.busy)

    def test_escape_glides_back_from_a_scrolled_view(self):
        editor = self.begin([line("text", str(i)) for i in range(40)])
        self.move(editor.height() - self.start - 2, frames=90)
        self.assertGreater(editor.scroll, 20)
        before = self.seen()
        near = {text: y for text, y in before.items() if abs(editor._row_top(int(text)) - y) <= editor.height()}
        self.assertIn("1", near)
        QTest.keyClick(editor, Qt.Key.Key_Escape)
        self.drag_._timer.stop()
        self.assertEqual(editor.scroll, 0)
        self.assert_continuous(near)
        self.run_frames(90)
        self.assertEqual(self.texts(), [str(i) for i in range(40)])
        self.assertEqual(self.seen()["1"], editor._row_top(1))

    def test_drop_on_the_footer_lands_in_the_gap(self):
        editor = self.begin()
        dy = editor.height() + 20 - self.start      # 正文以下、便签以内
        self.move(dy)
        self.assertEqual(self.drag_.held.slot, 5)
        self.release(dy)
        self.assertEqual(self.texts()[-1], "第1行")

    def test_leaving_the_note_returns_the_gap_and_changes_nothing(self):
        self.begin()
        self.move(self.height() * 2)
        self.assertEqual(self.drag_.held.slot, 3)
        self.move(self.height() * 2, dx=80)
        self.assertEqual(self.drag_.held.slot, 1)
        self.move(self.height() * 2)
        self.assertEqual(self.drag_.held.slot, 3)
        self.move(self.height() * 2, dx=80)
        self.release(self.height() * 2, dx=80)
        self.assertEqual(self.texts(), [item["text"] for item in self.ROWS])

    def test_landing_row_can_be_caught_again(self):
        editor = self.begin()
        self.move(self.height() + 10)
        self.release(self.height() + 10)
        self.run_frames(3)
        before = self.seen()
        self.press(2)
        self.assertEqual(self.drag_.held.line["text"], "第1行")
        self.assert_continuous(before)
        self.release(0)
        self.assertEqual(self.texts()[2], "第1行")

    def test_typing_while_landing_ends_the_motion(self):
        editor = self.begin()
        self.move(self.height() + 10)
        self.release(self.height() + 10)
        self.assertTrue(self.drag_.busy)
        editor.insert_text("字")
        self.assertFalse(self.drag_.busy)
        self.assertEqual(self.seen()["第1行"], editor._row_top(2))
        editor.undo()
        editor.undo()
        self.assertEqual(self.texts(), [item["text"] for item in self.ROWS])

    def test_clicking_keys_and_input_method_show_the_caret_at_once(self):
        editor = self.begin()
        actions = (lambda: self.mouse(QEvent.Type.MouseButtonPress, 20, self.row_y(4)),
                   lambda: QTest.keyClick(editor, Qt.Key.Key_Right),
                   lambda: app.sendEvent(editor, QInputMethodEvent("pin", [])))
        for i, act in enumerate(actions):
            if i:
                self.press(1)
            self.move(self.height() + 10)
            self.release(self.height() + 10)
            self.assertTrue(self.drag_.busy)
            act()
            self.assertFalse(self.drag_.busy)
            self.mouse(QEvent.Type.MouseButtonRelease, 20, self.row_y(4))

    def test_hiding_the_note_gives_the_drag_up(self):
        editor = self.begin()
        self.move(self.height() * 2)
        self.window.hide()
        self.assertIsNone(editor._drag)
        self.assertFalse(self.drag_.busy)
        self.assertFalse(self.drag_._timer.isActive())
        self.assertEqual(self.texts(), [item["text"] for item in self.ROWS])

    def test_wheel_scrolls_while_the_card_stays_in_hand(self):
        editor = self.begin([line("text", str(i)) for i in range(40)])
        self.move(40)
        top, slot = self.seen()["1"], self.drag_.held.slot
        editor.set_scroll(120)
        self.run_frames(1)
        self.assertEqual(self.seen()["1"], top)
        self.assertGreater(self.drag_.held.slot, slot)

    def test_cursor_is_the_four_way_arrow_for_the_whole_drag(self):
        editor = self.open(self.ROWS)
        self.mouse(QEvent.Type.MouseButtonPress, editor.width() - 52, self.row_y(1))
        self.assertIsNotNone(editor._drag)
        self.assertEqual(editor._cursor_shape, Qt.CursorShape.SizeAllCursor)

    def test_without_system_animations_everything_is_immediate(self):
        platform.animations_enabled = lambda: False
        self.addCleanup(setattr, platform, "animations_enabled", lambda: True)
        editor = self.begin()
        self.assertEqual(self.drag_.held.lift.x, 1)
        self.move(self.height(), frames=1)
        self.assertEqual(self.seen()["第2行"], editor._row_top(1))
        self.release(self.height())
        self.assertFalse(self.drag_.busy)
        self.assertEqual(self.texts()[2], "第1行")

    def test_only_one_gap_across_two_columns(self):
        self.open(self.ROWS, w=620, twoColumn=True, lines2=[line("todo", "右一"), line("text", "右二")])
        left, right = self.window.editors
        self.editor, self.drag_, self.x = left, left.columns.row_drag, left.width() - 31
        self.press(1)
        point = left.mapFromGlobal(right.mapToGlobal(QPointF(100, self.start)))
        self.mouse(QEvent.Type.MouseMove, point.x(), point.y())
        self.run_frames(60)
        self.assertIs(self.drag_.held.destination, right)
        self.assertEqual(self.seen(left)["第2行"], left._row_top(1))    # 原栏合拢
        self.assertEqual(self.seen(right)["右二"], right._row_top(1) + left._rows[1].height)
        self.mouse(QEvent.Type.MouseMove, left.width() + 2, self.start)   # 两栏中间归近的一栏
        self.run_frames(60)
        self.assertIs(self.drag_.held.destination, left)
        self.assertEqual(self.drag_.held.slot, 1)

    def test_full_column_can_scroll_to_the_gap_at_its_end(self):
        self.open(self.ROWS, w=620, twoColumn=True, lines2=[line("text", f"右{i}") for i in range(30)])
        left, right = self.window.editors
        self.editor, self.drag_, self.x = left, left.columns.row_drag, left.width() - 31
        self.press(1)
        full = right.content_height
        point = left.mapFromGlobal(right.mapToGlobal(QPointF(100, right.height() - 1)))
        self.mouse(QEvent.Type.MouseMove, point.x(), point.y())
        self.run_frames(900)
        self.assertEqual(self.drag_.held.slot, 30)
        self.assertEqual(right.scroll, full + left._rows[1].height - right.height())
        QTest.keyClick(left, Qt.Key.Key_Escape)
        self.assertEqual((right.scroll, right.content_height), (0, full))


if __name__ == "__main__":
    unittest.main()
