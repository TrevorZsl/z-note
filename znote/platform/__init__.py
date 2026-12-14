"""平台接口：同名函数在 windows.py 和 macos.py 各实现一份。"""
import sys

if sys.platform == "win32":
    from .windows import *  # noqa: F401,F403
elif sys.platform == "darwin":
    from .macos import *  # noqa: F401,F403
