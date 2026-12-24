#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v3.8.8 独立解析对账门：连续卷积因果截断、AM 调制指数别名、PLL 频率合成。

跑法：python test/cases/kernel_v388_cases.py   （退出码 0=全过）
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
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)

CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-64s %s" % ("PASS" if ok else "FAIL", name, str(note)[:90]))


def close(a, b, rel=1e-6, abs_=1e-9):
    return abs(float(a) - float(b)) <= max(abs_, rel * max(abs(float(b)), 1e-300))


def run(kernel, spec):
    proc = subprocess.run(
        [sys.executable, os.path.join(SCRIPTS, kernel + ".py"), "--spec-json",
         json.dumps(spec, ensure_ascii=False)],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    lines = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()]
    if len(lines) != 1:
        return {"ok": False, "error": "stdout 不是单 JSON（%d 行）" % len(lines)}
    try:
        return json.loads(lines[0])
    except Exception as exc:
        return {"ok": False, "error": "JSON 解析失败：%s" % exc}


def ok_data(name, kernel, spec, warn=False):
    out = run(kernel, spec)
    if not out.get("ok"):
        check(name, False, "内核报错：%s" % str(out.get("error"))[:100])
        return None
    bad = [c for c in out.get("checks", []) if not c.get("pass")]
    if bad:
        check(name, False, "checks 未过：%s" % json.dumps(bad, ensure_ascii=False)[:100])
        return None
    if (not warn) and out.get("warnings"):
        check(name, False, "意外告警：%s" % str(out.get("warnings"))[:100])
        return None
    return out.get("data") or {}


def expect_err(name, kernel, spec, needle):
    out = run(kernel, spec)
    good = (not out.get("ok")) and needle.lower() in str(out.get("error", "")).lower()
    check(name, good, out.get("error", "") if not good else "按预期报错")


# ---------------- 1. 连续卷积：默认因果截断 ----------------
base = {"op": "convolution", "mode": "continuous", "expr": "exp(-t)",
        "h_expr": "exp(-2*t)", "t_min": 0, "t_max": 5, "taus": [0, 0.5, 1, 2]}
d = ok_data("conv 连续默认因果可算", "signal", base, warn=True)
if d:
    check("conv 默认 causal_x/causal_h=true", d.get("causal_x") is True and d.get("causal_h") is True,
          str((d.get("causal_x"), d.get("causal_h"))))
    y = d.get("y") or []
    # 解析：y(t)=∫0^t e^{-τ}e^{-2(t-τ)}dτ=e^{-t}-e^{-2t}（t=0 处为阶跃边界，积分近似允许 1e-3）
    ana = [math.exp(-t) - math.exp(-2 * t) for t in (0.5, 1, 2)]
    check("conv 因果卷积 t=0 接近 0", abs(y[0]) < 1e-3, "y(0)=%g" % y[0])
    for i, t in enumerate((0.5, 1, 2), start=1):
        check("conv 因果解析 t=%g" % t, close(y[i], ana[i - 1], 2e-3, 1e-4),
              "y=%.7f 解析=%.7f" % (y[i], ana[i - 1]))

dfalse = dict(base, causal_h=False, causal_x=True)
d2 = ok_data("conv causal_h=false 可算", "signal", dfalse, warn=True)
if d2:
    y2 = d2.get("y") or []
    ana2 = [math.exp(-2 * t) * (math.exp(5) - 1) for t in (0, 0.5, 1, 2)]
    for i, t in enumerate((0, 0.5, 1, 2)):
        check("conv 非因果解析 t=%g" % t, close(y2[i], ana2[i], 1e-4, 1e-4),
              "y=%.6f 解析=%.6f" % (y2[i], ana2[i]))
    check("conv h 非因果时仍截断 x<0", abs(y2[0] - (math.exp(5) - 1)) < 0.1, "y(0)=%g" % y2[0])

expect_err("conv causal_h 非法字符串报错", "signal", dict(base, causal_h="maybe"), "causal")

# ---------------- 2. AM 调制指数 m / mod_index ----------------
am = ok_data("AM 直接给 m 可算", "comm", {"op": "modulation", "kind": "am", "ac": 2, "m": 1, "fm": 1000})
if am:
    check("AM m=1 调制指数", close(am.get("m"), 1.0), str(am.get("m")))
    check("AM m=1 η=1/3", close(am.get("eta"), 1 / 3), str(am.get("eta")))
    check("AM m=1 总功率 3W", close(am.get("total_power_w"), 3.0), str(am.get("total_power_w")))
    check("AM 带宽 2fm=2000Hz", close(am.get("bw_hz"), 2000.0), str(am.get("bw_hz")))

