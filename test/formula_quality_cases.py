# -*- coding: utf-8 -*-
"""公式质量规则用例（B1 裁决附加条件）：
  正例：合法单变量公式 b=2*f_m / eta=m^2/(2+m^2) → ok
  反例：伪装成单变量的常数式 x/x、x**0        → constant_like
  反例：裸常数 g=2 未声明                      → constant_like
  正例：常数式用 {expr, constant:true, notes}  → constant_declared
"""
import os
import random
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(PLUGIN, "tools"))

import formula_quality  # noqa: E402

CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-58s %s" % ("PASS" if ok else "FAIL", name, str(note)[:110]))


rng = random.Random(20261030)
cases = [
    ("合法单变量 b=2*f_m → ok", "b = 2*f_m", "ok"),
    ("合法单变量 eta=m²/(2+m²) → ok", "eta = m**2/(2 + m**2)", "ok"),
    ("伪装常数 x/x → constant_like", "y = x/x", "constant_like"),
    ("伪装常数 x**0 → constant_like", "y = x**0", "constant_like"),
    ("裸常数 g=2 未声明 → constant_like", "g = 2", "constant_like"),
    ("声明常数 → constant_declared",
     {"expr": "g = 2", "constant": True, "notes": "DSB 相干解调制度增益"}, "constant_declared"),
]
for name, raw, expected in cases:
    kind, why = formula_quality.analyse(raw, rng)
    check(name, kind == expected, "kind=%s（%s）" % (kind, why[:50]))

print("=" * 78)
print("共 %d 项检查，%d 项失败（公式质量规则）" % (CHECKS, len(FAILURES)))
if FAILURES:
    for name in FAILURES:
        print("  - " + name)
sys.exit(1 if FAILURES else 0)
