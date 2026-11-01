#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""端到端用例（v1.4.0 B4）：通信原理期中卷两道计算题，只用 comm 内核的 op 求解。

口径（提示词-Trae-v1.4 §5）：只用 op，不许用 symbolic:evaluate 手工凑公式；
断言数值（不是断言 ok=true）。三个 op：comm:entropy / comm:rate_convert / comm:shannon，
字段名与 scripts/op_examples.json 的 comm 块示例一致。

题一：八进制系统，符号概率 1/4、1/4、1/8、1/8、1/16×4，Rb=11000 b/s；
      1 小时 720 个错误码元 → H=2.75 bit/符号、Rs=3666.67 Baud、Pe=5.4545e-5。
题二：黑白电视每幅 2×10^5 像素、每像素 32 等概亮度级、每分钟 60 幅、S/N=31
      → 每幅 10^6 bit、信息速率 1 Mbit/s、最小带宽 200 kHz。

跑法：python test/e2e_comm_midterm.py   （退出码 0=全过，1=有失败）
"""

import json
import math
import os
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), "scripts")

CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-58s %s" % ("PASS" if ok else "FAIL", name, str(note)[:100]))


def run_op(op, spec):
    """调 comm 内核单个 op（子进程契约：stdout 恰一个 JSON）。"""
    payload = dict(spec)
    payload["op"] = op
    proc = subprocess.run([sys.executable, os.path.join(SCRIPTS, "comm.py"),
                           "--spec-json", json.dumps(payload, ensure_ascii=False)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    lines = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()]
    if len(lines) != 1:
        raise RuntimeError("comm.py stdout 不是单个 JSON（%d 行）" % len(lines))
    value = json.loads(lines[0])
    if not value.get("ok"):
        raise RuntimeError("comm:%s 报错：%s" % (op, str(value.get("error"))[:160]))
    failed = [c for c in value.get("checks", []) if not c.get("pass")]
    if failed:
        raise RuntimeError("comm:%s 复核未过：%s" % (op, json.dumps(failed, ensure_ascii=False)[:160]))
    return value.get("data") or {}


def near(actual, expect, rel=1e-9):
    return abs(actual - expect) <= rel * max(abs(expect), 1e-300)


print("=" * 70)
print("题一：八进制系统（M=8），信源熵 / 码元速率 / 误码率")
print("=" * 70)
probs1 = [0.25, 0.25, 0.125, 0.125, 0.0625, 0.0625, 0.0625, 0.0625]
d = run_op("entropy", {"probs": probs1})
h1 = d["h_bit"]
check("题一·熵：comm:entropy → H=2.75 bit/符号", near(h1, 2.75), "H=%.10g" % h1)

d = run_op("rate_convert", {"m": 8, "rb": 11000.0})
rs1 = d["rs"]
check("题一·码元速率：comm:rate_convert(m=8, rb=11000) → Rs=3666.67 Baud",
      near(rs1, 11000.0 / 3.0), "Rs=%.6g Baud（11000/log2(8)）" % rs1)

d = run_op("rate_convert", {"m": 8, "rs": 11000.0 / 3.0, "errors": 720, "t_s": 3600.0})
pe1 = d["pe"]
check("题一·误码率：comm:rate_convert(errors=720, t=3600s) → Pe=5.4545e-5",
      near(pe1, 720.0 / ((11000.0 / 3.0) * 3600.0)), "Pe=%.6g（720/(Rs·3600)）" % pe1)

print("=" * 70)
print("题二：黑白电视图像（32 级等概），信息量 / 信息速率 / 最小带宽")
print("=" * 70)
d = run_op("entropy", {"probs": [1.0 / 32] * 32})
h2 = d["h_bit"]
check("题二·每符号熵：comm:entropy(32 等概) → H=5 bit/亮度级", near(h2, 5.0), "H=%.10g" % h2)

pixels = 2e5
frames_per_s = 60.0 / 60.0
info_per_frame = pixels * h2
rate2 = info_per_frame * frames_per_s
check("题二·每幅信息量：2×10⁵ × H(5) = 10⁶ bit（op 输出组装题设像素数）",
      near(info_per_frame, 1e6), "每幅=%.6g bit" % info_per_frame)
check("题二·信息速率：1e6 bit/幅 × 1 幅/s = 1 Mbit/s", near(rate2, 1e6),
      "R=%.6g bit/s" % rate2)

d = run_op("shannon", {"b_hz": 2e5, "snr": 31.0})
cap = d["capacity_bps"]
check("题二·香农容量：comm:shannon(B=200kHz, S/N=31) → C=1 Mbit/s",
      near(cap, 1e6), "C=B·log2(32)=%.6g bit/s" % cap)
check("题二·最小带宽判定：C(200kHz) == 信息速率（信道恰可承载）",
      near(cap, rate2), "C=%.6g == R=%.6g" % (cap, rate2))
d2 = run_op("shannon", {"b_hz": 199999.0, "snr": 31.0})
check("题二·最小带宽机械证明：B=199999Hz → C<1e6（严格单调 ⇒ 200kHz 是最小值）",
      d2["capacity_bps"] < 1e6, "C(199999)=%.6g < 1e6" % d2["capacity_bps"])

print("=" * 70)
print("E2E 通信期中：共 %d 项断言，失败 %d 项" % (CHECKS, len(FAILURES)))
for f in FAILURES:
    print("  失败：%s" % f)
sys.exit(1 if FAILURES else 0)