ami = ok_data("AM 给 mod_index 别名可算", "comm", {"op": "modulation", "kind": "am", "ac": 2, "mod_index": 0.5, "fm": 1000})
if ami:
    check("AM mod_index=0.5 → am=1", close(ami.get("m"), 0.5) and close(ami.get("eta"), 0.25 / 2.25), str(ami.get("m")))

expect_err("AM am 与 m 冲突报错", "comm",
           {"op": "modulation", "kind": "am", "ac": 2, "am": 1, "m": 1, "fm": 1000}, "冲突")
expect_err("AM m 与 mod_index 冲突报错", "comm",
           {"op": "modulation", "kind": "am", "ac": 2, "m": 0.5, "mod_index": 0.8, "fm": 1000}, "不相等")
expect_err("AM m<0 报错", "comm",
           {"op": "modulation", "kind": "am", "ac": 2, "m": -0.2, "fm": 1000}, "m")

# ---------------- 3. rf:pll 频率合成 ----------------
p1 = ok_data("PLL 整数分频可算", "rf", {"op": "pll", "f_ref_hz": 10e6, "r": 10, "n": 2400})
if p1:
    check("PLL f_comp=1MHz", close(p1.get("f_comp_hz"), 1e6), str(p1.get("f_comp_hz")))
    check("PLL f_out=2.4GHz", close(p1.get("f_out_hz"), 2.4e9), str(p1.get("f_out_hz")))
    check("PLL step=1MHz", close(p1.get("step_hz"), 1e6), str(p1.get("step_hz")))
    check("PLL 整数分频分辨率=1MHz", close(p1.get("resolution_hz"), 1e6), str(p1.get("resolution_hz")))

p2 = ok_data("PLL 分数分频可算", "rf", {"op": "pll", "f_ref_hz": 10e6, "r": 10, "n": 2400,
                                           "frac_num": 1, "frac_den": 4})
if p2:
    check("PLL 分数 f_out=2.40025GHz", close(p2.get("f_out_hz"), 2.40025e9), str(p2.get("f_out_hz")))
    check("PLL 分数 resolution=250kHz", close(p2.get("resolution_hz"), 250e3), str(p2.get("resolution_hz")))
    check("PLL 分数 n_eff=2400.25", close(p2.get("n_eff"), 2400.25), str(p2.get("n_eff")))

p3 = ok_data("PLL 目标频率反解可算", "rf", {"op": "pll", "f_ref_hz": 10e6, "r": 10,
                                              "f_out_hz": 2400000123.0})
if p3:
    check("PLL 反解 N=2400", p3.get("n") == 2400, str(p3.get("n")))
    check("PLL 反解实际 f_out=2.4GHz", close(p3.get("f_out_hz"), 2.4e9), str(p3.get("f_out_hz")))
    check("PLL 反解误差=-123Hz", close(p3.get("error_hz"), -123.0), str(p3.get("error_hz")))
    check("PLL 反解误差 ≤ f_comp/2", abs(p3.get("error_hz")) <= p3.get("f_comp_hz") / 2 + 1e-6,
          str(p3.get("error_hz")))

p4 = ok_data("PLL VCO 越界告警可算", "rf", {"op": "pll", "f_ref_hz": 10e6, "r": 10, "n": 100,
                                              "f_range_hz": [101e6, 6000e6]}, warn=True)
if p4:
    check("PLL 越界 in_range=false", p4.get("in_range") is False, str(p4.get("in_range")))
    out4 = run("rf", {"op": "pll", "f_ref_hz": 10e6, "r": 10, "n": 100, "f_range_hz": [101e6, 6000e6]})
    check("PLL 越界产生 warning", bool(out4.get("warnings")), str(out4.get("warnings"))[:80])

expect_err("PLL 分数分子 ≥ 分母报错", "rf",
           {"op": "pll", "f_ref_hz": 10e6, "r": 10, "n": 2400, "frac_num": 5, "frac_den": 4}, "frac")
p5 = ok_data("PLL 同时给一致的 n 与 f_out_hz 可算", "rf",
             {"op": "pll", "f_ref_hz": 10e6, "r": 10, "n": 2400, "f_out_hz": 2.4e9})
if p5:
    check("PLL n+f_out 一致时 f_out=2.4GHz", close(p5.get("f_out_hz"), 2.4e9), str(p5.get("f_out_hz")))
expect_err("PLL n 与 f_out_hz 不一致报错", "rf",
           {"op": "pll", "f_ref_hz": 10e6, "r": 10, "n": 100, "f_out_hz": 2.4e9}, "不一致")

print("\n%d checks, %d failures" % (CHECKS, len(FAILURES)))
if FAILURES:
    print("FAILED:", ", ".join(FAILURES))
sys.exit(1 if FAILURES else 0)
