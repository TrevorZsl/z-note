"""z-note 的 Qt 版本。平台设置必须早于 QApplication。"""
import os
import sys

if sys.platform == "win32":
    # 坐标和尺寸按物理像素保存，由 uiDpi 自行换算。
    os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "0"
    # GDI 字宽与旧版逐字相同，换行位置才不会变。
    os.environ.setdefault("QT_QPA_PLATFORM", "windows:fontengine=gdi")
