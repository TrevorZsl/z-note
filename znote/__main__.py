"""入口：python -m znote --data-dir <隔离目录>"""
import argparse
import hashlib
import os
from pathlib import Path
import sys

from PySide6.QtWidgets import QApplication

import storage


def main():
    parser = argparse.ArgumentParser(prog="znote")
    # 切换正式入口前，Windows 上只允许使用隔离数据，不碰正在使用的便签。macOS 没有旧版数据。
    parser.add_argument("--data-dir", required=sys.platform == "win32" and not getattr(sys, "frozen", False),
                        help="隔离的便签数据目录")
    options = parser.parse_args()
    if options.data_dir:
        storage.DATA_DIR = str(Path(options.data_dir).resolve())
        storage.DATA_FILE = os.path.join(storage.DATA_DIR, "notes.json")
        storage.BACKUP_DIR = os.path.join(storage.DATA_DIR, "backup")

    from . import platform
    from .app import App

    application = QApplication(sys.argv[:1])
    # 用隔离数据运行时按目录区分，不影响正在使用的 z-note。
    suffix = "-" + hashlib.sha1(storage.DATA_DIR.lower().encode()).hexdigest()[:12] if options.data_dir else ""
    if not platform.claim_instance("z-note-singleton-mutex" + suffix):
        from .fonts import families, load_fonts
        from .popups import MessageBox, set_ui_font
        load_fonts()
        set_ui_font(families("classic"), platform.default_dpi())
        MessageBox.ask("z-note", "z-note 已经在运行了（看系统托盘）。")
        return 0
    application.setApplicationName("z-note")
    application.setQuitOnLastWindowClosed(False)
    instance = App()
    code = application.exec()
    del instance
    return code


if __name__ == "__main__":
    sys.exit(main())
