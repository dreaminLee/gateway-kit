"""测试包：把 src 加入导入路径，让 `python3 -m unittest discover -s tests` 可直接运行。"""

import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))