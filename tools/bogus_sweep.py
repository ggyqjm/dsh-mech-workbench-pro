# -*- coding: utf-8 -*-
"""假键扫描：遍历运行时全部 op，各传一个不存在的键，断言 warnings 非空。

用法：
    python tools/bogus_sweep.py

口径：
  * 运行时 op 清单从各内核 `--list-ops` 实测汇总（含 concept），不写死数字——
    新增 op 自动进扫描（v1.3 起 222 + 3 concept = 225）。
  * 假键走与 dispatch 完全相同的 `_unknown_key_warnings`（dispatch 在调用 op 前就是
    用它把告警写进 Result.warnings），所以这里断言的是真实生效的机制。
  * 任何 op 不告警 → 打印「未告警清单」并以 exit 1 结束（不许蒙混过关）。
"""
import json
import os
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HERE)
SCRIPTS = os.path.join(PLUGIN, "scripts")
sys.path.insert(0, SCRIPTS)

import analog  # noqa: E402
import comm  # noqa: E402
import concept  # noqa: E402
import digital  # noqa: E402
import dsp  # noqa: E402
import ee  # noqa: E402
import em  # noqa: E402
import hf  # noqa: E402
import ic  # noqa: E402
import mcu  # noqa: E402
import process  # noqa: E402
import rf  # noqa: E402
import semi  # noqa: E402
import symbolic  # noqa: E402

# scripts/signal.py 与标准库重名；subprocess 等标准库已在 import 时把 stdlib signal
# 放进 sys.modules，直接 import 会拿到 stdlib。这里按文件路径强制加载内核。
import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location("mech_signal_kernel",
                                               os.path.join(SCRIPTS, "signal.py"))
signal_kernel = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(signal_kernel)

# 内核名 → (脚本文件, 模块)：op 清单走 --list-ops（模块只用于取告警函数）
KERNELS = [
    ("ee", "ee.py", ee),
    ("semi", "semi.py", semi),
    ("signal", "signal.py", signal_kernel),
    ("rf", "rf.py", rf),
    ("symbolic", "symbolic.py", symbolic),
    ("comm", "comm.py", comm),
    ("mcu", "mcu.py", mcu),
    ("concept", "concept.py", concept),
    ("em", "em.py", em),
    ("dsp", "dsp.py", dsp),
    ("analog", "analog.py", analog),
    ("process", "process.py", process),
    ("digital", "digital.py", digital),
    ("ic", "ic.py", ic),
    ("hf", "hf.py", hf),
]

BOGUS_KEY = "bogus_key"


def list_ops(file):
    """跑 `python scripts/<file> --list-ops`，返回 op 名列表。"""
    path = os.path.join(SCRIPTS, file)
    proc = subprocess.run([sys.executable, "-X", "utf8", path, "--list-ops"],
                          cwd=PLUGIN, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120,
                          env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"})
    names = []
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except Exception:
            continue
        if isinstance(item, dict) and item.get("op"):
            names.append(item["op"])
    return names


def main():
    scanned = 0
    warned = 0
    missing = []
    sample = {}
    distribution = []
    for label, file, module in KERNELS:
        ops = list_ops(file)
        distribution.append((label, len(ops)))
        for op in ops:
            scanned += 1
            warnings = module._unknown_key_warnings({"op": op, BOGUS_KEY: 123}, op)
            if warnings:
                warned += 1
                if not sample:
                    sample = {"kernel": label, "op": op, "warning": warnings[0]}
            else:
                missing.append("%s:%s" % (label, op))
    print("假键扫描：扫描 %d / 告警 %d" % (scanned, warned))
    print("内核分布：%s" % "、".join("%s %d" % (label, count)
                                    for label, count in distribution))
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
