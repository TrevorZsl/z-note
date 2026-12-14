"""入口：python -m znote --data-dir <隔离目录>"""
import argparse
import os
from pathlib import Path
import sys

from PySide6.QtWidgets import QApplication

import storage


def main():
    parser = argparse.ArgumentParser(prog="znote")
    # 切换正式入口前，Windows 上只允许使用隔离数据，不碰正在使用的便签。macOS 没有旧版数据。
    parser.add_argument("--data-dir", required=sys.platform == "win32", help="隔离的便签数据目录")
    options = parser.parse_args()
    if options.data_dir:
        storage.DATA_DIR = str(Path(options.data_dir).resolve())
        storage.DATA_FILE = os.path.join(storage.DATA_DIR, "notes.json")
        storage.BACKUP_DIR = os.path.join(storage.DATA_DIR, "backup")

    from .app import App

    application = QApplication(sys.argv[:1])
    application.setApplicationName("z-note")
    application.setQuitOnLastWindowClosed(False)
    instance = App()
    code = application.exec()
    del instance
    return code


if __name__ == "__main__":
    sys.exit(main())
