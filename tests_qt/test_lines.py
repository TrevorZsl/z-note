"""行数据操作的回归测试，不依赖界面。"""
import unittest

from znote import lines as ops


def text(value, **extra):
    return {"type": "text", "text": value, "checked": False, **extra}


def todo(value, checked=False, **extra):
    return {"type": "todo", "text": value, "checked": checked, **extra}


class EnterAndBackspaceTests(unittest.TestCase):
    def test_enter_splits_todo_at_cursor(self):
        lines = [todo("前后", True)]
        self.assertEqual(ops.enter(lines, (0, 1)), (1, 0))
        self.assertEqual(lines, [todo("前", True), todo("后")])

    def test_enter_at_todo_start_keeps_completion(self):
        lines = [todo("完成", True)]
        self.assertEqual(ops.enter(lines, (0, 0)), (1, 0))
        self.assertEqual(lines, [todo(""), todo("完成", True)])

    def test_backspace_removes_empty_first_row(self):
        lines = [todo(""), todo("二", True)]
        self.assertEqual(ops.backspace_at_start(lines, 0), ((0, 0), (0, 0, 0)))
        self.assertEqual(lines, [todo("二", True)])

    def test_backspace_at_nonempty_first_todo_converts_it_to_text(self):
        lines = [todo("一", True), todo("二")]
        self.assertEqual(ops.backspace_at_start(lines, 0), ((0, 0), None))
        self.assertEqual(lines, [text("一"), todo("二")])

    def test_backspace_merge_keeps_cursor_before_current_text(self):
        lines = [text("前"), todo("后", True)]
        self.assertEqual(ops.backspace_at_start(lines, 1), ((0, 1), (0, 1, 1)))
        self.assertEqual(lines, [text("前后")])

    def test_backspace_into_empty_todo_keeps_current_completion(self):
        lines = [todo(""), todo("完成", True)]
        self.assertEqual(ops.backspace_at_start(lines, 1), ((0, 0), (0, 0, 0)))
        self.assertEqual(lines, [todo("完成", True)])


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.lines = [todo("一"), text(""), todo("三"), text("")]

    def test_trailing_row_without_highlight_is_spared(self):
        self.assertEqual(ops.trimmed_range(self.lines, (0, 0), (2, 0)), ((0, 0), (1, 0)))

    def test_head_row_selected_only_at_its_end_is_spared(self):
        self.assertEqual(ops.trimmed_range(self.lines, (0, 1), (2, 1)), ((1, 0), (2, 1)))

    def test_single_empty_row_has_nothing_to_delete(self):
        self.assertIsNone(ops.trimmed_range(self.lines, (0, 1), (2, 0)))

    def test_select_all_includes_final_empty_row(self):
        self.assertEqual(ops.whole_rows(self.lines, ((0, 0), (3, 0))), (0, 3))

    def test_final_empty_row_can_be_selected_with_its_newline(self):
        self.assertEqual(ops.drag_selection(self.lines, (2, 0), (3, 0)), ((2, 0), (4, 0)))
        self.assertEqual(ops.whole_rows(self.lines, ((2, 0), (4, 0))), (2, 3))

    def test_keyboard_selection_counts_empty_todo_but_not_empty_text(self):
        lines = [text("一"), todo(""), text("")]
        self.assertEqual(ops.key_selection(lines, (0, 0), (1, 0)), ((0, 0), (2, 0)))
        self.assertEqual(ops.key_selection(lines, (0, 0), (2, 0)), ((0, 0), (2, 0)))

    def test_highlights_mark_each_selected_empty_row(self):
        self.assertEqual(ops.highlights(self.lines, ((0, 0), (2, 1))), [(0, 0, 1), (1, 0, None), (2, 0, 1)])

    def test_cross_row_delete_keeps_head_checkbox(self):
        lines = [todo("甲乙", True), text("丙"), todo("丁戊")]
        self.assertEqual(ops.delete_range(lines, (0, 1), (2, 1)), (0, 1))
        self.assertEqual(lines, [todo("甲戊", True)])

    def test_deleting_completed_text_to_empty_unchecks(self):
        lines = [todo("完", True)]
        ops.delete_range(lines, (0, 0), (0, 1))
        self.assertEqual(lines, [todo("")])


class RowTests(unittest.TestCase):
    def test_delete_all_rows_keeps_one_todo(self):
        lines = [text("一"), todo("二", True)]
        self.assertEqual(ops.delete_rows(lines, 0, 1), ((0, 0), (0, 1, 1)))
        self.assertEqual(lines, [todo("")])

    def test_delete_rows_returns_to_upper_row_end(self):
        lines = [text("上行"), todo("二"), todo("三"), text("下")]
        self.assertEqual(ops.delete_rows(lines, 1, 2), ((0, 2), (1, 2, 0)))
        self.assertEqual(lines, [text("上行"), text("下")])

    def test_conversion_majority(self):
        lines = [todo("一", True), text("二")]
        self.assertEqual(ops.conversion_target(lines, [0, 1]), "todo")
        ops.convert_rows(lines, [0, 1], "todo")
        self.assertEqual(lines, [todo("一", True), todo("二")])
        ops.convert_rows(lines, [0, 1], "text")
        self.assertEqual(lines, [text("一"), text("二")])

    def test_conversion_excludes_row_reached_only_at_its_start(self):
        self.assertEqual(ops.conversion_rows((1, 0), ((0, 0), (1, 0))), [0])

    def test_move_row_follows_caret(self):
        lines = [text("一"), text("二"), text("三")]
        self.assertEqual(ops.move_row(lines, 0, 2, (0, 1)), (2, 1))
        self.assertEqual([line["text"] for line in lines], ["二", "三", "一"])


class ClipboardTests(unittest.TestCase):
    def test_partial_todo_copies_as_plain_text(self):
        lines = [todo("甲乙", True), todo("丙", True)]
        plain, copied = ops.copy_range(lines, (0, 1), (1, 1))
        self.assertEqual(plain, "乙\n丙")
        self.assertEqual(copied, [text("乙"), todo("丙", True)])

    def test_structured_paste_keeps_surrounding_text(self):
        lines = [text("前后")]
        caret = ops.paste_lines(lines, (0, 1), (0, 1), [todo("一"), todo("二", True)])
        self.assertEqual(lines, [text("前"), todo("一"), todo("二后", True)])
        self.assertEqual(caret, (2, 1))

    def test_plain_multiline_paste_adds_text_rows(self):
        lines = [todo("前后", mergedColumn=1)]
        self.assertEqual(ops.insert_text(lines, (0, 1), "甲\r\n乙"), (1, 1))
        self.assertEqual(lines, [todo("前甲", mergedColumn=1), text("乙后", mergedColumn=1)])


class WordTests(unittest.TestCase):
    def test_words_stay_in_clicked_row(self):
        self.assertEqual(ops.word_at("ab  cd", 2, True), (2, 4))
        self.assertEqual(ops.word_at("ab  cd", 2, False), (0, 2))
        self.assertIsNone(ops.word_at("", 0, True))

    def test_word_movement_crosses_rows(self):
        lines = [text("ab cd"), todo("ef")]
        self.assertEqual(ops.next_word(lines, (0, 0)), (0, 3))
        self.assertEqual(ops.next_word(lines, (0, 3)), (1, 0))
        self.assertEqual(ops.previous_word(lines, (1, 0)), (0, 3))
        self.assertEqual(ops.previous_word(lines, (0, 0)), (0, 0))


if __name__ == "__main__":
    unittest.main()
