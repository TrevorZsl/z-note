"""原型入口：python -m znote --data-dir <隔离目录>"""
import argparse
import os
from pathlib import Path
import sys

from PySide6.QtCore import QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication


def main():
    parser = argparse.ArgumentParser(prog="znote")
    parser.add_argument("--data-dir", required=True, help="隔离的便签数据目录")
    options = parser.parse_args()

    import storage
    storage.DATA_DIR = str(Path(options.data_dir).resolve())
    storage.DATA_FILE = os.path.join(storage.DATA_DIR, "notes.json")
    storage.BACKUP_DIR = os.path.join(storage.DATA_DIR, "backup")

    from bundled_fonts import CLASSIC_FAMILY, FONT_DIR
    from .editor import EditorStyle
    from .note_window import NoteWindow

    app = QApplication(sys.argv[:1])
    QFontDatabase.addApplicationFont(str(FONT_DIR / "classic.ttf"))
    data = storage.load_data()
    settings = data["settings"]
    dpi = settings.get("uiDpi") or round(app.primaryScreen().logicalDotsPerInch())
    style = EditorStyle([CLASSIC_FAMILY], settings["fontSize"], dpi)
    save = QTimer(singleShot=True, interval=700, timeout=lambda: storage.save_data(data))
    windows = [NoteWindow(note, style, changed=save.start) for note in data["notes"]]
    for window in windows:
        window.show()
    code = app.exec()
    storage.save_data(data)
    return code


if __name__ == "__main__":
    sys.exit(main())
