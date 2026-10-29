# -*- coding: utf-8 -*-
"""假键扫描：遍历运行时全部 op，各传一个不存在的键，断言 warnings 非空。

用法：
    python tools/bogus_sweep.py

口径：
  * 运行时 op 清单直接来自七个分析内核的 OPS 字典
    （ee / semi / signal / rf / symbolic / comm / mcu），
    不写死数字——新增 op 自动进扫描。
  * 假键走与 dispatch 完全相同的 `_unknown_key_warnings`（dispatch 在调用 op 前就是
    用它把告警写进 Result.warnings），所以这里断言的是真实生效的机制。
  * 任何 op 不告警 → 打印「未告警清单」并以 exit 1 结束（不许蒙混过关）。
"""
import json
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HERE)
SCRIPTS = os.path.join(PLUGIN, "scripts")
sys.path.insert(0, SCRIPTS)

import comm  # noqa: E402
import ee  # noqa: E402
import mcu  # noqa: E402
import rf  # noqa: E402
import semi  # noqa: E402
import signal as signal_kernel  # noqa: E402
import symbolic  # noqa: E402

KERNELS = [
    ("ee", ee),
    ("semi", semi),
    ("signal", signal_kernel),
    ("rf", rf),
    ("symbolic", symbolic),
    ("comm", comm),
    ("mcu", mcu),
]

BOGUS_KEY = "bogus_key"


def main():
    scanned = 0
    warned = 0
    missing = []
    sample = {}
    for label, module in KERNELS:
        for op in sorted(module.OPS):
            scanned += 1
            warnings = module._unknown_key_warnings({"op": op, BOGUS_KEY: 123}, op)
            if warnings:
                warned += 1
                if not sample:
                    sample = {"kernel": label, "op": op, "warning": warnings[0]}
            else:
                missing.append("%s:%s" % (label, op))
    print("假键扫描：扫描 %d / 告警 %d" % (scanned, warned))
    print("内核分布：%s" % "、".join("%s %d" % (label, len(module.OPS))
                                    for label, module in KERNELS))
    if sample:
        print("示例告警：%s::%s → %s" % (sample["kernel"], sample["op"], sample["warning"]))
    if missing:
        print("未告警清单（%d）：" % len(missing))
        for item in missing:
            print("  - " + item)
        return 1
    if scanned == 0:
        print("零扫描：没有发现任何 op（exit 1）")
        return 1
    print("结论：全部 %d 个 op 对未知键都会告警" % scanned)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
