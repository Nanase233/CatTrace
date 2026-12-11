"""让 ``python -m modules.detect 图片路径`` 能直接跑。"""

from . import _cli

if __name__ == "__main__":
    raise SystemExit(_cli())
