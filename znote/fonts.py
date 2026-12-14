"""界面字体：Windows 用随软件附带的字体，macOS 用系统自带字体。"""
import sys

from PySide6.QtGui import QFontDatabase

if sys.platform == "darwin":
    # 不附带微软字体，用风格相近的系统字体代替。
    FONT_CHOICES = {"classic": "Times New Roman", "yahei": "苹方", "simsun": "宋体", "system": "电脑默认"}
    _FAMILIES = {"classic": ["Times New Roman", "Songti SC"], "yahei": ["PingFang SC"], "simsun": ["Songti SC"]}
    _FILES = ()
else:
    from bundled_fonts import FONT_CHOICES, FONT_DIR, FONT_FAMILIES, FONT_FILES
    _FAMILIES = {key: [family] for key, family in FONT_FAMILIES.items()}
    _FILES = [FONT_DIR / name for name in FONT_FILES]


def load_fonts():
    for path in _FILES:
        if QFontDatabase.addApplicationFont(str(path)) < 0:
            raise RuntimeError(f"无法加载内置字体：{path}")


def families(key):
    if key == "system":
        return [QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont).family()]
    return _FAMILIES[key]
