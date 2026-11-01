# -*- coding: utf-8 -*-
r"""golden 数值快照生成器（P0-R2）：逐条语料跑 op，把基准 JSON 打到 stdout。

用法（Mimosa 钩子口径：本脚本不落盘，由 shell 重定向写文件）：
    md test\golden 2>nul
    python tools/golden_gen.py 1> test/golden/ops_308.json

幂等：语料与取值口径不变时，连跑两次字节一致（键全排序、无时间戳/绝对路径/版本号）。
进度走 stderr，stdout 保持纯 JSON。
基准更新纪律（开工单 R2）：更新后提交时，必须在 commit/报告里逐字段说明
哪个 op / 哪个字段 / 旧值 / 新值 / 手算依据，并单独一个 commit。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from golden_lib import build_document, file_dumps  # noqa: E402


def main():
    try:
        # stdout 重定向落盘统一 LF：Windows 默认把 \n 翻成 CRLF，会与 git 的 LF
        # 归一化打架（每次 regen 都变成整文件行尾 diff 噪音）
        sys.stdout.reconfigure(newline="")
    except Exception:
        pass
    doc = build_document()
    sys.stdout.write(file_dumps(doc))
    counts = doc["counts"]
    sys.stderr.write("golden_gen：共 %d 条（op_default %d + op_seed %d + preset %d）\n"
                     % (counts["total"], counts["op_default"], counts["op_seed"],
                        counts["preset"]))


if __name__ == "__main__":
    main()
