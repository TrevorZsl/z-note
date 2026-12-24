"""双栏、标题、菜单、淡入淡出、迁移和应用层的测试，全部使用临时数据目录。"""
import json
import os
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import call, patch

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QFocusEvent, QInputMethodEvent, QMouseEvent
from PySide6.QtTest import QTest

from test_editor import EditorCase, app, line, note

import storage
from znote import fonts, hotkeys, platform, visibility
from znote import app as application
from znote.editor import EditorStyle
from znote.panel import pointer_work_area
from znote.popups import ContextMenu


def spin(seconds):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        app.processEvents()


class ColumnTests(EditorCase):
    def two(self, left=None, right=None):
        self.open(left, w=620, twoColumn=True, lines2=right or [line("todo", "右一"), line("text", "右二")])
        return self.window.editors

    def drag_to(self, source, row, target, y):
        self.editor = source
        x = source.width() - 43
        self.drag((x, self.row_y(row)), (x, self.row_y(row) + 9))
        point = source.mapFromGlobal(target.mapToGlobal(QPointF(60, y)))
        self.mouse(QEvent.Type.MouseMove, point.x(), point.y())
        return point

    def test_round_trip_keeps_column_membership_and_width(self):
        self.open()
        window, width = self.window, self.window.width()
        window.toggle_columns()
        self.assertEqual(window.note["lines2"], [line("todo")])
        self.assertGreaterEqual(window.width(), 520)
        window.editors[1].setFocus()
        window.editors[1].insert_text("右栏")
        window.toggle_columns()
        self.assertEqual(window.width(), width)
        self.assertNotIn("lines2", window.note)
        self.assertEqual(window.note["lines"][-1], line("todo", "右栏") | {"mergedColumn": 1})
        window.toggle_columns()
        self.assertEqual(window.note["lines"], self.LINES)
        self.assertEqual(window.note["lines2"], [line("todo", "右栏")])

    def test_empty_right_column_is_dropped_when_merging(self):
        self.open()
        self.window.toggle_columns()
        self.window.toggle_columns()
        self.assertEqual(self.window.note["lines"], self.LINES)

    def test_undo_is_shared_and_returns_to_the_edited_column(self):
        left, right = self.two()
        left.setFocus()
        left.insert_text("左")
        right.setFocus()
        right.insert_text("右")
        right.undo()
        self.assertIs(self.window.focusWidget(), left)
        self.assertEqual(right.lines[0]["text"], "右一")
        self.assertEqual(left.lines[0]["text"], "左标题")
        left.undo()
        self.assertEqual(left.lines[0]["text"], "标题")
        left.undo(redo=True)
        left.undo(redo=True)
        self.assertEqual((left.lines[0]["text"], right.lines[0]["text"]), ("左标题", "右右一"))
        self.assertIs(self.window.focusWidget(), right)

    def test_row_moves_to_the_other_column_as_one_undo(self):
        left, right = self.two()
        point = self.drag_to(left, 1, right, right.height() - 60)
        self.assertEqual(len(left.lines), 4)
        self.assertTrue(left.columns.card.isVisible())
        self.mouse(QEvent.Type.MouseButtonRelease, point.x(), point.y())
        self.assertFalse(left.columns.card.isVisible())
        self.assertEqual([item["text"] for item in left.lines], ["标题", "第二条", "结尾"])
        self.assertEqual([item["text"] for item in right.lines], ["右一", "右二", "第一条待办"])
        right.undo()
        self.assertEqual((len(left.lines), len(right.lines)), (4, 2))

    def test_row_replaces_the_placeholder_of_an_empty_column(self):
        left, right = self.two([line("text", "唯一")], [line("todo")])
        point = self.drag_to(left, 0, right, 40)
        self.mouse(QEvent.Type.MouseButtonRelease, point.x(), point.y())
        self.assertEqual(left.lines, [line("todo")])
        self.assertEqual(right.lines, [line("text", "唯一")])

    def test_undo_orders_later_input_before_the_move(self):
        left, right = self.two([line("text", "左"), line("text", "留")], [line("text", "右")])
        state = lambda: [[item["text"] for item in e.lines] for e in (left, right)]
        states = [state()]
        left.insert_text("先")
        states.append(state())
        point = self.drag_to(left, 0, right, right.height() - 60)
        self.mouse(QEvent.Type.MouseButtonRelease, point.x(), point.y())
        states.append(state())
        right.insert_text("后")
        states.append(state())
        for expected in states[-2::-1]:
            left.undo()
            self.assertEqual(state(), expected)
        for expected in states[1:]:
            right.undo(redo=True)
            self.assertEqual(state(), expected)

    def test_rows_split_from_the_merged_column_return_to_the_right(self):
        self.two([line("text", "左")], [line("todo", "右", True)])
        self.window.toggle_columns()
        editor = self.window.editors[0]
        editor.move_caret((1, 1))
        editor.insert_text("侧修改")
        editor.add_todo()
        editor.insert_text("新增")
        self.window.toggle_columns()
        self.assertEqual(self.window.note["lines"], [line("text", "左")])
        self.assertEqual(self.window.note["lines2"], [line("todo", "右侧修改", True), line("todo", "新增")])

    def test_drop_outside_both_columns_changes_nothing(self):
        left, right = self.two()
        self.drag_to(left, 1, right, 40)
        self.mouse(QEvent.Type.MouseMove, 10, -60)
        self.mouse(QEvent.Type.MouseButtonRelease, 10, -60)
        self.assertEqual((len(left.lines), len(right.lines)), (4, 2))

    def test_copy_all_includes_both_columns(self):
        saved = app.clipboard().text()
        self.addCleanup(app.clipboard().setText, saved)
        self.two([line("text", "左")])
        self.window.copy_all()
        self.assertEqual(app.clipboard().text().replace("\r\n", "\n"), "左\n右一\n右二")


