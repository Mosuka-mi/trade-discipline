"""支持 `python -m trade_discipline`：免安装也能跑，用于验证 src 布局。"""

import sys

from trade_discipline.cli import main

if __name__ == "__main__":
    sys.exit(main())
