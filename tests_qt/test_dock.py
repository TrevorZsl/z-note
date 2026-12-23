"""右侧收纳栏的测试。时间由测试推进，不依赖电脑快慢。"""
import ctypes
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QEnterEvent, QGuiApplication, QMouseEvent

from test_app import AppCase, spin
from test_editor import app, line, note

from znote import dock as dock_module, platform
from znote.popups import ContextMenu, Tooltip

Left, NoButton = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
Type = QEvent.Type


def titled(*titles, **extra):
    return [note([line("text", "")], id=str(i), title=title, **extra) for i, title in enumerate(titles)]


class DockTests(AppCase):
    def open(self, *notes, **settings):
        self.start(*(notes or titled("一", "二", "三")), settings=settings)
        clock = patch.object(dock_module, "time", SimpleNamespace(perf_counter=lambda: self.now))
        self.now = 100.0
        clock.start()
        self.addCleanup(clock.stop)
        spin(.02)
        return self.app.dock

    def advance(self, seconds):
        self.now += seconds
        dock = self.app.dock
        if dock.animating:
            dock._transition_frame()
        if dock.scrolling:
            dock._scroll_frame()
        for mark in dock.bookmarks.values():
            if mark._hover.isActive():
                mark._hover_frame()
        app.processEvents()     # 批量移动后，Qt 在下一轮事件里更新坐标

    def mouse(self, window, kind, point, button=Left):
        """point 为屏幕坐标。"""
        point = QPointF(point)
        app.sendEvent(window, QMouseEvent(kind, window.mapFromGlobal(point), point, button,
                                          NoButton if kind == Type.MouseButtonRelease else button,
                                          Qt.KeyboardModifier.NoModifier))

    def enter(self, window, point=None):
        point = QPointF(window.mapToGlobal(QPoint(30, 15)) if point is None else point)
        local = window.mapFromGlobal(point)
        app.sendEvent(window, QEnterEvent(local, local, point))

    def leave(self, window):
        app.sendEvent(window, QEvent(Type.Leave))

    def click(self, window):
        point = window.mapToGlobal(QPoint(30, 15))
        self.mouse(window, Type.MouseButtonPress, point)
        self.mouse(window, Type.MouseButtonRelease, point)

    def expand(self):
        self.click(self.app.dock)
        self.advance(.3)

    def order(self):
        marks = self.app.dock.bookmarks
        return sorted(marks, key=lambda key: marks[key].y_position)

    # ---- 展开与收起 ----
    def test_entry_toggles_bookmarks_without_touching_notes(self):
        dock = self.open(*titled("一", "二"), note([line("text", "")], id="9", title="藏", visible=False),
                         showOnStartup=False)
        self.assertTrue(dock.isVisible())
        self.assertFalse(dock.bookmarks)
        self.expand()
        self.assertEqual(self.order(), ["0", "1", "9"])
        self.assertEqual([dock.bookmarks[k].note_visible for k in ("0", "9")], [True, False])
        before = [dict(n) for n in self.app.data["notes"]]
        self.expand()
        self.assertFalse(dock.bookmarks)
        self.assertEqual(self.app.data["notes"], before)

    def test_animation_follows_the_curves_and_reverses_in_place(self):
        dock = self.open()
        entry = dock.y_position
        target0 = entry + dock.bar_height + dock.ENTRY_GAP
        target2 = target0 + 2 * dock._row_step
        self.click(dock)
        mark0, mark2 = dock.bookmarks["0"], dock.bookmarks["2"]
        self.assertEqual((mark0.y_position, mark0.slide_offset, mark0.windowOpacity()),
                         (target0, mark0.visible_width, 0))
        self.assertEqual((mark2.y_position, mark2.slide_offset, mark2.windowOpacity()),
                         (target2, mark2.visible_width, 0))
        self.advance(.09)
        self.assertEqual((mark0.y_position, mark2.y_position), (target0, target2))
        self.assertLess(mark0.slide_offset, mark2.slide_offset)
        self.assertGreater(dock._expand_progress, 0)
        self.assertLess(dock._expand_progress, 1)
        mid_progress, mid_slide0 = dock._expand_progress, mark0.slide_offset
        self.click(dock)
        self.assertEqual((dock._expand_progress, mark0.slide_offset), (mid_progress, mid_slide0))
        self.advance(.04)
        self.assertLess(dock._expand_progress, mid_progress)
        self.assertEqual((mark0.y_position, mark2.y_position), (target0, target2))
        self.assertGreater(mark2.slide_offset, mark0.slide_offset)
        self.click(dock)
        self.assertIs(dock.bookmarks["0"], mark0)
        self.advance(.3)
        self.assertEqual((mark0.y_position, mark0.slide_offset, mark0.windowOpacity(), dock._expand_progress),
                         (target0, 0, 1, 1.0))

    def screens(self, *others):
        """替换屏幕列表：主屏加上给定位置的其他屏幕。"""
        rects = [QGuiApplication.primaryScreen().geometry(), *others]
        return patch.object(dock_module.QGuiApplication, "screens",
                            return_value=[SimpleNamespace(geometry=lambda rect=rect: rect) for rect in rects])

    def test_sliding_only_moves_windows_without_resizing(self):
        edge = QGuiApplication.primaryScreen().geometry().width()
        dock = self.open()
        # 上方的屏幕即使比主屏宽，也不算在右侧。
        for others in ((), (QRect(400, -1080, edge, 1080),)):
            with self.screens(*others):
                for _ in range(2):      # 展开中途，再收起中途
                    self.click(dock)
                    self.advance(.09)
                    mark = dock.bookmarks["1"]
                    self.assertTrue(0 < mark.slide_offset < mark.visible_width)
                    self.assertEqual(mark.x(), edge - mark.visible_width + mark.slide_offset)
                    self.assertEqual(mark.width(), mark.visible_width + dock_module.OVERHANG)
                    self.advance(.3)

    def test_nothing_reaches_a_screen_on_the_right(self):
        edge = QGuiApplication.primaryScreen().geometry().width()
        dock = self.open()
        with self.screens(QRect(edge, 0, 1920, 1080)):
            dock.refresh()
            self.assertEqual((dock.x(), dock.width()), (edge - dock.visible_width, dock.visible_width))
            for _ in range(2):          # 展开，再收起
                self.click(dock)
                for _ in range(12):
                    for window in (dock, dock.hide_all_button, *dock.bookmarks.values()):
                        if window.isVisible():
                            self.assertEqual(window.geometry().right(), edge - 1)
                            self.assertEqual(window.x(), edge - max(1, window.visible_width - window.slide_offset))
                    self.advance(.03)

    def test_connecting_a_screen_on_the_right_updates_the_dock(self):
        edge = QGuiApplication.primaryScreen().geometry().width()
        dock = self.open()
        self.expand()
        for others, right in (((QRect(edge, 0, 1920, 1080),), edge - 1), ((), edge + dock_module.OVERHANG - 1)):
            with self.screens(*others):
                app.screenAdded.emit(QGuiApplication.primaryScreen())
                spin(.02)
                self.assertTrue(dock.expanded)
                for window in (dock, dock.hide_all_button, *dock.bookmarks.values()):
                    self.assertEqual(window.geometry().right(), right)

    def test_group_moves_up_at_the_bottom_and_keeps_the_saved_position(self):
        dock = self.open(sideDockY=1.0)
        collapsed, bottom = dock.y_position, dock_module.work_area()[3]
        self.assertEqual(collapsed, bottom - 8 - dock.bar_height)
        self.expand()
        button = dock.hide_all_button
        self.assertEqual(button.y_position + button.bar_height, bottom - 8)
        self.expand()
        self.assertEqual(dock.y_position, collapsed)
        self.assertEqual(self.app.data["settings"]["sideDockY"], 1.0)

    def test_dragging_the_entry_saves_its_position_without_expanding(self):
        dock = self.open()
        point = dock.mapToGlobal(QPoint(30, 15))
        self.mouse(dock, Type.MouseButtonPress, point)
        self.mouse(dock, Type.MouseMove, point + QPoint(0, 60))
        self.mouse(dock, Type.MouseButtonRelease, point + QPoint(0, 60))
        place = dock.y_position
        self.assertFalse(dock.expanded)
        dock.refresh()
        self.assertAlmostEqual(dock.y_position, place, delta=1)
        self.assertGreater(self.app.data["settings"]["sideDockY"], .5)

    # ---- 书签 ----
    def test_bookmark_click_toggles_its_note_and_moves_towards_it(self):
        dock = self.open(*titled("一", "二", x=300, y=200))
        self.expand()
        window, mark = self.app.notes["0"], dock.bookmarks["0"]
        place = window.pos()
        x, y = dock.motion_offset("0", window.geometry())
        self.assertGreater(x, 0)
        self.assertLessEqual(x * x + y * y, 24 ** 2)
        self.click(mark)
        self.assertFalse(window.note["visible"])
        self.assertEqual(self.app.motion._active[window].target, (place.x() + x, place.y() + y, 0))
        spin(.3)
        self.assertFalse(window.isVisible())
        self.assertFalse(dock.bookmarks["0"].note_visible)
        self.assertEqual(window.pos(), place)
        self.click(mark)
        spin(.3)
        self.assertEqual((window.isVisible(), window.pos(), window.windowOpacity()), (True, place, 1))

    def test_collapsed_dock_fades_notes_in_place(self):
        dock = self.open()
        self.assertEqual(dock.motion_offset("0", self.app.notes["0"].geometry()), (0, 0))

    def test_hover_extends_twelve_pixels_and_returns(self):
        dock = self.open()
        self.expand()
        mark = dock.bookmarks["0"]
        mark.set_hovered(True)
        self.advance(.05)
        self.assertEqual(mark.extension, 9)
        self.assertEqual(mark.width(), mark.base_width + 9 + dock_module.OVERHANG)
        self.advance(.06)
        self.assertEqual(mark.extension, 12)
        mark.set_hovered(False)
        self.advance(.2)
        self.assertEqual(mark.extension, 0)

    def test_labels_truncate_number_and_follow_edits(self):
        dock = self.open(note([line("text", "")], id="a"), note([line("text", "")], id="b"),
                         note([line("text", "正文第一行")], id="c"),
                         note([line("text", "")], id="d", title="很长很长的便签标题放不下"))
        self.expand()
        marks = dock.bookmarks
        self.assertEqual([marks[k].label for k in "abc"], ["便签 1", "便签 2", "正文第一行"])
        self.assertTrue(marks["d"]._text.endswith("…"))
        editor = self.app.notes["a"].editors[0]
        editor.insert_text("买菜")
        spin(.02)
        self.assertEqual(marks["a"].label, "买菜")
        self.assertEqual(marks["b"].label, "便签 2")
        editor.undo()
        spin(.02)
        self.assertEqual(marks["a"].label, "便签 1")

    def test_blank_numbers_survive_deletion_and_continue_from_the_maximum(self):
        dock = self.open(*(note([line("text", "")], id=key) for key in "abc"))
        numbers = lambda: self.app.data["settings"]["sideDockBlankNumbers"]
        self.assertEqual(numbers(), {"a": 1, "b": 2, "c": 3})
        self.app.remove_note(self.app.notes["b"])
        created = self.app.new_note()
        spin(.02)
        self.assertEqual(numbers()[created.note["id"]], 4)
        self.assertEqual(numbers()["b"], 2)
        self.assertFalse(dock.expanded)

    def test_right_click_moves_the_note_to_the_recycle_bin(self):
        dock = self.open()
        self.expand()
        mark = dock.bookmarks["1"]
        self.mouse(mark, Type.MouseButtonPress, mark.mapToGlobal(QPoint(30, 15)), Qt.MouseButton.RightButton)
        menu = app.activePopupWidget()
        self.assertIsInstance(menu, ContextMenu)
        self.assertLessEqual(menu.geometry().right(), mark.x())
        self.mouse(menu, Type.MouseButtonPress, menu.mapToGlobal(QPoint(30, menu.height() // 2)))
        spin(.05)
        self.assertEqual([n["id"] for n in self.app.data["deletedNotes"]], ["1"])
        self.assertEqual(self.order(), ["0", "2"])

    def test_right_click_again_closes_or_switches_the_menu(self):
        dock = self.open()
        self.expand()
        Right = Qt.MouseButton.RightButton
        mark, other = dock.bookmarks["1"], dock.bookmarks["2"]
        point = mark.mapToGlobal(QPoint(30, 15))
        for target in (other, mark):
            self.mouse(mark, Type.MouseButtonPress, point, Right)
            menu = app.activePopupWidget()
            self.mouse(menu, Type.MouseButtonRelease, point, Right)     # 打开菜单的那次点击松开
            self.assertTrue(menu.isVisible())
            end = target.mapToGlobal(QPoint(30, 15))
            with patch.object(dock_module.QApplication, "widgetAt", return_value=target):
                self.mouse(menu, Type.MouseButtonPress, end, Right)
                self.mouse(menu, Type.MouseButtonRelease, end, Right)
            shown = app.activePopupWidget()
            self.assertEqual(shown is not None, target is other)
            if shown:
                self.assertIsNot(shown, menu)
                shown.close()

    # ---- 排序 ----
    def drag_mark(self, mark, rows, x=0):
        start = mark.mapToGlobal(QPoint(30, 15))
        end = start + QPoint(x, rows * (mark.bar_height + self.app.dock.ROW_GAP))
        self.mouse(mark, Type.MouseButtonPress, start)
        self.mouse(mark, Type.MouseMove, end)
        return end

    def test_dragging_a_bookmark_saves_only_the_dock_order(self):
        dock = self.open()
        self.expand()
        mark = dock.bookmarks["0"]
        end = self.drag_mark(mark, 2)
        self.assertEqual(self.order(), ["1", "2", "0"])
        self.assertNotIn("sideDockOrder", [k for k, v in self.app.data["settings"].items() if v])
        self.mouse(mark, Type.MouseButtonRelease, end)
        self.assertEqual(self.app.data["settings"]["sideDockOrder"], ["1", "2", "0"])
        self.assertEqual([n["id"] for n in self.app.data["notes"]], ["0", "1", "2"])
        self.assertTrue(self.app.notes["0"].note["visible"])

    def test_dropping_outside_or_refreshing_cancels_the_sort(self):
        dock = self.open()
        self.expand()
        mark = dock.bookmarks["0"]
        end = self.drag_mark(mark, 2, x=-400)
        self.mouse(mark, Type.MouseButtonRelease, end)
        self.assertEqual(self.order(), ["0", "1", "2"])
        end = self.drag_mark(mark, 2)
        dock.refresh()
        self.mouse(mark, Type.MouseButtonRelease, end)
        self.assertEqual(self.order(), ["0", "1", "2"])
        self.assertTrue(self.app.notes["0"].note["visible"])

    # ---- 滚动 ----
    def test_scrolling_clips_at_the_edges_and_lands_on_whole_rows(self):
        dock = self.open(*titled(*"abcdefghijklmnopqrst"))
        area = dock_module.work_area()
        with patch.object(dock_module, "work_area", lambda: (*area[:3], area[1] + 500)):
            self.expand()
            capacity = dock._capacity
            self.assertLess(capacity, 15)
            button = dock.hide_all_button.y_position
            top, bottom = dock._first_row, dock._first_row + capacity * dock._row_step - dock.ROW_GAP
            dock.wheel(-120)
            self.advance(.02)
            self.assertEqual(len(dock.bookmarks), capacity + 1)
            for mark in dock.bookmarks.values():
                self.assertGreaterEqual(mark.y(), top)
                self.assertLessEqual(mark.y() + mark.height(), bottom)
            self.advance(.2)
            self.assertEqual(self.order(), [str(i) for i in range(1, capacity + 1)])
            self.assertTrue(all(mark.height() == dock.bookmark_height for mark in dock.bookmarks.values()))
            self.assertEqual(dock.hide_all_button.y_position, button)
            dock.wheel(120 * 50)
            dock.refresh()      # 滚动中刷新直接到位
            self.assertFalse(dock.scrolling)
            self.assertEqual(self.order()[0], "0")

    def test_no_more_than_fifteen_bookmarks(self):
        dock = self.open(*titled(*"abcdefghijklmnopqrst"))
        area = dock_module.work_area()
        with patch.object(dock_module, "work_area", lambda: (*area[:3], area[1] + 4000)):
            self.expand()
            self.assertEqual(len(dock.bookmarks), 15)

    # ---- 一键隐藏 ----
    def test_hide_all_button_exists_only_while_a_note_is_visible(self):
        dock = self.open()
        self.assertFalse(dock.hide_all_button.isVisible())
        self.expand()
        self.assertTrue(dock.hide_all_button.isVisible())
        places = {key: mark.y_position for key, mark in dock.bookmarks.items()}
        self.click(dock.hide_all_button)
        spin(.3)
        self.assertFalse(any(window.isVisible() for window in self.app.notes.values()))
        self.assertFalse(dock.hide_all_button.isVisible())
        self.assertEqual({key: mark.y_position for key, mark in dock.bookmarks.items()}, places)

    def test_hide_all_slides_right_only_while_dock_is_expanded(self):
        dock = self.open(*titled("一", "二", x=300, y=200))
        windows = list(self.app.notes.values())
        places = {window: window.pos() for window in windows}
        self.expand()
        self.click(dock.hide_all_button)
        for window, place in places.items():
            self.assertEqual(self.app.motion._active[window].target, (place.x() + 24, place.y(), 0))
        spin(.3)
        for window, place in places.items():
            self.assertFalse(window.isVisible())
            self.assertEqual(window.pos(), place)

        self.app.show_all()
        self.expand()   # 收起收纳栏
        self.assertFalse(dock.expanded)
        self.app.hide_all()
        for window, place in places.items():
            self.assertEqual(self.app.motion._active[window].target, (place.x(), place.y(), 0))
        spin(.3)

    def test_hide_all_offset_clamps_to_work_area(self):
        dock = self.open(*titled("一", x=300, y=200))
        self.expand()
        work = dock.screen().availableGeometry()
        near_edge = dock.app.notes["0"].geometry()
        near_edge.moveRight(work.right() - 10)
        self.assertEqual(dock.hide_all_offset(near_edge), (10, 0))
        outside = dock.app.notes["0"].geometry()
        outside.moveRight(work.right() + 5)
        self.assertEqual(dock.hide_all_offset(outside), (0, 0))

    # ---- 开关收纳 ----
    def test_disabling_raises_notes_for_a_second_then_restores_layers(self):
        dock = self.open(*titled("普通", "置底"))
        self.app.notes["1"].toggle_z("bottom")
        self.app.hide_all()
        spin(.3)
        self.expand()
        self.app.toggle_side_dock()
        spin(.05)
        self.assertFalse(dock.isVisible() or dock.bookmarks or dock.hide_all_button.isVisible())
        topmost = lambda: [platform.is_topmost(w) for w in self.app.notes.values()]
        self.assertTrue(all(window.isVisible() for window in self.app.notes.values()))
        self.assertEqual(topmost(), [True, True])
        spin(1.1)
        self.assertEqual(topmost()[0], False)
        self.assertFalse(self.app.notes["1"].temporarily_raised)
        self.assertEqual([n["z"] for n in self.app.data["notes"]], ["normal", "bottom"])
        self.app.toggle_side_dock()
        spin(.02)
        self.assertTrue(dock.isVisible())
        self.assertFalse(dock.expanded)

    def test_rapid_toggling_and_hiding_leave_no_pending_restore(self):
        dock = self.open()
        self.expand()
        self.click(dock)
        for _ in range(5):
            self.app.toggle_side_dock()
        spin(.02)
        self.assertFalse(dock.isVisible() or dock.animating)
        self.app.hide_all()
        spin(1.1)
        self.assertFalse(any(w.dock_revealing or w.isVisible() for w in self.app.notes.values()))

    def test_disabled_dock_stays_hidden_after_restart(self):
        dock = self.open(sideDock=False)
        self.assertFalse(dock.isVisible())
        self.app.notes["0"].conceal()
        spin(.02)
        self.assertFalse(dock.isVisible())

    def test_empty_dock_keeps_the_entry_and_shows_a_tip(self):
        dock = self.open(*titled("一"))
        self.expand()
        self.app.remove_note(self.app.notes["0"])
        spin(.02)
        self.assertTrue(dock.isVisible())
        self.assertFalse(dock.expanded or dock.bookmarks)
        self.click(dock)
        self.assertEqual(Tooltip._current._text, "暂无便签")
        self.assertLess(Tooltip._current.geometry().right(), dock.x())
        self.app.new_note()
        spin(.02)
        self.assertIsNone(Tooltip._current)

    def test_windows_stay_on_top_out_of_the_taskbar_and_flush_right(self):
        dock = self.open()
        self.expand()
        edge = QGuiApplication.primaryScreen().geometry().width()
        for window in (dock, *dock.bookmarks.values(), dock.hide_all_button):
            self.assertTrue(platform.is_topmost(window))
            if sys.platform == "win32":
                style = ctypes.windll.user32.GetWindowLongW(int(window.winId()), -20)
                self.assertTrue(style & 0x80 and not style & 0x40000)
            self.assertEqual(window.x() + window.visible_width, edge)

    # ---- 悬停展开与自动回收 ----
    def test_tray_menu_places_hover_expand_under_side_dock_and_saves(self):
        self.open()
        texts = [action.text() for action in self.app._menu.actions() if not action.isSeparator()]
        self.assertEqual(texts[texts.index("收纳模式") + 1], "悬停展开收纳")
        self.assertFalse(self.app._dock_hover_action.isChecked())
        self.assertFalse(self.app.data["settings"]["sideDockHoverExpand"])
        self.app._dock_hover_action.trigger()
        self.assertTrue(self.app._dock_hover_action.isChecked())
        self.assertTrue(self.app.data["settings"]["sideDockHoverExpand"])
        self.app.save_now()
        self.assertTrue(self.saved()["settings"]["sideDockHoverExpand"])

    def test_hover_expand_stays_inactive_when_disabled(self):
        dock = self.open()
        point = dock.mapToGlobal(QPoint(30, 15))
        with patch.object(dock_module.QCursor, "pos", return_value=point):
            self.enter(dock, point)
            self.assertFalse(dock._hover_open.isActive())
            dock._open_on_hover()
            self.assertFalse(dock.expanded)
        self.expand()
        with patch.object(dock_module.QCursor, "pos", return_value=QPoint(10, 10)):
            self.assertFalse(dock._hover_watch.isActive())
            dock._check_hover_leave()
            self.advance(.5)
            dock._check_hover_leave()
            self.assertTrue(dock.expanded)

    def test_hover_entry_debounces_then_expands_and_collapses_after_leaving(self):
        dock = self.open(sideDockHoverExpand=True)
        inside = dock.mapToGlobal(QPoint(30, 15))
        outside = QPoint(10, 10)
        with patch.object(dock_module.QCursor, "pos", return_value=inside):
            self.enter(dock, inside)
            self.assertTrue(dock._hover_open.isActive())
            self.assertFalse(dock.expanded)
            self.leave(dock)
            self.assertFalse(dock._hover_open.isActive())
            self.enter(dock, inside)
            dock._open_on_hover()
            self.assertTrue(dock.expanded)
            self.assertTrue(dock._hover_watch.isActive())
            self.advance(.3)
        with patch.object(dock_module.QCursor, "pos", return_value=outside):
            dock._check_hover_leave()
            self.advance(.15)
            dock._check_hover_leave()
            self.assertTrue(dock.expanded)
        with patch.object(dock_module.QCursor, "pos", return_value=inside):
            dock._check_hover_leave()
            self.assertIsNone(dock._outside_since)
        with patch.object(dock_module.QCursor, "pos", return_value=outside):
            dock._check_hover_leave()
            self.advance(.25)
            dock._check_hover_leave()
            self.assertFalse(dock.expanded)
            self.assertFalse(dock._hover_watch.isActive())
            self.advance(.3)
            self.assertFalse(dock.bookmarks)

    def test_keep_open_zone_bridges_gaps_margins_and_bottom_shift(self):
        dock = self.open(sideDockHoverExpand=True, sideDockY=1.0)
        collapsed_point = dock.mapToGlobal(QPoint(30, 15))
        with patch.object(dock_module.QCursor, "pos", return_value=collapsed_point):
            self.enter(dock, collapsed_point)
            dock._open_on_hover()
            self.assertTrue(dock.expanded)
            # 底部展开时主入口会上移，原光标位置仍在保持区内，不会误收起。
            self.assertTrue(dock._keep_open_rect().contains(collapsed_point))
            self.advance(.1)
            dock._check_hover_leave()
            self.assertIsNone(dock._outside_since)
            self.advance(.3)
        rect = dock._keep_open_rect()
        edge = QGuiApplication.primaryScreen().geometry().width()
        mark0, mark1 = dock.bookmarks["0"], dock.bookmarks["1"]
        button = dock.hide_all_button
        # 入口与书签空隙、书签间空隙、书签左缘缓冲带、窄隐藏按钮左侧空白区均在保持区内。
        for point in (
            QPoint(edge - 20, dock._bar_y + dock.bar_height + dock.ENTRY_GAP // 2),
            QPoint(edge - 20, mark0.y_position + mark0.bar_height + dock.ROW_GAP // 2),
            QPoint(edge - dock.bookmark_width - mark0.HOVER_EXTENSION - 8, mark1.y_position + 10),
            QPoint(edge - dock.bookmark_width + 4, button.y_position + button.bar_height // 2),
            QPoint(edge - 1, mark0.y_position + 10),
        ):
            self.assertTrue(rect.contains(point), point)
        for point in (
            QPoint(rect.left() - 1, mark0.y_position + 10),
            QPoint(edge - 20, rect.top() - 1),
            QPoint(edge - 20, rect.bottom() + 1),
            QPoint(edge, mark0.y_position + 10),
        ):
            self.assertFalse(rect.contains(point), point)

    def test_bookmark_click_keeps_open_until_pointer_leaves(self):
        dock = self.open(*titled("一", "二", x=300, y=200), sideDockHoverExpand=True)
        entry_point = dock.mapToGlobal(QPoint(30, 15))
        with patch.object(dock_module.QCursor, "pos", return_value=entry_point):
            self.enter(dock, entry_point)
            dock._open_on_hover()
            self.advance(.3)
        mark = dock.bookmarks["0"]
        mark_point = mark.mapToGlobal(QPoint(30, 15))
        with patch.object(dock_module.QCursor, "pos", return_value=mark_point):
            self.click(mark)
            self.assertFalse(self.app.notes["0"].note["visible"])
            dock._check_hover_leave()
            self.advance(.3)
            dock._check_hover_leave()
            self.assertTrue(dock.expanded)
        with patch.object(dock_module.QCursor, "pos", return_value=QPoint(350, 250)):
            dock._check_hover_leave()
            self.advance(.25)
            dock._check_hover_leave()
            self.assertFalse(dock.expanded)

    def test_reentering_during_close_animation_reverses_open(self):
        dock = self.open(sideDockHoverExpand=True)
        entry_point = dock.mapToGlobal(QPoint(30, 15))
        with patch.object(dock_module.QCursor, "pos", return_value=entry_point):
            self.enter(dock, entry_point)
            dock._open_on_hover()
            self.advance(.3)
        with patch.object(dock_module.QCursor, "pos", return_value=QPoint(10, 10)):
            dock._check_hover_leave()
            self.advance(.25)
            dock._check_hover_leave()
            self.assertFalse(dock.expanded)
            self.assertTrue(dock.animating)
            self.advance(.08)
        mark = dock.bookmarks["0"]
        mark_point = mark.mapToGlobal(QPoint(30, 15))
        with patch.object(dock_module.QCursor, "pos", return_value=mark_point):
            self.enter(mark, mark_point)
            self.assertTrue(dock.expanded)
            self.assertTrue(dock._hover_watch.isActive())

    def test_hover_collapse_waits_for_menu_sorting_and_scrolling(self):
        dock = self.open(*titled(*"abcdefghijklmnopqrst"), sideDockHoverExpand=True)
        area = dock_module.work_area()
        with patch.object(dock_module, "work_area", lambda: (*area[:3], area[1] + 500)):
            entry_point = dock.mapToGlobal(QPoint(30, 15))
            with patch.object(dock_module.QCursor, "pos", return_value=entry_point):
                self.enter(dock, entry_point)
                dock._open_on_hover()
                self.advance(.3)
            outside = QPoint(10, 10)
            # 右键菜单打开期间不自动收起。
            mark = dock.bookmarks["1"]
            self.mouse(mark, Type.MouseButtonPress, mark.mapToGlobal(QPoint(30, 15)), Qt.MouseButton.RightButton)
            menu = app.activePopupWidget()
            self.assertIsInstance(menu, ContextMenu)
            with patch.object(dock_module.QCursor, "pos", return_value=outside):
                dock._check_hover_leave()
                self.advance(.4)
                dock._check_hover_leave()
                self.assertTrue(dock.expanded)
            menu.close()
            # 拖动排序期间不自动收起。
            end = self.drag_mark(dock.bookmarks["0"], 2, x=-400)
            with patch.object(dock_module.QCursor, "pos", return_value=outside):
                dock._check_hover_leave()
                self.advance(.4)
                dock._check_hover_leave()
                self.assertTrue(dock.expanded)
            self.mouse(dock.bookmarks["0"], Type.MouseButtonRelease, end)
            # 滚轮滚动期间不自动收起。
            dock.wheel(-120)
            with patch.object(dock_module.QCursor, "pos", return_value=outside):
                dock._check_hover_leave()
                self.advance(.4)
                dock._check_hover_leave()
                self.assertTrue(dock.expanded)
            self.advance(.2)
            # 全部子交互结束后，鼠标在外部才自动收起。
            with patch.object(dock_module.QCursor, "pos", return_value=outside):
                dock._check_hover_leave()
                self.advance(.25)
                dock._check_hover_leave()
                self.assertFalse(dock.expanded)

    def test_clicking_entry_in_hover_mode_toggles_with_guard_and_suppress(self):
        dock = self.open(sideDockHoverExpand=True)
        entry_point = dock.mapToGlobal(QPoint(30, 15))
        with patch.object(dock_module.QCursor, "pos", return_value=entry_point):
            # 悬停防抖尚未触发前点击：直接展开，且再点可手动收起。
            self.enter(dock, entry_point)
            self.click(dock)
            self.assertTrue(dock.expanded)
            self.assertTrue(dock._hover_watch.isActive())
            self.advance(.3)
            self.click(dock)
            self.assertFalse(dock.expanded)
            self.assertFalse(dock._hover_watch.isActive())
            # 手动收起动画期间，鼠标划过书签或留在主入口上也不会被打断重新展开。
            mark = dock.bookmarks["0"]
            self.enter(mark, mark.mapToGlobal(QPoint(30, 15)))
            self.assertFalse(dock.expanded)
            self.advance(.3)
            self.enter(dock, entry_point)
            self.assertFalse(dock._hover_open.isActive())
            dock._open_on_hover()
            self.assertFalse(dock.expanded)
            # 抑制期间再次手动点击仍可立即展开。
            self.click(dock)
            self.assertTrue(dock.expanded)
            self.advance(.3)
        # 手动点击展开后，移出保持区仍自动回收。
        with patch.object(dock_module.QCursor, "pos", return_value=QPoint(10, 10)):
            dock._check_hover_leave()
            self.advance(.25)
            dock._check_hover_leave()
            self.assertFalse(dock.expanded)
            self.advance(.3)
        # 离开主入口后解除抑制，重新移入恢复悬停展开；保护窗口内顺手点击不误关，过期后可点关。
        with patch.object(dock_module.QCursor, "pos", return_value=entry_point):
            self.leave(dock)
            self.enter(dock, entry_point)
            self.assertTrue(dock._hover_open.isActive())
            dock._open_on_hover()
            self.assertTrue(dock.expanded)
            self.advance(.1)
            self.click(dock)
            self.assertTrue(dock.expanded)
            self.advance(.35)
            self.click(dock)
            self.assertFalse(dock.expanded)
            self.advance(.3)
        # 悬停模式下拖动主入口仍只调整位置，不触发误展开。
        start = dock.mapToGlobal(QPoint(30, 15))
        with patch.object(dock_module.QCursor, "pos", return_value=start):
            self.mouse(dock, Type.MouseButtonPress, start)
            self.mouse(dock, Type.MouseMove, start + QPoint(0, 60))
            self.mouse(dock, Type.MouseButtonRelease, start + QPoint(0, 60))
            self.assertFalse(dock.expanded)
            self.assertGreater(self.app.data["settings"]["sideDockY"], .5)

    def test_toggling_hover_mode_and_empty_dock_clean_up_timers(self):
        dock = self.open(*titled("一"), sideDockHoverExpand=True)
        self.app.remove_note(self.app.notes["0"])
        spin(.02)
        entry_point = dock.mapToGlobal(QPoint(30, 15))
        with patch.object(dock_module.QCursor, "pos", return_value=entry_point):
            self.enter(dock, entry_point)
            self.assertFalse(dock._hover_open.isActive())
            self.assertFalse(dock.expanded)
        self.app.new_note()
        spin(.02)
        with patch.object(dock_module.QCursor, "pos", return_value=entry_point):
            self.enter(dock, entry_point)
            dock._open_on_hover()
            self.advance(.3)
        # 关闭悬停展开：停止巡检，恢复为手动模式，不自动收起。
        self.app.toggle_side_dock_hover()
        self.assertFalse(dock._hover_watch.isActive())
        with patch.object(dock_module.QCursor, "pos", return_value=QPoint(10, 10)):
            self.advance(.4)
            dock._check_hover_leave()
            self.assertTrue(dock.expanded)
        # 再次开启悬停展开：立即开始巡检并在鼠标位于外部时收起。
        self.app.toggle_side_dock_hover()
        self.assertTrue(dock._hover_watch.isActive())
        with patch.object(dock_module.QCursor, "pos", return_value=QPoint(10, 10)):
            dock._check_hover_leave()
            self.advance(.25)
            dock._check_hover_leave()
            self.assertFalse(dock.expanded)
        # 关闭收纳模式：清理全部悬停定时器。
        self.app.toggle_side_dock()
        spin(.02)
        self.assertFalse(dock._hover_open.isActive() or dock._hover_watch.isActive())


if __name__ == "__main__":
    unittest.main()
