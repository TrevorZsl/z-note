"""在 macOS 构建机上打开各窗口并截屏，检查原生层级。用法：python scripts/macos_smoke.py <输出目录>"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import storage
import znote  # noqa: F401  必须早于 QApplication
from znote import platform
from znote.app import App

output = Path(sys.argv[1])
output.mkdir(parents=True, exist_ok=True)
application = QApplication([])
application.setQuitOnLastWindowClosed(False)


def spin(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        application.processEvents()
        time.sleep(.005)


def shoot(name):
    spin(.6)
    subprocess.run(["screencapture", "-x", str(output / f"{name}.png")], check=True)


def line(kind, text, checked=False):
    return {"type": kind, "text": text, "checked": checked}


def note(identity, x, z, **extra):
    return {"id": identity, "title": identity, "x": x, "y": 60, "w": 320, "h": 360, "z": z, "opacity": 1.0,
            "color": "白", "visible": True, "lines": [
                line("text", "今天要做的事 Today’s plan"), line("todo", "回复邮件"),
                line("todo", "一条很长的待办，用来检查换行、勾选框和删除线的位置是否正确", True),
                line("text", "普通文字 English 123")], **extra}


with tempfile.TemporaryDirectory() as folder, patch.object(storage, "DATA_DIR", folder), \
        patch.object(storage, "DATA_FILE", os.path.join(folder, "notes.json")), \
        patch.object(storage, "BACKUP_DIR", os.path.join(folder, "backup")):
    storage.save_data({"schemaVersion": 3, "settings": dict(storage.DEFAULT_SETTINGS), "archives": [], "deletedNotes": [
        {**note("回收站便签", 0, "normal"), "deletedAt": "2026-01-01T09:00:00", "editedAt": "2026-01-01T09:00:00"}],
        "notes": [note("置顶", 20, "top"), note("置底", 360, "bottom"),
                  note("双栏", 60, "normal", y=440, w=560, h=280, twoColumn=True, lines2=[line("todo", "右栏")])]})
    instance = App()

    def levels():
        found = {w.note["title"]: platform.macos._window(w).level() for w in instance.notes.values()}
        print("level", application.applicationState().name, found, [w.temporarily_raised for w in instance.notes.values()])
        return found

    levels()
    spin(1)
    shoot("notes")
    print("animations", platform.animations_enabled())
    levels()
    print("hotkeys", instance._hotkeys.active())
    QTest.mouseClick(instance.dock, Qt.MouseButton.LeftButton, pos=QPoint(15, 15))
    shoot("dock")
    instance.open_settings()
    shoot("settings")
    for key in ("yahei", "simsun", "system"):
        instance.set_font_family(key)
        shoot(f"settings-{key}")
    instance.set_font_family("classic")
    instance.settings_window.dismiss()
    instance.open_history()
    instance.history_window.switch("deletedNotes")
    instance.history_window.choose("回收站便签")
    shoot("history")
    subprocess.run(["open", "-a", "Finder"], check=True)    # 切走后，前移的置底便签应回到底层
    shoot("other-app")
    final = levels()
    dock = [platform.macos._window(w).level() for w in (instance.dock, *instance.dock.bookmarks.values())]
    print("dock level", dock)
    instance.quit()
    if final != {"置顶": 3, "置底": -1, "双栏": 0} or set(dock) != {3}:
        sys.exit("便签或收纳栏层级不对")
