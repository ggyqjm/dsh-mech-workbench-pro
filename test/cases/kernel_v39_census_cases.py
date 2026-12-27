#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v3.9 内核普查新增算子/修复回归：线路码、Huffman、部分响应、非相干、循环码、
FIR 四类型、8051/STC8H 定时初值、Shockley 整流纹波、介质填充谐振腔。"""
import json
import math
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPTS = os.path.join(ROOT, "scripts")
ENV = {**os.environ, "PYTHONPATH": os.path.join(ROOT, ".pylibs")}
CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-68s %s" % ("PASS" if ok else "FAIL", name, str(note)[:96]))


def close(a, b, rel=1e-9, abs_=1e-12):
    return abs(float(a) - float(b)) <= max(abs_, rel * max(abs(float(b)), 1e-300))


def run(kernel, spec):
    proc = subprocess.run(
        [sys.executable, os.path.join(SCRIPTS, kernel + ".py"), "--spec-json",
         json.dumps(spec, ensure_ascii=False)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=ENV)
    lines = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()]
    if len(lines) != 1:
        return {"ok": False, "error": "stdout 非单 JSON: %r" % (proc.stdout or proc.stderr)[:160]}
    return json.loads(lines[0])


def data(kernel, spec):
    out = run(kernel, spec)
    return out.get("data") if out.get("ok") else None


def checks_ok(out):
    return bool(out.get("ok")) and all(c.get("pass") is not False for c in out.get("checks", []))


print("== v3.9 内核普查新增算子/修复回归 ==")

# 1. HDB3：经典教材连零替换 000V / B00V + 连零≤3
out = run("comm", {"op": "line_code", "code": "hdb3",
                   "bits": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0], "rb_bps": 1000})
d = out.get("data") or {}
check("line_code HDB3 符号序列（1→+，4 连零奇偶替换）",
      out["ok"] and d.get("symbols") == [1, 0, 0, 0, 1, -1, 0, 0, 0, -1] and checks_ok(out),
      "symbols=%s" % d.get("symbols"))
out = run("comm", {"op": "line_code", "code": "manchester",
                   "bits": [1, 0, 1, 1], "rb_bps": 1000})
check("line_code Manchester 中点必跳变且主瓣 2Rb=2000 Hz",
      checks_ok(out) and out["data"].get("main_lobe_bw_hz") == 2000.0,
      "bw=%s" % (out.get("data") or {}).get("main_lobe_bw_hz"))
for code in ("ami", "diff_manchester", "cmi", "nrz"):
    out = run("comm", {"op": "line_code", "code": code, "bits": [1, 0, 1, 1, 0, 1]})
    check("line_code %s 自检通过" % code, checks_ok(out))

# 2. Huffman：L=Σp·l=2.2 bit，H=2.121928，Kraft=1
out = run("comm", {"op": "huffman", "probs": [0.4, 0.2, 0.2, 0.1, 0.1],
                   "symbols": ["A", "B", "C", "D", "E"]})
d = out.get("data") or {}
L_exp = 0.4 * 2 + 0.2 * 2 + 0.2 * 2 + 0.1 * 3 + 0.1 * 3
H_exp = -sum(p * math.log2(p) for p in [0.4, 0.2, 0.2, 0.1, 0.1])
check("huffman 平均码长 L=2.2 bit 与独立手算一致",
      out["ok"] and close(d.get("avg_length_bit"), L_exp, 1e-12), "L=%s" % d.get("avg_length_bit"))
check("huffman 熵 H=2.121928 与闭式一致",
      close(d.get("entropy_bit"), H_exp, 1e-12), "H=%s" % d.get("entropy_bit"))
check("huffman Kraft=1 且 checks 全过", checks_ok(out) and close(d.get("kraft_sum"), 1.0, 1e-12),
      "Kraft=%s" % d.get("kraft_sum"))

# 3. 部分响应 duobinary / modified duobinary 编解码与带宽减半
bits = [1, 0, 1, 1, 0, 0, 1]
out = run("comm", {"op": "partial_response", "kind": "duobinary", "bits": bits, "rb_bps": 1000})
d = out.get("data") or {}
check("duobinary y_n=b_n+b_{n−1}: [1,1,1,2,1,0,1]",
      out["ok"] and d.get("levels") == [1, 1, 1, 2, 1, 0, 1] and d.get("decoded_bits") == bits,
      "levels=%s" % d.get("levels"))
check("duobinary Rb=1000 → B=Rb/2=500 Hz（2 bps/Hz）",
      close(d.get("bandwidth_hz"), 500.0, 1e-12) and checks_ok(out),
      "B=%s" % d.get("bandwidth_hz"))
out = run("comm", {"op": "partial_response", "kind": "modified_duobinary", "bits": bits})
d = out.get("data") or {}
check("modified duobinary y_n=b_n−b_{n−1}: [1,−1,1,0,−1,0,1]",
      out["ok"] and d.get("levels") == [1, -1, 1, 0, -1, 0, 1] and d.get("decoded_bits") == bits,
      "levels=%s" % d.get("levels"))

# 4. 非相干误码率三个闭式
for scheme, factor in (("2ask", 4.0), ("2fsk", 2.0), ("2dpsk", 1.0)):
    r = 10.0
    out = run("comm", {"op": "noncoherent", "scheme": scheme, "r": r})
    d = out.get("data") or {}
    pe_exp = 0.5 * math.exp(-r / factor)
    check("noncoherent %s Pe=½e^(−r/%.0f) 闭式一致" % (scheme, factor),
          out["ok"] and close(d.get("pe_bit"), pe_exp, 1e-12) and checks_ok(out),
          "Pe=%.6g" % (d.get("pe_bit") or -1))

# 5. 循环码 (7,4) g=1101：codeword=1011100；单错纠正
out = run("comm", {"op": "cyclic_code", "bits": [1, 0, 1, 1], "g": [1, 1, 0, 1],
                   "received": [1, 0, 0, 1, 1, 0, 0]})
d = out.get("data") or {}
check("cyclic_code (7,4) 系统码 1011→1011100",
      out["ok"] and d.get("codeword") == [1, 0, 1, 1, 1, 0, 0],
      "codeword=%s" % d.get("codeword"))
check("cyclic_code 单错第 2 位纠正还原码字且 checks 全过",
      checks_ok(out) and d.get("error_position") == 2
      and d.get("corrected_codeword") == [1, 0, 1, 1, 1, 0, 0],
      "pos=%s corrected=%s" % (d.get("error_position"), d.get("corrected_codeword")))

# 6. FIR 窗函数四类型
specs = [
    ("lowpass", {"fs": 8000, "fc": 1000, "n_taps": 31}),
    ("highpass", {"fs": 8000, "fc": 1500, "n_taps": 31}),
    ("bandpass", {"fs": 8000, "fc": 1000, "fc2": 2500, "n_taps": 61}),
    ("bandstop", {"fs": 8000, "fc": 1000, "fc2": 2500, "n_taps": 61}),
]
for ft, ps in specs:
    spec = {"op": "filter_design", "mode": "fir", "filter_type": ft, "window": "hamming", **ps}
    out = run("signal", spec)
    check("filter_design FIR %s 响应/线性相位 checks 全过" % ft,
          checks_ok(out) and out.get("data", {}).get("filter_type") == ft)

# v3.9 起 IIR 非低通由 audit-b 内核补全（不再报不支持），校验高通锚点与回代
out = run("signal", {"op": "filter_design", "mode": "iir", "fs": 8000, "fc": 1500,
                     "filter_type": "highpass", "order": 4})
d = out.get("data") or {}
check("filter_design IIR highpass 已实现（response/filter_type=highpass，checks 全过）",
      out.get("ok") and checks_ok(out) and d.get("response") == "highpass"
      and d.get("filter_type") == "highpass",
      "response=%s err=%s" % (d.get("response"), str(out.get("error", ""))[:50]))

# 7. 8051/STC8H 定时初值 vs STM32 ARR 口径
out = run("mcu", {"op": "timer_config", "f_clk_hz": 12000000, "prescaler": 12,
                  "bits": 16, "t_target_s": 0.05, "mode": "initial"})
d = out.get("data") or {}
check("timer_config initial 16 位 12MHz/12 50ms → 初值 15536",
      out["ok"] and d.get("counts") == 15536 and close(d.get("period_s"), 0.05, 1e-12),
      "counts=%s period=%s" % (d.get("counts"), d.get("period_s")))
out = run("mcu", {"op": "timer_config", "f_clk_hz": 12000000, "prescaler": 12,
                  "bits": 16, "t_target_s": 0.05, "mode": "arr"})
d = out.get("data") or {}
check("timer_config arr 同条件 → ARR=49999（周期=(counts+1)·pre/f）",
      out["ok"] and d.get("counts") == 49999 and close(d.get("period_s"), 0.05, 1e-12),
      "counts=%s" % d.get("counts"))

# 8. Shockley 软导通整流纹波复核不再误报
for model in ("ideal", "piecewise", "shockley"):
    out = run("ee", {"op": "rectifier", "type": "full", "v_rms": 12, "f_mains": 50,
                     "c": 2200e-6, "i_load": 0.5, "diode_model": model})
    check("rectifier %s 纹波电荷积分复核 checks 全过" % model, checks_ok(out))
out = run("ee", {"op": "rectifier", "type": "full", "v_rms": 12, "f_mains": 50,
                 "c": 2200e-6, "i_load": 0.5, "diode_model": "shockley"})
d = out.get("data") or {}
check("rectifier shockley 导通角 122.4°（软导通，不能套硬导通 T−t_charge）",
      out["ok"] and 120.0 < d.get("conduction_angle_deg", 0) < 125.0,
      "angle=%.2f" % (d.get("conduction_angle_deg") or -1))

# 9. 介质填充谐振腔 eps_r 改变谐振频率 1/√eps_r
out1 = run("em", {"op": "cavity", "a": 0.1, "b": 0.08, "d": 0.05, "m": 1, "n": 0, "p": 1,
                  "kind": "te", "eps_r": 1.0})
out2 = run("em", {"op": "cavity", "a": 0.1, "b": 0.08, "d": 0.05, "m": 1, "n": 0, "p": 1,
                  "kind": "te", "eps_r": 2.25})
f1 = (out1.get("data") or {}).get("f_mnp_hz")
f2 = (out2.get("data") or {}).get("f_mnp_hz")
check("cavity eps_r=2.25 谐振频率降为 1/1.5（f∝1/√eps_r）",
      out1.get("ok") and out2.get("ok") and f1 and f2 and close(f1 / f2, 1.5, 1e-9),
      "f1/f2=%.9f" % ((f1 / f2) if f1 and f2 else 0.0))

# 10. 所有新算子/新知识点示例与分支种子在 op_examples 中可跑通
print("\n== v3.9 回归汇总：%d 项，失败 %d ==" % (CHECKS, len(FAILURES)))
if FAILURES:
    for name in FAILURES:
        print("  FAILED:", name)
    sys.exit(1)
sys.exit(0)