class TitleTests(EditorCase):
    def edit_title(self):
        self.open(title="旧标题")
        chip = self.window.chip
        QTest.mouseClick(chip, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
        return chip

    def test_click_selects_the_title_and_enter_saves_it(self):
        chip = self.edit_title()
        self.assertEqual(chip.edit.selectedText(), "旧标题")
        QTest.keyClicks(chip.edit, " new ")
        QTest.keyClick(chip.edit, Qt.Key.Key_Return)
        self.assertIsNone(chip.edit)
        self.assertEqual(self.window.note["title"], "new")

    def test_clicking_the_body_saves_the_title(self):
        chip = self.edit_title()
        QTest.keyClicks(chip.edit, "abc")
        QTest.mouseClick(self.editor, Qt.MouseButton.LeftButton, pos=QPoint(40, 30))
        if chip.edit:   # 测试窗口不在系统前台时收不到失焦事件
            app.sendEvent(chip.edit, QFocusEvent(QEvent.Type.FocusOut))
        self.assertIsNone(chip.edit)
        self.assertEqual(self.window.note["title"], "abc")

    def ink_width(self, edit):
        """输入框里实际画出的文字宽度，不含光标。"""
        edit.deselect()
        edit.setReadOnly(True)
        image = edit.grab().toImage()
        columns = [x for x in range(image.width())
                   if any(image.pixelColor(x, y).lightness() < 200 for y in range(image.height()))]
        edit.setReadOnly(False)
        return columns[-1] - columns[0] + 1

    def test_editing_shows_the_whole_title(self):
        chip = self.edit_title()
        self.window.resize(700, 340)
        for text in ("SDDSSSSSCSD", "覆盖率差值换成比值", "WWWfffjjj", "i"):
            with self.subTest(text):
                chip.edit.clear()
                for char in text:
                    chip.edit.insert(char)
                shown = self.ink_width(chip.edit)
                chip.edit.resize(chip.edit.width() + 200, chip.edit.height())
                self.assertEqual(shown, self.ink_width(chip.edit))

    def test_overlong_title_never_shows_part_of_a_character(self):
        chip = self.edit_title()
        self.window.resize(480, 340)
        chip.edit.setText("国")
        single = self.ink_width(chip.edit)
        advance = chip.fontMetrics().horizontalAdvance("国")
        for width in range(480, 480 + advance):
            self.window.resize(width, 340)
            chip.edit.setText("国" * 40)
            for position in (40, 30, 20, 0, 10, 25):
                with self.subTest(width=width, position=position):
                    chip.edit.setCursorPosition(position)
                    self.assertEqual((self.ink_width(chip.edit) - single) % advance, 0)

    def test_narrowest_note_fits_one_character_and_the_ellipsis(self):
        """最窄宽度随字体和缩放变化：编辑时放得下一个整字，改完后省略号不出框。"""
        chip = self.edit_title()
        widths = set()
        for family in ("classic", "yahei"):
            for dpi in (96, 144, 192):
                self.window.set_style(EditorStyle(fonts.families(family), 11, dpi))
                self.window.resize(1, 340)
                widths.add(self.window.width())
                for char in "国W😀":
                    with self.subTest(family=family, dpi=dpi, char=char):
                        QTest.mouseClick(chip, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
                        chip.edit.setText(char)
                        shown = self.ink_width(chip.edit)
                        chip.edit.resize(chip.edit.width() + 200, chip.edit.height())
                        self.assertEqual(shown, self.ink_width(chip.edit))
                        chip.edit.setText(char * 20)
                        chip.commit()
                        self.assertLessEqual(chip.fontMetrics().horizontalAdvance("…"), chip.width() - 36)
                        self.assertLessEqual(chip.geometry().right(), self.window.buttons["columns-2"].x())
        self.assertGreater(len(widths), 1)

    def test_title_being_edited_stays_centered(self):
        """放得下时居中；放不下时，看得见的整字也居中。"""
        chip = self.edit_title()
        for dpi in (96, 144, 192):
            self.window.set_style(EditorStyle(fonts.families("classic"), 11, dpi))
            for width in (1, 430, 445, 900):
                self.window.resize(width, 340)
                QTest.mouseClick(chip, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
                chip.edit.setText("国" * 12)
                chip.edit.setReadOnly(True)     # 不画光标
                for position in (12, 6, 0, 9):
                    with self.subTest(dpi=dpi, width=width, position=position):
                        chip.edit.setCursorPosition(position)
                        image = chip.grab().toImage()
                        columns = [x for x in range(4, image.width() - 4)
                                   if any(image.pixelColor(x, y).lightness() < 170 for y in range(6, image.height() - 6))]
                        self.assertLessEqual(abs(columns[0] - (image.width() - 1 - columns[-1])), 3)
                chip.commit()

    def test_larger_font_widens_a_note_that_became_too_narrow(self):
        self.open(w=300)
        self.window.resize(1, 340)
        narrow = self.window.width()
        self.window.set_style(EditorStyle(fonts.families("classic"), 11, 192))
        self.assertGreater(self.window.width(), narrow)
        self.assertEqual(self.window.width(), self.window.minimumWidth())

    def test_composing_widens_the_chip_without_saving(self):
        chip = self.edit_title()
        self.window.resize(700, 340)
        width = chip.width()
        app.sendEvent(chip.edit, QInputMethodEvent("hen'chang'de'biao'ti", []))
        self.assertGreater(chip.width(), width)
        self.assertEqual(self.window.note["title"], "旧标题")


    def test_cancelled_composition_restores_the_selected_title(self):
        chip = self.edit_title()
        app.sendEvent(chip.edit, QInputMethodEvent("pin", []))
        app.sendEvent(chip.edit, QInputMethodEvent("", []))
        self.assertEqual((chip.edit.text(), chip.edit.selectedText()), ("旧标题", "旧标题"))
        app.sendEvent(chip.edit, QInputMethodEvent("pin", []))
        chip.commit()
        self.assertEqual(self.window.note["title"], "旧标题")

    def test_confirmed_composition_replaces_the_title(self):
        chip = self.edit_title()
        app.sendEvent(chip.edit, QInputMethodEvent("pin", []))
        result = QInputMethodEvent("", [])
        result.setCommitString("拼")
        app.sendEvent(chip.edit, result)
        chip.commit()
        self.assertEqual(self.window.note["title"], "拼")


class LayerTests(EditorCase):
    def test_layer_buttons_toggle_and_last_clicked_wins(self):
        self.open()
        pin, bottom = self.window.buttons["pin"], self.window.buttons["arrow-down-to-line"]
        for button, state in ((bottom, "bottom"), (pin, "top"), (pin, "normal"), (bottom, "bottom"),
                              (bottom, "normal"), (pin, "top"), (bottom, "bottom")):
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
            self.assertEqual(self.window.note["z"], state)
            self.assertEqual(platform.is_topmost(self.window), state == "top")


    def test_bottom_note_can_always_be_raised(self):
        self.open(z="bottom")
        window = self.window
        for _ in range(10):     # 窗口处于激活状态时，系统有时忽略第一次置顶
            window.reveal()
            window.activateWindow()
            window.reveal_from_dock_mode()
            self.assertTrue(platform.is_topmost(window))
            window.conceal()


class MenuTests(EditorCase):
    def actions(self, row):
        received = []
        self.editor.menu_requested.disconnect()
        self.editor.menu_requested.connect(lambda _point, actions: received.extend(actions))
        point = QPointF(60, self.row_y(row))
        app.sendEvent(self.editor, QMouseEvent(
            QEvent.Type.MouseButtonPress, point, self.editor.mapToGlobal(point), Qt.MouseButton.RightButton,
            Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier))
        return received

    def test_single_row_actions(self):
        self.open()
        actions = self.actions(1)
        self.assertEqual([label for label, _ in actions], ["转为文字", "在下方插入新行", "删除此行"])
        actions[2][1]()
        self.assertEqual(self.texts(), ["标题", "第二条", "结尾"])

    def test_selection_is_kept_when_right_clicking_inside_it(self):
        editor = self.open()
        editor.move_caret((1, 0))
        editor.move_caret((2, 3), extend=True)
        actions = self.actions(2)
        self.assertEqual([label for label, _ in actions], ["全部转为文字（2 行）", "在下方插入新行", "删除 2 行"])
        actions[2][1]()
        self.assertEqual(self.texts(), ["标题", "结尾"])

    def test_keyboard_moves_and_runs_an_action(self):
        self.open()
        ran = []
        menu = ContextMenu(QPoint(200, 200), [("一", lambda: ran.append(1)), ("二", lambda: ran.append(2))],
                           {}, self.window)
        QTest.keyClick(menu, Qt.Key.Key_Down)
        QTest.keyClick(menu, Qt.Key.Key_Down)
        QTest.keyClick(menu, Qt.Key.Key_Return)
        self.assertEqual(ran, [2])


class MigrationTests(unittest.TestCase):
    def test_version_one_resets_opacity_and_layer(self):
        data = {"settings": {"fontFamily": "gone", "toggleHotkey": "Ctrl+Alt+J"},
                "notes": [{"id": "a", "z": "bottom", "opacity": .7, "lines": []}]}
        self.assertTrue(application.migrate(data))
        self.assertEqual((data["notes"][0]["z"], data["notes"][0]["opacity"]), ("normal", 1.0))
        self.assertEqual(data["schemaVersion"], 3)
        self.assertEqual(data["settings"]["fontFamily"], "classic")
        self.assertEqual(hotkeys.text(data["settings"], "hide"), "Ctrl+Alt+J")

    def test_current_data_is_left_alone(self):
        data = {"schemaVersion": 3, "settings": {"fontFamily": "yahei"},
                "notes": [{"id": "a", "z": "bottom", "opacity": .7, "editedAt": "x", "lines": []}]}
        self.assertFalse(application.migrate(data))
        self.assertEqual((data["notes"][0]["z"], data["notes"][0]["opacity"]), ("bottom", .7))


class AppCase(unittest.TestCase):
    def start(self, *notes, settings=None):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = os.path.join(folder.name, "notes.json")
        for name, value in (("DATA_DIR", folder.name), ("DATA_FILE", self.file),
                            ("BACKUP_DIR", os.path.join(folder.name, "backup"))):
            patcher = patch.object(storage, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        if notes:
            storage.save_data({"schemaVersion": 3, "notes": list(notes),
                               "settings": {**storage.DEFAULT_SETTINGS, "uiDpi": 96, **(settings or {})}})
        for patcher in (patch.object(platform.GlobalHotkeys, "register", return_value=True),
                        patch.object(application.QApplication, "quit")):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.app = application.App()
        self.addCleanup(self.stop)
        return self.app

    def stop(self):
        self.app.quit()
        for window in self.app.notes.values():
            window.deleteLater()

    def saved(self):
        with open(self.file, encoding="utf-8") as file:
            return json.load(file)


class AppTests(AppCase):
    def test_first_launch_shows_the_guide(self):
        instance = self.start()
        self.assertEqual([n["title"] for n in instance.data["notes"]], ["使用指南"])
        self.assertEqual(self.saved()["schemaVersion"], 3)

    def test_hide_and_show_reverse_without_losing_position(self):
        instance = self.start(note([line("text", "a")]))
        spin(.3)
        window = instance.notes["test"]
        place = window.pos()
        # 时间由测试推进，电脑卡顿时也能停在动画中间。
        with patch.object(visibility, "time", SimpleNamespace(perf_counter=lambda: now)):
            now = 100
            instance.motion.change(window, False, duration=.16, offset=(24, 0))
            now += .08
            instance.motion._tick()
            self.assertAlmostEqual(window.windowOpacity(), .5, delta=.01)
            self.assertEqual(window.x(), place.x() + 12)
            instance.motion.change(window, True, duration=.16, offset=(24, 0))
            self.assertAlmostEqual(window.windowOpacity(), .5, delta=.01)
            now += .2
            instance.motion._tick()
        self.assertEqual((window.pos(), window.windowOpacity(), window.isVisible()), (place, 1, True))
        instance.hide_all()
        spin(.3)
        self.assertFalse(window.isVisible())
        self.assertFalse(instance.data["notes"][0]["visible"])

    @unittest.skipUnless(os.name == "nt", "Windows 托盘")
    def test_tray_menu_reports_each_popup_and_dismissal_to_windows(self):
        from znote.platform import windows

        menu = self.start().tray.contextMenu()
        with patch.object(windows._user32, "NotifyWinEvent") as notify:
            for _ in range(2):
                menu.popup(QPoint(300, 200))
                hwnd = int(menu.winId())
                QTest.keyClick(menu, Qt.Key.Key_Escape)
                self.assertFalse(menu.isVisible())
                self.assertEqual(notify.call_args_list, [call(6, hwnd, 0, 0), call(7, hwnd, 0, 0)])
                notify.reset_mock()

    @unittest.skipIf(hotkeys.MAC, "macOS 使用系统原生托盘菜单")
    def test_tray_menu_aligns_labels_left_and_draws_checkmarks_on_the_right(self):
        instance = self.start(note([line("text", "a")]),
                              settings={"sideDock": True, "sideDockHoverExpand": False})
        menu = instance._menu
        menu.adjustSize()

        def ink_xs(action):
            image, rect = menu.grab().toImage(), menu.actionGeometry(action)
            return [x for x in range(rect.left(), rect.right() + 1)
                    if any(image.pixelColor(x, y).red() < 200 for y in range(rect.top(), rect.bottom() + 1))]

        dock, hover = instance._dock_action, instance._dock_hover_action
        dock_rect = menu.actionGeometry(dock)
        check_left = dock_rect.right() - menu._right - round(menu._check.deviceIndependentSize().width())
        self.assertLessEqual(min(ink_xs(dock)), dock_rect.left() + menu._right + 6)
        self.assertLessEqual(min(ink_xs(hover)), dock_rect.left() + menu._right + 6)
        self.assertGreater(max(ink_xs(dock)), check_left)
        self.assertLess(max(ink_xs(hover)), check_left)
        instance.toggle_side_dock_hover()
        self.assertGreater(max(ink_xs(hover)), check_left)
        # 快捷键整列左对齐，前缀左边缘一致。
        shortcut_starts = []
        for key in ("new", "show", "hide"):
            action = instance._hotkey_actions[key]
            rect = menu.actionGeometry(action)
            cutoff = rect.right() - menu._right - menu._shortcut_width - 4
            shortcut_starts.append(min(x for x in ink_xs(action) if x >= cutoff))
        self.assertEqual(len(set(shortcut_starts)), 1)

    def test_tray_new_note_is_centered_while_the_hotkey_uses_the_cursor(self):
        instance = self.start(note([line("text", "a")]))
        area = pointer_work_area()
        with patch.object(application.QCursor, "pos", return_value=QPoint(300, 200)):
            instance._hotkey_actions["new"].trigger()
            instance._hotkey_actions["new"].trigger()
            instance._hotkey_pressed("new")
        first, second, third = instance.data["notes"][1:]
        self.assertEqual((first["x"], first["y"]), (area.center().x() - 220, area.center().y() - 238))
        self.assertEqual((second["x"], second["y"]), (first["x"] + 24, first["y"] + 24))
        self.assertEqual((third["x"], third["y"]), (300, 200))

    def test_startup_does_not_put_the_caret_in_a_note(self):
        window = self.start(note([line("text", "a")])).notes["test"]
        spin(.3)
        self.assertNotIn(window.focusWidget(), window.editors)

    def test_hidden_notes_stay_hidden_when_startup_show_is_off(self):
        instance = self.start(note([line("text", "a")], visible=False), settings={"showOnStartup": False})
        spin(.3)
        self.assertFalse(instance.notes["test"].isVisible())

    def test_hidden_notes_are_laid_out_at_startup_without_showing(self):
        instance = self.start(
            note([line("todo", "单栏内容")], id="single", visible=False),
            note([line("todo", "左栏")], id="double", visible=False, twoColumn=True, w=560,
                 lines2=[line("text", "右栏")]),
            settings={"showOnStartup": False},
        )
        for identity in ("single", "double"):
            window = instance.notes[identity]
            self.assertFalse(window.isVisible())
            self.assertFalse(window.note["visible"])
            for editor in window.editors:
                self.assertEqual(len(editor._rows), len(editor.lines))
                self.assertEqual(editor._width, editor.width())
        single = instance.notes["single"]
        with patch.object(single.editors[0], "_relayout") as relayout:
            instance.toggle_docked_note("single")
            spin(.25)
        self.assertEqual(relayout.call_count, 0)
        self.assertTrue(single.isVisible())

    def test_single_note_show_starts_animation_clock_after_reveal_and_activate(self):
        instance = self.start(note([line("text", "a")], visible=False), settings={"showOnStartup": False})
        window = instance.notes["test"]
        place = window.pos()
        order = []
        now = 100.0
        real_reveal = window.reveal
        real_repaint = window.repaint

        def slow_reveal(*args, **kwargs):
            nonlocal now
            order.append("reveal")
            now += .05
            return real_reveal(*args, **kwargs)

        def slow_activate(target):
            nonlocal now
            order.append("activate")
            self.assertIs(target, window)
            now += .20

        def slow_repaint():
            nonlocal now
            order.append("repaint")
            now += .03
            return real_repaint()

        with patch.object(visibility, "time", SimpleNamespace(perf_counter=lambda: now)), \
                patch.object(window, "reveal", side_effect=slow_reveal), \
                patch.object(window, "repaint", side_effect=slow_repaint), \
                patch.object(visibility.platform, "activate", side_effect=slow_activate):
            transition = instance.motion.change(window, True, duration=.16, offset=(24, 0), activate=True)
            self.assertIsNotNone(transition)
            self.assertEqual(order, ["reveal", "activate", "repaint"])
            self.assertAlmostEqual(transition.began, 100.28, delta=1e-6)
            now += .08
            instance.motion._tick()
            self.assertAlmostEqual(window.windowOpacity(), .5, delta=.01)
            self.assertEqual(window.x(), place.x() + 12)
            now += .1
            instance.motion._tick()
        self.assertEqual((window.pos(), window.windowOpacity(), window.isVisible()), (place, 1, True))

    def test_startup_show_setting_raises_bottom_notes_without_changing_layers(self):
        for show in (True, False):
            notes = [note([line("text", "a")], id=f"{z}-{visible}", z=z, visible=visible)
                     for z in ("top", "normal", "bottom") for visible in (True, False)]
            instance = self.start(*notes, settings={"showOnStartup": show})
            for identity, window in instance.notes.items():
                z, was_visible = identity.split("-")
                self.assertEqual(window.isVisible(), show or was_visible == "True")
                self.assertEqual(window.note["z"], z)
                self.assertEqual(window.temporarily_raised, show and z == "bottom")
            self.stop()

    def test_archive_records_original_places(self):
        instance = self.start(note([line("todo", "a", True), line("text", "b")], twoColumn=True, w=600,
                                   lines2=[line("todo", "c", True)]))
        window = instance.notes["test"]
        instance.archive_done(window)
        archive = self.saved()["archives"][0]
        self.assertEqual([(i["col"], i["index"], i["line"]["text"]) for i in archive["items"]],
                         [(0, 0, "a"), (1, 0, "c")])
        self.assertEqual([e.lines for e in window.editors], [[line("text", "b")], [line("text")]])

    def test_failed_save_keeps_everything_in_place(self):
        instance = self.start(note([line("todo", "a", True)]))
        window = instance.notes["test"]
        with patch.object(storage, "save_data", side_effect=OSError("满")), \
                patch.object(application.MessageBox, "ask") as ask:
            instance.archive_done(window)
            instance.remove_note(window)
        self.assertEqual(ask.call_count, 2)
        self.assertEqual(window.editors[0].lines, [line("todo", "a", True)])
        self.assertIn("test", instance.notes)

    def test_removed_note_goes_to_the_recycle_bin(self):
        instance = self.start(note([line("text", "a")]), settings={"sideDockOrder": ["test", "other"]})
        instance.remove_note(instance.notes["test"])
        data = self.saved()
        self.assertEqual((data["notes"], data["deletedNotes"][0]["id"]), ([], "test"))
        self.assertEqual(data["settings"]["sideDockOrder"], ["other"])

    def test_quit_saves_a_title_still_being_typed(self):
        instance = self.start(note([line("text", "a")]))
        window = instance.notes["test"]
        QTest.mouseClick(window.chip, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
        window.chip.edit.setText("未提交")
        window.move(333, 222)
        instance.quit()
        saved = self.saved()["notes"][0]
        self.assertEqual((saved["title"], saved["x"], saved["y"]), ("未提交", 333, 222))


if __name__ == "__main__":
    unittest.main()
