"""设置窗口、快捷键、字体和更新的测试。更新检查、安装程序和注册表全部替换，不触网、不写系统。"""
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtTest import QTest

from test_app import AppCase, line, note, spin

import storage
import updater
from znote import hotkeys, platform
from znote import app as application
from znote import settings as settings_module
from znote.panel import ui_scale
from znote.popups import Button, ui_font
from znote.settings import _FontMenu

RELEASE = updater.Release("9.9.9", "说明", "setup.exe", "url", 10, "sum")
LEFT = Qt.MouseButton.LeftButton


class SettingsCase(AppCase):
    def open_settings(self, *notes, settings=None, available=None):
        self.enterContext(patch.object(updater, "check_update", return_value=available))
        self.instance = self.start(*(notes or (note([line("text", "a")]),)), settings=settings)
        self.instance.open_settings()
        spin(.3)
        return self.instance.settings_window


class SettingsTests(SettingsCase):
    def test_controls_apply_to_notes_and_are_saved(self):
        window = self.open_settings()
        instance = self.instance
        window.opacity.set_value(70)
        window.font_size.set_value(14)
        QTest.mouseClick(window.startup, LEFT, pos=QPoint(10, 10))
        self.assertEqual(instance.notes["test"].windowOpacity(), round(.7 * 255) / 255)
        self.assertEqual(instance.notes["test"].editors[0].style_.font.pixelSize(), round(14 * 96 / 72))
        instance.save_now()
        saved = self.saved()["settings"]
        self.assertEqual((saved["opacity"], saved["fontSize"], saved["showOnStartup"]), (.7, 14, False))
        instance.set_opacity(90)
        self.assertEqual(window.opacity_value.text, "90%")

    def test_slider_snaps_and_follows_keys_and_drag(self):
        window = self.open_settings()
        slider = window.opacity
        slider.setFocus()
        QTest.keyClick(slider, Qt.Key.Key_Left)
        self.assertEqual(slider.value, 90)
        QTest.mousePress(slider, LEFT, pos=QPoint(slider.INSET, 18))
        self.assertEqual(slider.value, 50)
        QTest.mouseMove(slider, QPoint(slider.width() + 50, 18))
        self.assertEqual(slider.value, 100)
        QTest.mouseRelease(slider, LEFT)

    def test_font_choice_updates_notes_titles_dock_and_settings(self):
        window = self.open_settings()
        instance, editor = self.instance, self.instance.notes["test"].editors[0]
        before = editor.style_
        menu = _FontMenu(window.font_selector)
        QTest.keyClick(menu, Qt.Key.Key_Down)
        QTest.keyClick(menu, Qt.Key.Key_Return)
        key = instance.data["settings"]["fontFamily"]
        self.assertEqual(window.font_selector.key, key)
        family = instance.style.font.families()[0]
        for control in (window.title, window.font_selector, instance.notes["test"].chip, instance.dock):
            self.assertEqual(control.font().families()[0], family)
        if not hotkeys.MAC:
            self.assertEqual(instance._menu.font().families()[0], family)
            # 连续换字体后，名称和快捷键不重叠。
            for key in ("yahei", "system", "classic"):
                instance.set_font_family(key)
                item = instance._hotkey_actions["show"]
                needed = (QFontMetrics(instance._menu.font()).horizontalAdvance(item.text())
                          + QFontMetrics(ui_font(9)).horizontalAdvance(item.data()))
                self.assertGreater(instance._menu.actionGeometry(item).width(), needed + 60, key)
        self.assertIs(editor.style_, instance.style)
        self.assertIsNot(instance.style, before)
        self.assertEqual(editor.lines, [line("text", "a")])

    def test_repeated_font_selector_clicks_toggle_menu(self):
        window = self.open_settings()
        selector = window.font_selector
        pos = selector.mapTo(window, selector.rect().center())
        for click in range(1, 8):
            QTest.mouseClick(window.windowHandle(), LEFT, pos=pos)
            spin(.03)
            self.assertEqual(selector._menu is not None, bool(click % 2), click)
        QTest.mouseClick(window.windowHandle(), LEFT, pos=window.title.mapTo(window, window.title.rect().center()))
        spin(.03)
        self.assertIsNone(selector._menu)

    def test_font_menu_tracks_state_and_closes_on_deactivation_or_hide(self):
        window = self.open_settings()
        selector = window.font_selector
        selector._open_menu()
        menu = selector._menu
        self.assertIsInstance(menu, _FontMenu)
        self.assertTrue(menu.isVisible())
        # 再次调用 _open_menu 收起而不是重复弹出。
        selector._open_menu()
        self.assertIsNone(selector._menu)
        # 失活时自动收起并清理引用。
        selector._open_menu()
        menu = selector._menu
        with patch.object(menu, "isActiveWindow", return_value=False):
            menu.changeEvent(QEvent(QEvent.Type.ActivationChange))
        self.assertIsNone(selector._menu)
        # 设置窗口隐藏时同步关闭下拉菜单。
        selector._open_menu()
        self.assertIsNotNone(selector._menu)
        window.hide()
        self.assertIsNone(selector._menu)

    def test_window_height_follows_the_font(self):
        window = self.open_settings(settings={"fontFamily": "yahei"})
        heights = []
        for key in ("system", "classic", "yahei"):
            before = window.pos()
            self.instance.set_font_family(key)
            area, margin = window.screen().availableGeometry(), max(8, round(16 * ui_scale()))
            if window.height() < area.height() - 2 * margin:     # 屏幕放不下时改为滚动
                self.assertEqual(window.view.height(), window.view.content_height, key)
            self.assertEqual(window.pos(), before, key)
            heights.append(window.height())
        if not hotkeys.MAC:
            self.assertLessEqual(max(heights) - min(heights), 10)
        area = window.screen().availableGeometry()
        self.instance.set_font_family("classic")
        window.move(window.x(), area.bottom() - window.height())
        self.instance.set_font_family("yahei")
        self.assertTrue(area.contains(window.geometry()))

    def test_window_fits_work_area_at_every_scale(self):
        for dpi in (96, 144, 192, 288):
            window = self.open_settings(settings={"uiDpi": dpi})
            area = window.screen().availableGeometry()
            self.assertTrue(area.contains(window.frameGeometry()), dpi)
            for widget in window.view.content.findChildren(Button):
                if widget.isVisible() and widget.parent() is window.view.content:
                    self.assertLessEqual(widget.geometry().right(), window.view.width())
            self.stop()

    def test_wheel_over_a_slider_scrolls_the_window(self):
        window = self.open_settings()
        window.setFixedSize(window.width(), 300)
        window.relayout()
        slider = window.opacity
        QTest.wheelEvent(window.windowHandle(), QPointF(slider.mapTo(window, QPoint(20, 18))), QPoint(0, -120))
        spin(.2)
        self.assertGreater(window.view.scroll, 0)
        self.assertEqual(slider.value, 100)

    def test_failed_autostart_restores_the_checkbox(self):
        window = self.open_settings()
        with patch.object(platform, "set_autostart", side_effect=OSError("拒绝")), \
                patch.object(settings_module.MessageBox, "ask") as ask:
            QTest.mouseClick(window.boot, LEFT, pos=QPoint(10, 10))
        ask.assert_called_once()
        self.assertFalse(window.boot.checked)
        self.assertFalse(self.instance.data["settings"]["autostart"])

    @unittest.skipUnless(sys.platform == "win32", "注册表只在 Windows 上有")
    def test_registry_is_untouched_when_running_from_source(self):
        with patch("znote.platform.windows.winreg") as registry:
            platform.set_autostart(True)
            self.assertTrue(platform.autostart_registered())
        registry.SetValueEx.assert_not_called()

    def test_escape_closes_window_and_reopening_makes_a_new_one(self):
        window = self.open_settings()
        QTest.keyClick(window, Qt.Key.Key_Escape)
        spin(.4)
        self.assertIsNone(self.instance.settings_window)
        self.instance.open_settings()
        self.assertIsNot(self.instance.settings_window, window)


    def test_release_link_replaces_updates_where_installers_are_unavailable(self):
        with patch.object(platform, "INSTALLS_UPDATES", False):
            window = self.open_settings()
            row = window.update_row
            updater.check_update.assert_not_called()
            self.assertFalse(row.button.isVisible())
            self.assertTrue(row.link.isVisible())
            self.assertEqual(row.status.text, "请到发布页下载新版本。")


