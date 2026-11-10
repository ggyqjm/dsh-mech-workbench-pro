#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B3：59 类符号注册表用例（程序化断言 + 校样图）。"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import sch_symbol_sheet as sheet  # noqa: E402


def main():
    failures = sheet.self_check()
    for item in failures:
        print("FAIL " + item)
    if not failures:
        print("PASS 59 类国标符号 / 13 P1 插槽 / 6 方向校样")
    paths = sheet.render_sheets()
    for path in paths:
        print("SHEET %s" % path)
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
