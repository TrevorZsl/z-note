"""打包和启动.bat 共用的入口。"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))     # 直接运行时也能找到 znote

from znote.__main__ import main

sys.exit(main())
