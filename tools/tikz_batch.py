#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B19-3 三张对照（G1/G12/G17）的批跑入口。

验收逻辑全部在 test/cases/tikz_cases.py（SVG oracle 门 + 三条硬断言 +
门 D 尺寸/空白 + too-dense 出口）；本文件只是薄壳，不再自带判据。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "test" / "cases"))

import tikz_cases  # noqa: E402


def main(argv):
    return tikz_cases.main(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