class HotkeyTests(SettingsCase):
    FREE = "Ctrl+Alt+Shift+F8"

    def capture(self, action):
        window = self.open_settings()
        QTest.mouseClick(window.hotkeys[action], LEFT)
        return window, window.hotkeys[action]

    def test_capture_blanks_then_saves_and_escape_keeps_the_window(self):
        window, box = self.capture("show")
        self.assertEqual((window.capturing, box.text), ("show", ""))
        window.apply_hotkey("show", self.FREE)
        self.assertEqual(window.feedback.text, "快捷键已保存并生效。")
        self.assertEqual(self.saved()["settings"]["showHotkey"], self.FREE)
        item = self.instance._hotkey_actions["show"]
        self.assertIn(self.FREE, item.text() if hotkeys.MAC else item.data())
        QTest.keyClick(box, Qt.Key.Key_Escape)
        self.assertIsNone(window.capturing)
        self.assertTrue(window.isVisible())
        self.assertTrue(window.feedback.isHidden())
        self.assertEqual(box.text, self.FREE)

    def test_click_elsewhere_ends_capture(self):
        window, box = self.capture("new")
        before = self.instance.hotkey_text("new")
        QTest.mouseClick(window.headings["常规"], LEFT)
        self.assertIsNone(window.capturing)
        self.assertEqual(box.text, before)

    def test_pressed_global_hotkey_is_captured_instead_of_run(self):
        window, _box = self.capture("convert")
        count = len(self.instance.data["notes"])
        self.instance._hotkey_pressed("new")
        self.assertEqual(len(self.instance.data["notes"]), count)
        self.assertIn("新建便签", window.feedback.text)

    def test_conflicts_keep_the_old_binding(self):
        self.open_settings()
        instance = self.instance
        before = dict(instance.data["settings"]), instance._hotkeys.active()
        for value in (instance.hotkey_text("hide"), "Cmd+C" if hotkeys.MAC else "Ctrl+C", "Shift+A"):
            self.assertTrue(instance.update_hotkey("new", value), value)
        with patch.object(instance._hotkeys, "register", return_value=False):
            self.assertIn("占用", instance.update_hotkey("new", self.FREE))
        self.assertEqual((dict(instance.data["settings"]), instance._hotkeys.active()), before)

    def test_reset_restores_defaults_or_keeps_everything_when_taken(self):
        self.open_settings()
        instance, bound = self.instance, {}
        instance._hotkeys.stop()

        class Fake:
            taken = ()
            def register(self, action, value):
                if value in self.taken:
                    return False
                bound[action] = value
                return True
            def release(self, action): bound.pop(action, None)
            def active(self): return dict(bound)
            def stop(self): bound.clear()

        fake = instance._hotkeys = Fake()
        for action in hotkeys.GLOBAL:
            fake.register(action, instance.hotkey_text(action))
        self.assertIsNone(instance.update_hotkey("new", self.FREE))
        self.assertIsNone(instance.update_hotkey("convert", "Ctrl+Shift+M"))
        before = dict(bound)
        fake.taken = ("Ctrl+Alt+N",)
        self.assertEqual(instance.reset_hotkeys(), "默认快捷键被系统或其他应用占用，原快捷键已保留。")
        self.assertEqual((bound, instance.hotkey_text("new")), (before, self.FREE))
        fake.taken = ()
        self.assertIsNone(instance.reset_hotkeys())
        self.assertEqual(bound, {action: default for action, (_, default) in hotkeys.GLOBAL.items()})
        self.assertEqual(instance.hotkey_text("convert"), hotkeys.LOCAL["convert"][1])


