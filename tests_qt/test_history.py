"""清除记录与回收站窗口的测试。"""
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from test_app import AppCase, line, note, spin

import storage
from znote import app as application
from znote import history


def archive(key, title, at, *texts):
    return {"noteId": key, "title": title, "clearedAt": at,
            "items": [{"col": 0, "index": i, "line": line("todo", text, True)} for i, text in enumerate(texts)]}


def deleted(key, title, at, **extra):
    return note([line("text", title)], id=key, title=title, deletedAt=at, editedAt=at, **extra)


class HistoryTests(AppCase):
    def open_history(self, archives=(), recycled=()):
        self.instance = self.start(note([line("text", "a")], title="同名", editedAt="2026-01-01T08:00:00.123"))
        self.instance.data["archives"] = list(archives)
        self.instance.data["deletedNotes"] = list(recycled)
        self.instance.open_history()
        spin(.3)
        return self.instance.history_window

    def setUp(self):
        super().setUp()
        self.archives = [archive("test", "旧名", "2026-01-02T00:00:00", "一"),
                         archive("gone", "同名", "2026-01-03T00:00:00", "二"),
                         archive("test", "旧名", "2026-01-04T00:00:00", "三"),
                         archive("solo", "", "2026-01-01T00:00:00", "四")]
        self.recycled = [deleted("x", "甲", "2026-01-02T00:00:00"),
                         deleted("y", "乙", "2026-01-03T00:00:00", twoColumn=True, lines2=[line("todo", "右")])]

    def confirm(self, answer=0):
        return patch.object(history.MessageBox, "ask", return_value=answer)

    def test_groups_by_note_newest_first_with_edit_time_under_every_title(self):
        window = self.open_history(self.archives)
        self.assertEqual(list(window.rows), ["test", "gone", "solo"])
        self.assertEqual([window.rows[key].name for key in window.rows], ["同名", "同名", "无标题"])
        self.assertEqual(window.rows["test"].detail, "2026-01-01 08:00:00")
        self.assertEqual(window.rows["solo"].detail, "编辑时间未知")
        for row in window.rows.values():
            (title_x, title_y, *_), (time_x, time_y, *_) = row._parts
            self.assertEqual(time_x, title_x)
            self.assertGreater(time_y, title_y)
        self.assertEqual([r["clearedAt"][:10] for r in window.groups["test"]], ["2026-01-04", "2026-01-02"])

    def test_delete_one_group_keeps_same_named_note_and_others(self):
        window = self.open_history(self.archives, self.recycled)
        window.choose("test")
        with self.confirm(1):
            window._delete_one("test")
        self.assertEqual(len(window.rows), 3)
        with self.confirm() as ask:
            QTest.mouseClick(window.right.view.content._buttons[0], Qt.MouseButton.LeftButton)
        self.assertTrue(ask.call_args.kwargs["permanent"])
        self.assertIsNone(window.selected)
        saved = self.saved()
        self.assertEqual([r["noteId"] for r in saved["archives"]], ["gone", "solo"])
        self.assertEqual((len(saved["notes"]), len(saved["deletedNotes"])), (1, 2))

    def test_batch_is_limited_to_the_current_tab(self):
        window = self.open_history(self.archives, self.recycled)
        window.toggle_batch()
        window.toggle_all()
        window.switch("deletedNotes")
        self.assertEqual((window.batch, window.checked), (False, set()))
        window.toggle_batch()
        row = window.rows["x"]
        QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=QPoint(15, row.height() // 2))
        self.assertEqual((window.checked, window.selected), ({"x"}, None))
        self.assertTrue(window.delete_button.isVisible())
        QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=QPoint(80, row.height() // 2))
        self.assertEqual(window.selected, "x")
        with self.confirm():
            window._delete_checked()
        self.assertEqual([n["id"] for n in self.saved()["deletedNotes"]], ["y"])
        self.assertEqual(len(self.saved()["archives"]), 4)

    def test_restore_returns_the_whole_note(self):
        window = self.open_history(recycled=self.recycled)
        window.switch("deletedNotes")
        window.choose("y")
        QTest.mouseClick(window.right.view.content._buttons[0], Qt.MouseButton.LeftButton)
        spin(.3)
        restored = self.instance.notes["y"]
        self.assertTrue(restored.isVisible())
        self.assertEqual(restored.note["lines2"], [line("todo", "右")])
        self.assertNotIn("deletedAt", self.saved()["notes"][1])
        self.assertEqual(list(window.rows), ["x"])

    def test_failed_save_changes_nothing(self):
        window = self.open_history(self.archives, self.recycled)
        window.switch("deletedNotes")
        with patch.object(storage, "save_data", side_effect=OSError("满")), self.confirm(), \
                patch.object(application.MessageBox, "ask"):
            self.instance.recover_note("x")
            window._delete_one("y")
        self.assertEqual(set(window.rows), {"x", "y"})
        self.assertNotIn("x", self.instance.notes)

    def test_window_refreshes_while_open_and_after_reopening(self):
        window = self.open_history()
        self.assertFalse(window.batch_button.isEnabled())
        self.instance.remove_note(self.instance.notes["test"])
        window.switch("deletedNotes")
        self.assertEqual(list(window.rows), ["test"])
        window.choose("test")
        QTest.keyClick(window, Qt.Key.Key_Escape)
        spin(.3)
        self.assertFalse(window.isVisible())
        self.assertEqual(window.selected, "test")
        self.instance.open_history()
        self.assertIs(self.instance.history_window, window)
        window.close_button.clicked()
        self.assertIsNone(window.selected)

    def test_long_list_scrolls_and_long_preview_draws(self):
        many = [deleted(str(i), f"便签{i}", f"2026-01-01T00:{i:02}:00") for i in range(40)]
        many[0]["lines"] = [line("todo", "很长的内容" * 30, True), line("text", ""), line("todo", "")] * 10
        window = self.open_history(recycled=many)
        window.switch("deletedNotes")
        view = window.left.view
        self.assertTrue(view.overflowing)
        view.set_scroll(10 ** 6)
        self.assertEqual(view.scroll, view.content_height - view.height())
        window.choose("0")
        self.assertTrue(window.right.view.overflowing)
        self.assertFalse(window.grab().isNull())

    def test_toolbar_stays_inside_at_every_scale(self):
        for dpi in (96, 192, 288):
            window = self.open_history(recycled=self.recycled)
            self.instance.data["settings"]["uiDpi"] = dpi
            self.instance.set_font_size(11)
            window.refont()
            window.switch("deletedNotes")
            window.toggle_batch()
            window.toggle_all()
            widgets = [w for w in (*window.tabs.values(), window.count, window.select_all_button,
                                   window.delete_button, window.batch_button)]
            for i, widget in enumerate(widgets):
                self.assertTrue(window.rect().contains(widget.geometry()), dpi)
                for other in widgets[i + 1:]:
                    self.assertFalse(widget.geometry().intersects(other.geometry()), dpi)
            self.stop()


if __name__ == "__main__":
    unittest.main()