@unittest.skipUnless(platform.INSTALLS_UPDATES, "这个系统不提供自动更新")
class UpdateTests(SettingsCase):
    def found(self):
        window = self.open_settings(available=RELEASE)
        self.assertEqual(window.update_row.state, "found")
        return window.update_row

    def downloading(self):
        row = self.found()
        with patch.object(threading.Thread, "start"):
            row.act()
        return row

    def test_opening_settings_checks_once_and_updates_the_tray(self):
        row = self.found()
        self.assertEqual((row.button.text, row.status.text), ("立即更新", "可更新至 v9.9.9"))
        self.assertEqual(self.instance._settings_action.text(), "设置（有更新）…")
        self.instance.check_for_update()
        self.assertEqual(updater.check_update.call_count, 1)

    def test_check_errors_show_only_when_asked_for(self):
        row = self.found()
        row.receive_check("error", "断网")
        self.assertEqual(row.state, "found")
        row.show_available(None)
        with patch.object(self.instance, "check_for_update") as check:
            row.act()
        check.assert_called_once_with(manual=True)
        row.receive_check("error", "断网")
        self.assertEqual((row.choices[0], row.error), ("检查失败，请重试。", "断网"))
        self.assertFalse(row.details.isHidden())

    def test_cancelled_check_does_not_cancel_the_shared_check(self):
        row = self.open_settings().update_row
        with patch.object(self.instance, "check_for_update"):
            row.act()
        row.cancel_update()
        self.assertEqual((row.busy, row.status.text), (False, "已取消更新。"))
        row.receive_check("checked", RELEASE)
        self.assertEqual(row.state, "found")

    def test_download_progress_then_confirmation(self):
        row = self.downloading()
        row.receive(row.cancel, "progress", (5, 10))
        self.assertEqual(row.progress.fraction, .5)
        self.assertTrue(row.button.isHidden())
        with patch.object(settings_module.MessageBox, "ask", return_value=1) as ask, \
                patch.object(self.instance, "install_update") as install, patch.object(updater, "remove_download"):
            row.receive(row.cancel, "downloaded", (Path("setup.exe"), "hash"))
            ask.assert_called_once()
            install.assert_not_called()
            self.assertEqual((row.state, row.button.text), ("ready", "立即安装"))
            ask.return_value = 0
            install.side_effect = OSError("打不开")
            row.act()
            self.assertEqual((row.choices[0], row.error, row.installing), ("安装启动失败。", "打不开", False))
            with patch.object(sys, "frozen", True, create=True):
                install.side_effect = None
                row.act()
            self.assertEqual(ask.call_count, 2)
            install.assert_called_with(Path("setup.exe"), RELEASE, "hash")

    def test_cancel_wins_over_a_finished_download(self):
        row = self.downloading()
        row.cancel_update()
        with patch.object(updater, "remove_download") as remove:
            row.receive(row.cancel, "downloaded", (Path("setup.exe"), "hash"))
        remove.assert_called_once_with(Path("setup.exe"))
        self.assertEqual((row.state, row.busy, row.status.text), ("found", False, "已取消更新。"))

    def test_closing_the_window_cancels_and_cleans_up(self):
        row = self.downloading()
        cancel = row.cancel
        self.instance.settings_window.dismissed()
        self.assertTrue(cancel.is_set())
        with patch.object(updater, "remove_download") as remove:
            row.receive(cancel, "downloaded", (Path("setup.exe"), "hash"))
        remove.assert_called_once_with(Path("setup.exe"))

    def test_download_thread_reports_on_the_main_thread(self):
        row, seen = self.found(), []

        def download(_release, _cancel, progress):
            progress(1, 2)
            return Path("setup.exe"), "hash"

        with patch.object(updater, "download_update", download), patch.object(updater, "remove_download"), \
                patch.object(row, "receive", lambda cancel, kind, value: seen.append(
                    (kind, threading.current_thread() is threading.main_thread()))):
            row.act()
            spin(.3)
        self.assertEqual(seen, [("progress", True), ("downloaded", True)])

    def test_install_saves_backs_up_launches_then_quits(self):
        self.found()
        order, path = [], Path(tempfile.gettempdir()) / "setup.exe"
        with patch.object(updater, "verify_installer", side_effect=lambda *_: order.append("verify")), \
                patch.object(storage, "save_data", side_effect=lambda *_: order.append("save")), \
                patch.object(storage, "backup_before_update", side_effect=lambda: order.append("backup")), \
                patch.object(application.subprocess, "Popen", side_effect=lambda *_, **__: order.append("run")) as run, \
                patch.object(application.QApplication, "quit", side_effect=lambda: order.append("quit")), \
                patch.object(sys, "frozen", True, create=True):
            self.instance.install_update(path, RELEASE, "hash")
        self.assertEqual(order, ["verify", "save", "backup", "run", "quit"])
        self.assertIn(f"/DIR={Path(sys.executable).parent}", run.call_args.args[0])
        self.assertEqual(run.call_args.kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"], "1")

    def test_install_refuses_bad_file_or_unfinished_composition(self):
        self.found()
        window = self.instance.notes["test"]
        with patch.object(application.subprocess, "Popen") as run, \
                patch.object(application.QApplication, "quit") as leave:
            with patch.object(updater, "verify_installer", side_effect=updater.UpdateError("坏")), \
                    self.assertRaises(updater.UpdateError):
                self.instance.install_update(Path("x"), RELEASE, "hash")
            with patch.object(updater, "verify_installer"), \
                    patch.object(type(window), "composing", True), self.assertRaises(updater.UpdateError):
                self.instance.install_update(Path("x"), RELEASE, "hash")
        run.assert_not_called()
        leave.assert_not_called()


if __name__ == "__main__":
    unittest.main()
