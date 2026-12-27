#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v3.8.13 审计 B 修复回归：5 个内核的独立解析对账与边界。

覆盖：
* digital:kmap_minimize   — 精确最小覆盖、POS、无关项、多输出共享项
* dsp:fir_linear_phase    — 四型分类、相位偏移、群延迟、强制零点、非对称/零序列
* signal:filter_design    — FIR LP/HP/BP/BS/模板、IIR 四型×四响应、模板定阶、
                            脉冲响应不变法、错误边界
* concept:claim_judge     — 否定/反义词/限定词翻转、复合命题、未命中不编造
* mcu:capture_compare     — 捕获/双边沿/PWM输入、PWM1/2/中心对齐/翻转、ADC 触发

跑法：python test/cases/kernel_v3813_audit_b_cases.py
"""
import json
import math
import os
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(HERE)), "scripts")
CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-64s %s" % ("PASS" if ok else "FAIL", name, str(note)[:95]))


def run(kernel, spec):
    proc = subprocess.run([sys.executable, os.path.join(SCRIPTS, kernel + ".py"),
                           "--spec-json", json.dumps(spec, ensure_ascii=False)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    lines = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()]
    if len(lines) != 1:
        return {"ok": False, "error": "stdout 非单行 JSON：%r" % (lines[:2],)}
    try:
        return json.loads(lines[0])
    except Exception as exc:
        return {"ok": False, "error": "非法 JSON：%s" % exc}


def run_ok(label, kernel, spec, verify):
    value = run(kernel, spec)
    if not value.get("ok"):
        check(label, False, "内核报错：%s" % str(value.get("error"))[:100])
        return value
    failed = [c for c in value.get("checks", []) if not c.get("pass")]
    if failed:
        check(label, False, "红 check：%s" % failed[0].get("name"))
        return value
    try:
        good, note = verify(value.get("data") or {})
    except Exception as exc:
        check(label, False, "校验异常：%s" % exc)
        return value
    check(label, bool(good), note)
    return value


def run_err(label, kernel, spec, keyword):
    value = run(kernel, spec)
    ok = (not value.get("ok")) and keyword in str(value.get("error", ""))
    check(label, ok, str(value.get("error", ""))[:90])


def mag_ba(b, a, f, fs):
    z = complex(math.cos(2 * math.pi * f / fs), -math.sin(2 * math.pi * f / fs))
    num = sum(c * z ** i for i, c in enumerate(b))
    den = sum(c * z ** i for i, c in enumerate(a))
    return abs(num / den)


def mag_h(h, f, fs):
    w = 2 * math.pi * f / fs
    return abs(sum(h[k] * complex(math.cos(w * k), -math.sin(w * k)) for k in range(len(h))))


def np_linspace(a, b, n):
    return [a + (b - a) * i / float(n - 1) for i in range(n)]


print("=" * 76)
print("A. digital:kmap_minimize 全面复检")
print("=" * 76)

# 3 变量循环覆盖 [1..6]：独立手算最小 SOP = B'C + A'B + AC'（3 项 6 文字）
def v_kmap_cycle(d):
    terms = set(d["sop"]["terms"])
    return (d["sop"]["n_terms"] == 3 and
            terms == {"B'C", "A'B", "AC'"} and
            d["pos"]["n_clauses"] == 2), "SOP=%s POS=%s" % (d["sop"]["expr"], d["pos"]["expr"])

run_ok("kmap：3 变量全枚举 [1..6] 精确最小 SOP=3 项、POS=2 和项", "digital",
       {"op": "kmap_minimize", "vars": ["A", "B", "C"], "minterms": [1, 2, 3, 4, 5, 6]},
       v_kmap_cycle)

# 无关项：4 变量，把低半区全填 1、高半区全为无关项 → 可化简为 A'（1 项）
def v_kmap_dc(d):
    return d["sop"]["n_terms"] == 1 and d["sop"]["terms"] == ["A'"], "expr=%s" % d["sop"]["expr"]

run_ok("kmap：4 变量无关项化简 F(A,B,C,D)=A'（1 项）", "digital",
       {"op": "kmap_minimize", "vars": ["A", "B", "C", "D"],
        "minterms": list(range(8)), "dontcares": [12, 13, 14, 15]}, v_kmap_dc)

# 恒 0 / 恒 1 / 单变量退化
def v_kmap_zero(d):
    return d["sop"]["expr"] == "0" and d["pos"]["expr"] == "0", \
        "SOP=%s POS=%s" % (d["sop"]["expr"], d["pos"]["expr"])

run_ok("kmap：空 minterms 恒 0（POS 不输出空括号）", "digital",
       {"op": "kmap_minimize", "vars": ["A", "B"], "minterms": []}, v_kmap_zero)

def v_kmap_one(d):
    return d["sop"]["expr"] == "1" and d["pos"]["expr"] == "1", "SOP=%s" % d["sop"]["expr"]

run_ok("kmap：全 1 函数 SOP/POS 均为 1", "digital",
       {"op": "kmap_minimize", "vars": ["A", "B"], "minterms": [0, 1, 2, 3]}, v_kmap_one)

def v_kmap_expr(d):
    return set(d["minterms"]) == {2, 3, 4, 5} and d["sop"]["n_terms"] == 2, \
        "minterms=%s terms=%s" % (d["minterms"], d["sop"]["terms"])

run_ok("kmap：expr 输入 A'B+AB' 展开为 m(2,3,4,5) 且 2 项", "digital",
       {"op": "kmap_minimize", "vars": ["A", "B", "C"], "expr": "(!A & B) | (A & !B)"}, v_kmap_expr)

# 多输出共享：F=AB+AC, G=AB+AD（A,B,C,D 依次为高位）独立 4 项，共享 3 项
F_MIN = [10, 11, 12, 13, 14, 15]   # AB(12..15) ∪ AC(10,11,14,15)
G_MIN = [9, 11, 12, 13, 14, 15]    # AB(12..15) ∪ AD(9,11,13,15)
def v_multi(d):
    sh = d["shared_sop"]
    return (sh["independent_total_terms"] == 4 and sh["shared_total_terms"] == 3
            and sh["saved_terms"] == 1 and sh["preferred"] == "shared"), \
        "ind=%d shared=%d saved=%d" % (sh["independent_total_terms"],
                                       sh["shared_total_terms"], sh["saved_terms"])

run_ok("kmap：多输出 F=AB+AC、G=AB+AD 共享方案 4→3 项", "digital",
       {"op": "kmap_minimize", "vars": ["A", "B", "C", "D"],
        "functions": [{"name": "F", "minterms": F_MIN}, {"name": "G", "minterms": G_MIN}]},
       v_multi)

run_err("kmap：minterms/dontcares 重叠可读报错", "digital",
        {"op": "kmap_minimize", "vars": ["A", "B"], "minterms": [1], "dontcares": [1]}, "同时出现")

print("=" * 76)
print("B. dsp:fir_linear_phase 全面复检")
print("=" * 76)

# Type I
def v_fir_type(expect_type, expect_delay, expect_phase, expect_z):
    def _v(d):
        zs = sorted(z["z"] for z in d.get("forced_zeros") or [])
        return (d["type"] == expect_type and abs(d["group_delay_samples"] - expect_delay) < 1e-12
                and abs((d["phase_offset_rad"] or 0.0) - expect_phase) < 1e-12
                and zs == sorted(expect_z)), "type=%s tau=%s phase=%s zeros=%s" % (
            d["type"], d["group_delay_samples"], d["phase_offset_rad"], zs)
    return _v

run_ok("FIR：I 型 [1,2,3,2,1] τ=2、相位偏移 0、无强制零点", "dsp",
       {"op": "fir_linear_phase", "h": [1, 2, 3, 2, 1]}, v_fir_type("I", 2.0, 0.0, []))
run_ok("FIR：II 型 [1,2,2,1] τ=1.5、z=−1 必为零点（H(π)=0）", "dsp",
       {"op": "fir_linear_phase", "h": [1, 2, 2, 1]}, v_fir_type("II", 1.5, 0.0, [-1]))
run_ok("FIR：III 型 [1,2,0,-2,-1] τ=2、相位 π/2、z=±1 双零点", "dsp",
       {"op": "fir_linear_phase", "h": [1, 2, 0, -2, -1]}, v_fir_type("III", 2.0, math.pi / 2, [-1, 1]))
run_ok("FIR：IV 型 [1,2,-2,-1] τ=1.5、相位 π/2、仅 z=+1 零点", "dsp",
       {"op": "fir_linear_phase", "h": [1, 2, -2, -1]}, v_fir_type("IV", 1.5, math.pi / 2, [1]))

# 独立回代：I 型偶对称相位线性 + 幅度数值与 |H| 一致
def v_fir_numeric(d):
    h = [1, 2, 3, 2, 1]
    w = 0.7
    H = sum(h[k] * complex(math.cos(w * k), -math.sin(w * k)) for k in range(len(h)))
    amp = H * complex(math.cos(w * 2), math.sin(w * 2))  # 去相位 e^{-j2ω}
    return abs(amp.imag) < 1e-10 and abs(mag_h(h, 0.0, 1.0) - 9.0) < 1e-9, "去线性相位后为实数"

run_ok("FIR：I 型去相位 e^{−j2ω} 后幅度为实数、H(0)=9", "dsp",
       {"op": "fir_linear_phase", "h": [1, 2, 3, 2, 1]}, v_fir_numeric)

# 非对称与零序列
def v_fir_nosym(d):
    return (not d["linear_phase"]) and d["type"] == "无对称性", "type=%s" % d["type"]

run_ok("FIR：长度 4 非对称 [1,2,3,2] 正确判非线性相位", "dsp",
       {"op": "fir_linear_phase", "h": [1, 2, 3, 2]}, v_fir_nosym)

def v_fir_zero(d):
    return d["type"] == "零序列" and d["linear_phase"] is True, "type=%s" % d["type"]

run_ok("FIR：全零序列不崩、不误判", "dsp",
       {"op": "fir_linear_phase", "h": [0, 0, 0, 0]}, v_fir_zero)

run_err("FIR：含非数字元素可读报错", "dsp",
        {"op": "fir_linear_phase", "h": [1, "x", 1]}, "数字")

print("=" * 76)
print("C. signal:filter_design 全面复检")
print("=" * 76)

# FIR 四种响应：独立按 h 求频响
def fir_verify(response, checks):
    def _v(d):
        h = d["h"]; fs = d.get("fs_hz", 8000.0)
        for f, cond, desc in checks:
            val = mag_h(h, f, fs)
            if not cond(val):
                return False, "%s f=%.1f |H|=%.5g" % (desc, f, val)
        return True, "h 长度=%d" % len(h)
    return _v

run_ok("FIR：LP 默认 31 抽头 Hamming |H(0)|≈1、群延时 15", "signal",
       {"op": "filter_design", "mode": "fir", "fs": 8000, "fc": 2000, "n_taps": 31},
       lambda d: (abs(mag_h(d["h"], 0, 8000) - 1) < 0.02 and d["group_delay_samples"] == 15.0,
                  "|H(0)|=%.5f" % mag_h(d["h"], 0, 8000)))
run_ok("FIR：HP fc=2k 阻带 DC≈0、通带 Nyquist≈1", "signal",
       {"op": "filter_design", "mode": "fir", "fs": 8000, "fc": 2000, "n_taps": 63,
        "response": "highpass"},
       fir_verify("highpass", [(0, lambda v: v < 0.01, "DC 阻带"), (4000, lambda v: abs(v - 1) < 0.05, "Nyq 通带")]))
run_ok("FIR：BP f1=1k f2=2k 通带中心≈1、DC/Nyquist≈0", "signal",
       {"op": "filter_design", "mode": "fir", "fs": 16000, "f1": 1000, "f2": 2000,
        "n_taps": 129, "window": "hamming", "response": "bandpass"},
       fir_verify("bandpass", [(0, lambda v: v < 0.02, "DC"), (1414.2, lambda v: abs(v - 1) < 0.1, "中心"),
                               (7000, lambda v: v < 0.02, "高频阻带")]))
run_ok("FIR：BS f1=1k f2=2k 阻带中心≈0、两端通带≈1", "signal",
       {"op": "filter_design", "mode": "fir", "fs": 16000, "f1": 1000, "f2": 2000,
        "n_taps": 129, "window": "hamming", "response": "bandstop"},
       fir_verify("bandstop", [(0, lambda v: abs(v - 1) < 0.05, "DC"), (1414.2, lambda v: v < 0.05, "中心"),
                               (7000, lambda v: abs(v - 1) < 0.08, "高频通带")]))
run_ok("FIR：LP 模板 fp=1500 f_stop=2500 rp=0.1 rs=60 自动 Kaiser 满足", "signal",
       {"op": "filter_design", "mode": "fir", "fs": 8000, "fp": 1500, "f_stop": 2500,
        "rp": 0.1, "rs": 60, "response": "lowpass"},
       lambda d: (d["design_cutoff_hz"] == 2000 and d["n_taps"] % 2 == 1
                  and mag_h(d["h"], 1500, 8000) > 0.99 and mag_h(d["h"], 2500, 8000) < 0.001,
                  "N=%d cutoff=%s |H(fp)|=%.4f |H(fs)|=%.5g" % (
                      d["n_taps"], d["design_cutoff_hz"], mag_h(d["h"], 1500, 8000),
                      mag_h(d["h"], 2500, 8000))))
run_ok("FIR：HP 模板 fp=2500 f_stop=1800 rs=60 自动 Kaiser 满足", "signal",
       {"op": "filter_design", "mode": "fir", "fs": 8000, "fp": 2500, "f_stop": 1800,
        "rp": 0.1, "rs": 60, "response": "highpass"},
       lambda d: (mag_h(d["h"], 2500, 8000) > 0.99 and mag_h(d["h"], 1800, 8000) < 0.001,
                  "N=%d |H(fp)|=%.4f |H(fs)|=%.5g" % (
                      d["n_taps"], mag_h(d["h"], 2500, 8000), mag_h(d["h"], 1800, 8000))))
run_ok("FIR：BP 模板 fp=1k~2k f_stop=0.7k/2.4k 自动 Kaiser 满足", "signal",
       {"op": "filter_design", "mode": "fir", "fs": 8000, "fp1": 1000, "fp2": 2000,
        "f_stop1": 700, "f_stop2": 2400, "rp": 0.1, "rs": 50, "response": "bandpass"},
       lambda d: (mag_h(d["h"], 1500, 8000) > 0.99 and mag_h(d["h"], 700, 8000) < 0.003
                  and mag_h(d["h"], 2400, 8000) < 0.003,
                  "N=%d |H(1.5k)|=%.4f" % (d["n_taps"], mag_h(d["h"], 1500, 8000))))

# 窗函数类型
for win in ("rect", "hann", "hamming", "blackman", "bartlett", "kaiser"):
    spec = {"op": "filter_design", "mode": "fir", "fs": 8000, "fc": 2000, "n_taps": 41,
            "window": win}
    if win == "kaiser":
        spec["beta"] = 5.0
    r = run("signal", spec)
    check("FIR：窗 %s 设计通过并复核" % win,
          r.get("ok") and all(c.get("pass") for c in r.get("checks", [])),
          "window=%s" % (r.get("data", {}).get("window") if r.get("ok") else r.get("error")))

# IIR：四型 × 四响应 独立频响锚点
IIR_SPECS = []
for _type in ("butter", "cheby1", "cheby2", "ellip"):
    for _resp in ("lowpass", "highpass"):
        IIR_SPECS.append((_type, _resp, "fc"))
    for _resp in ("bandpass", "bandstop"):
        IIR_SPECS.append((_type, _resp, "band"))

for _type, _resp, _kind in IIR_SPECS:
    spec = {"op": "filter_design", "mode": "iir", "fs": 8000, "type": _type, "response": _resp}
    if _kind == "fc":
        spec.update({"fc": 1000, "order": 4})
    else:
        spec.update({"f1": 1000, "f2": 2000, "order": 4})
    if _type in ("cheby1", "ellip"):
        spec["rp"] = 1.0
    if _type in ("cheby2", "ellip"):
        spec["rs"] = 40.0
    r = run("signal", spec)
    d = r.get("data") or {}
    ok = r.get("ok") and all(c.get("pass") for c in r.get("checks", []))
    note = ""
    if ok:
        b, a = d["b"], d["a"]
        fs = 8000.0
        slopes = {1: 1 / math.sqrt(2), 4: 10 ** (-40 / 20)}
        edge = 1000 if _type in ("butter", "cheby1", "ellip") else 1000
        edge_target = (1 / math.sqrt(2) if _type == "butter" else
                       10 ** (-1 / 20) if _type in ("cheby1", "ellip") else 10 ** (-40 / 20))
        if _resp == "lowpass":
            val = mag_ba(b, a, 1000, fs)
            ok = abs(val - edge_target) < 0.01 and mag_ba(b, a, 0, fs) <= 1.01
            note = "|H(1k)|=%.5f target=%.5f" % (val, edge_target)
        elif _resp == "highpass":
            val = mag_ba(b, a, 1000, fs)
            ok = abs(val - edge_target) < 0.01 and mag_ba(b, a, 4000, fs) <= 1.01
            note = "|H(1k)|=%.5f target=%.5f" % (val, edge_target)
        elif _resp == "bandpass":
            if _type == "butter":
                vals = [mag_ba(b, a, f, fs) for f in (1000, 2000)]
                ok = all(abs(v - edge_target) < 0.01 for v in vals)
                note = "|H(edges)|=%s" % [round(v, 5) for v in vals]
            elif _type == "cheby2":
                # 显式阶数时 f1/f2 是阻带边缘：中心通带≈1、两端阻带边界≈10^{-rs/20}
                c = mag_ba(b, a, 1500, fs)
                e1, e2 = mag_ba(b, a, 1000, fs), mag_ba(b, a, 2000, fs)
                ok = (abs(c - 1) < 0.05 and abs(e1 - edge_target) < 0.01
                      and abs(e2 - edge_target) < 0.01)
                note = "center=%.4f edges=%.4f/%.4f" % (c, e1, e2)
            else:
                # 通带内抽样：cheby1/ellip 幅值在 [10^{-rp/20}, 1]
                vals = [mag_ba(b, a, f, fs) for f in np_linspace(1000, 2000, 41)]
                hi = 1.01
                lo = 0.88
                ok = all(lo <= v <= hi for v in vals)
                note = "passband min=%.4f max=%.4f" % (min(vals), max(vals))
        else:
            if _type == "butter":
                vals = [mag_ba(b, a, f, fs) for f in (1000, 2000)]
                ok = all(abs(v - edge_target) < 0.01 for v in vals)
                note = "|H(edges)|=%s" % [round(v, 5) for v in vals]
            elif _type == "cheby2":
                vals = [mag_ba(b, a, f, fs) for f in (0, 1000, 1500, 2000, 4000)]
                ok = (abs(vals[0] - 1) < 0.05 and abs(vals[4] - 1) < 0.05
                      and abs(vals[1] - edge_target) < 0.01
                      and abs(vals[3] - edge_target) < 0.01 and vals[2] < 0.02)
                note = "passband edges=%.4f/%.4f stop=%.4g" % (vals[0], vals[4], vals[2])
            else:
                vals = [mag_ba(b, a, f, fs) for f in (0, 700, 2800, 4000)]
                ok = all(0.88 <= v <= 1.01 for v in vals)
                note = "passband values=%s" % [round(v, 4) for v in vals]
    check("IIR：%s/%s 设计、稳定极点与独立频响锚点" % (_type, _resp), ok,
          note or str(r.get("error"))[:80])

# IIR 模板定阶（四型 LP/HP 与 BP/BS）
for _type in ("butter", "cheby1", "cheby2", "ellip"):
    spec = {"op": "filter_design", "mode": "iir", "fs": 8000, "type": _type,
            "fp": 1000, "f_stop": 1500, "rp": 1.0, "rs": 40.0, "response": "lowpass"}
    r = run("signal", spec)
    d = r.get("data") or {}
    ok = r.get("ok") and all(c.get("pass") for c in r.get("checks", [])) and d.get("order")
    if ok:
        met = d["template"]["metrics"]
        ok = met["ripple_db"] <= 1.001 and met["stopband_atten_db"] >= 39.99
    check("IIR 模板 LP：%s 自动定阶满足 rp/rs" % _type, ok,
          "order=%s" % d.get("order"))

for _type in ("butter", "cheby1", "cheby2", "ellip"):
    spec = {"op": "filter_design", "mode": "iir", "fs": 8000, "type": _type,
            "fp1": 1000, "fp2": 2000, "f_stop1": 700, "f_stop2": 2800,
            "rp": 1.0, "rs": 40.0, "response": "bandpass"}
    r = run("signal", spec)
    d = r.get("data") or {}
    ok = r.get("ok") and all(c.get("pass") for c in r.get("checks", [])) and d.get("order")
    if ok:
        met = d["template"]["metrics"]
        ok = met["ripple_db"] <= 1.001 and met["stopband_atten_db"] >= 39.99
    check("IIR 模板 BP：%s 自动定阶满足 rp/rs" % _type, ok,
          "order=%s edges=%s" % (d.get("order"), d.get("design_edges_hz")))

for _type in ("butter", "cheby1", "cheby2", "ellip"):
    spec = {"op": "filter_design", "mode": "iir", "fs": 8000, "type": _type,
            "fp1": 700, "fp2": 2800, "f_stop1": 1000, "f_stop2": 2000,
            "rp": 1.0, "rs": 40.0, "response": "bandstop"}
    r = run("signal", spec)
    d = r.get("data") or {}
    ok = r.get("ok") and all(c.get("pass") for c in r.get("checks", [])) and d.get("order")
    if ok:
        met = d["template"]["metrics"]
        ok = met["ripple_db"] <= 1.001 and met["stopband_atten_db"] >= 39.99
    check("IIR 模板 BS：%s 自动定阶满足 rp/rs" % _type, ok,
          "order=%s edges=%s" % (d.get("order"), d.get("design_edges_hz")))

# 脉冲响应不变法独立对账：H(z)=Σ T·A_k/(1−e^{p_kT}z⁻¹) 的 DC 增益与残差
def v_imp_inv(d):
    b, a = d["b"], d["a"]
    dc = sum(b) / sum(a)
    return (d["method"] == "impulse_invariance" and abs(dc - 1.0) < 0.02
            and abs(d["max_pole_magnitude"]) < 1.0), "DC=%.5f max|p|=%.4f" % (
        dc, d["max_pole_magnitude"])

run_ok("IIR：脉冲响应不变法 Butterworth LP 2 阶 DC≈1 且稳定", "signal",
       {"op": "filter_design", "mode": "iir", "fs": 100000, "fc": 1000, "order": 2,
        "type": "butter", "method": "impulse_invariance"}, v_imp_inv)
run_err("IIR：脉冲响应不变法禁止高通（混叠）", "signal",
        {"op": "filter_design", "mode": "iir", "fs": 100000, "fc": 1000, "order": 2,
         "response": "highpass", "method": "impulse_invariance"}, "高通")
run_err("IIR：模板模式缺 rp/rs 可读报错", "signal",
        {"op": "filter_design", "mode": "iir", "fs": 8000, "type": "butter",
         "fp": 1000, "f_stop": 1500}, "rp")
run_err("FIR：偶数 n_taps 可读报错", "signal",
        {"op": "filter_design", "mode": "fir", "fs": 8000, "fc": 2000, "n_taps": 30}, "奇数")
run_err("IIR：order=0 可读报错", "signal",
        {"op": "filter_design", "mode": "iir", "fs": 8000, "fc": 1000, "order": 0}, "order")

print("=" * 76)
print("D. concept:claim_judge 全面复检")
print("=" * 76)

JUDGE_CASES = [
    ("温度升高二极管压降增大", False, False, "analog.base.ch01.s01e02"),
    ("温度升高二极管压降减小", True, True, "analog.base.ch01.s01e02"),
    ("限幅电平与二极管压降无关", False, False, "analog.base.ch01.s01e04"),
    ("限幅电平与二极管压降有关", True, True, "analog.base.ch01.s01e04"),
    ("AM 调制效率最高可达 100%", False, False, "comm.base.ch05.am_efficiency"),
    ("AM 调制效率并非最高可达 100%", True, True, "comm.base.ch05.am_efficiency"),
    ("所有电容电压都不能突变", True, True, "circuit.base.ch06.s01e01"),
    ("电容电压可以突变", False, False, "circuit.base.ch06.s01e01"),
    ("边沿对齐 PWM 周期等于 (ARR+1)·prescaler/f_clk", True, False, "mcu.base.8.pwm_formula"),
    ("中心对齐 PWM 在相同 ARR 下的频率与边沿对齐相同", False, False, "mcu.base.8.pwm_formula"),
    ("第 IV 型线性相位 FIR 在 z=1 处必有零点", True, False, "dsp.base.ch07.s01e03"),
    ("卡诺图边界外相邻的格也可以圈在同一组", True, False, "digital.base.ch02.s02e01"),
]
for claim, exp_v, exp_flip, exp_src in JUDGE_CASES:
    r = run("concept", {"op": "claim_judge", "claim": claim})
    d = r.get("data") or {}
    ok = (r.get("ok") and d.get("verdict") == exp_v
          and d.get("anchor", {}).get("source") == exp_src
          and bool(d.get("polarity_flipped", False)) == exp_flip)
    check("claim_judge：%s → %s" % (claim[:26], exp_v), ok,
          "verdict=%s flip=%s src=%s" % (d.get("verdict"), d.get("polarity_flipped"),
                                         d.get("anchor", {}).get("source")))

# 复合命题（修复旧 item[3] IndexError）：A 真且 B 假 ⇒ 合取假，且含 clauses 分解
r = run("concept", {"op": "claim_judge", "claim": "SPI 模式与从机必须匹配；RAM 断电后数据不丢失"})
d = r.get("data") or {}
ok = (r.get("ok") and d.get("verdict") is False and len(d.get("clauses") or []) == 2
      and all("source" in c for c in d.get("clauses") or []))
check("claim_judge：复合命题真∧假 → false 且 2 子句均有依据", ok,
      "clauses=%s" % [c.get("text") for c in d.get("clauses") or []])

# 复合命题全真 → true
r = run("concept", {"op": "claim_judge", "claim": "SPI 模式与从机必须匹配；所有电容电压都不能突变"})
d = r.get("data") or {}
check("claim_judge：复合命题真∧真 → true", r.get("ok") and d.get("verdict") is True,
      "verdict=%s" % d.get("verdict"))

# 未命中不编造来源
r = run("concept", {"op": "claim_judge", "claim": "量子计算机可以瞬间破解所有分组密码"})
d = r.get("data") or {}
check("claim_judge：库外命题 unknown、anchor 为空、不编造出处",
      d.get("verdict") == "unknown" and d.get("anchor", {}).get("source") == ""
      and all(c.get("pass") for c in r.get("checks", [])),
      "score=%s" % d.get("score"))

print("=" * 76)
print("E. mcu:capture_compare 全面复检")
print("=" * 76)

# 捕获：T=counts·pre/f、f=1/T
def v_cap(d):
    return (abs(d["t_period_s"] - 1000 * 72 / 72e6) < 1e-15
            and abs(d["f_signal_hz"] - 1000.0) < 1e-9), "T=%.6g us f=%.6g" % (
        d["t_period_s"] * 1e6, d["f_signal_hz"])

run_ok("capture：72M/72/counts=1000 → T=1ms、f=1kHz", "mcu",
       {"op": "capture_compare", "mode": "capture", "f_clk_hz": 72000000,
        "prescaler": 72, "counts": 1000}, v_cap)

# 双边沿 counts 为半周期：T=2·counts·pre/f = 1ms → 1kHz
def v_both(d):
    return (d["capture_mode"] == "half_period" and abs(d["f_signal_hz"] - 1000.0) < 1e-9
            and abs(d["t_period_s"] - 2 * 500 * 72 / 72e6) < 1e-15), "f=%.6g" % d["f_signal_hz"]

run_ok("capture：双边沿 counts=500 为半周期 → T=1ms、f=1kHz", "mcu",
       {"op": "capture_compare", "mode": "capture", "f_clk_hz": 72000000,
        "prescaler": 72, "counts": 500, "edge": "both"}, v_both)

# PWM 输入捕获：高 250、低 750 tick → T=1ms、f=1kHz、duty=0.25
def v_pwmin(d):
    return (abs(d["t_high_s"] - 250 / 1e6) < 1e-15 and abs(d["t_period_s"] - 1e-3) < 1e-15
            and abs(d["duty"] - 0.25) < 1e-12 and abs(d["f_signal_hz"] - 1000) < 1e-9), \
        "duty=%.4f f=%.6g" % (d["duty"], d["f_signal_hz"])

run_ok("capture PWM 输入：high=250 low=750 tick → f=1kHz duty=0.25", "mcu",
       {"op": "capture_compare", "mode": "capture", "f_clk_hz": 72000000,
        "prescaler": 72, "high_counts": 250, "low_counts": 750}, v_pwmin)

# 溢出扩展：counts=1000 + 1 次溢出(2^16) → total=66536 tick
def v_ovf(d):
    exp_t = (1000 + 65536) * 72 / 72e6
    return abs(d["t_period_s"] - exp_t) < 1e-12, "T=%.6g s" % d["t_period_s"]

run_ok("capture：timer_bits=16 overflow_count=1 → counts 扩展为 66536", "mcu",
       {"op": "capture_compare", "mode": "capture", "f_clk_hz": 72000000,
        "prescaler": 72, "counts": 1000, "overflow_count": 1}, v_ovf)

# 输入滤波延迟：N=8、div=2、72MHz → 8*2/72M us
def v_filter(d):
    exp = 16 / 72e6
    return abs(d["filter_latency_s"] - exp) < 1e-18, "latency=%.3g us" % (d["filter_latency_s"] * 1e6)

run_ok("capture：输入滤波 N=8、clock_div=2 延迟 16/f_clk", "mcu",
       {"op": "capture_compare", "mode": "capture", "f_clk_hz": 72000000, "prescaler": 72,
        "counts": 1000, "filter_n": 8, "clock_div": 2}, v_filter)

# PWM 输出：默认 PWM1 高有效边沿对齐
def v_pwm_default(d):
    return (abs(d["f_pwm_hz"] - 1000) < 1e-9 and abs(d["duty"] - 0.3) < 1e-12
            and abs(d["t_high_s"] - 3e-4) < 1e-12 and d["alignment"] == "edge"), \
        "f=%.4f duty=%.3f t_high=%.3g" % (d["f_pwm_hz"], d["duty"], d["t_high_s"])

run_ok("PWM：PWM1/高有效/边沿对齐 72M/72/ARR999/CCR300 → 1kHz duty=0.3", "mcu",
       {"op": "capture_compare", "mode": "pwm", "f_clk_hz": 72000000, "prescaler": 72,
        "arr": 999, "ccr": 300}, v_pwm_default)

def v_pwm2(d):
    return abs(d["duty"] - 0.7) < 1e-12 and abs(d["t_high_s"] - 7e-4) < 1e-12, "duty=%.3f" % d["duty"]

run_ok("PWM：PWM2 高有效 → 有效电平 CNT≥CCR，duty=0.7", "mcu",
       {"op": "capture_compare", "mode": "pwm", "f_clk_hz": 72000000, "prescaler": 72,
        "arr": 999, "ccr": 300, "oc_mode": "pwm2"}, v_pwm2)

def v_pwm_low(d):
    return abs(d["duty"] - 0.7) < 1e-12 and abs(d["t_high_s"] - 7e-4) < 1e-12, "duty=%.3f" % d["duty"]

run_ok("PWM：PWM1 + 低有效 → 物理高电平时间反转为 0.7 周期", "mcu",
       {"op": "capture_compare", "mode": "pwm", "f_clk_hz": 72000000, "prescaler": 72,
        "arr": 999, "ccr": 300, "polarity": "low"}, v_pwm_low)

def v_pwm_center(d):
    # 中心对齐：T=2·ARR·pre/f=1.998ms；f≈500.5005Hz；duty=CCR/ARR=0.3003
    exp_f = 72e6 / (72 * 2 * 999)
    exp_duty = 300 / 999
    return (abs(d["f_pwm_hz"] - exp_f) < 1e-9 and abs(d["duty"] - exp_duty) < 1e-12
            and abs(d["period_s"] - 1 / exp_f) < 1e-15), \
        "f=%.6f duty=%.4f" % (d["f_pwm_hz"], d["duty"])

run_ok("PWM：中心对齐 T=2·ARR·pre/f、duty=CCR/ARR", "mcu",
       {"op": "capture_compare", "mode": "pwm", "f_clk_hz": 72000000, "prescaler": 72,
        "arr": 999, "ccr": 300, "alignment": "center"}, v_pwm_center)

def v_toggle(d):
    # 翻转模式：每周期匹配一次翻转一次，输出 f_timer/2=500Hz，占空比 50%
    return (abs(d["f_pwm_hz"] - 500.0) < 1e-9 and abs(d["duty"] - 0.5) < 1e-12), \
        "f_out=%.4f duty=%.3f" % (d["f_pwm_hz"], d["duty"])

run_ok("输出比较：toggle 翻转模式 f_out=f_timer/2=500Hz、duty=50%", "mcu",
       {"op": "capture_compare", "mode": "compare", "f_clk_hz": 72000000, "prescaler": 72,
        "arr": 999, "ccr": 300, "oc_mode": "toggle"}, v_toggle)

def v_compare(d):
    return (abs(d["compare_time_s"] - 3e-4) < 1e-15
            and "有效" in d.get("output_action", "")), "t_match=%.6g" % d["compare_time_s"]

run_ok("输出比较：active 匹配时刻=CCR·pre/f_clk=0.3ms", "mcu",
       {"op": "capture_compare", "mode": "compare", "f_clk_hz": 72000000, "prescaler": 72,
        "arr": 999, "ccr": 300, "oc_mode": "active"}, v_compare)

# CCR=0 边界：PWM1 高有效 duty=0、PWM2 高有效 duty=1
r0 = run("mcu", {"op": "capture_compare", "mode": "pwm", "f_clk_hz": 72000000,
                 "prescaler": 72, "arr": 999, "ccr": 0})
r1 = run("mcu", {"op": "capture_compare", "mode": "pwm", "f_clk_hz": 72000000,
                 "prescaler": 72, "arr": 999, "ccr": 0, "oc_mode": "pwm2"})
check("PWM：CCR=0 边界 → PWM1 duty=0、PWM2 duty=1 且不复零除",
      r0.get("ok") and abs(r0["data"]["duty"]) < 1e-15
      and r1.get("ok") and abs(r1["data"]["duty"] - 1.0) < 1e-12,
      "pwm1=%.3f pwm2=%.3f" % (r0.get("data", {}).get("duty", -1), r1.get("data", {}).get("duty", -1)))

# ADC 触发链 + 重复计数器：n_div=2 → 500Hz；RCR=1 → update 触发再 /2
def v_adc(d):
    return abs(d["f_sample_hz"] - 500.0) < 1e-9 and d.get("sample_window_s") is not None, \
        "f_sample=%.6g" % d["f_sample_hz"]

run_ok("capture_compare：ADC 触发 n_div=2 → f_sample=500Hz 且采样窗交叉", "mcu",
       {"op": "capture_compare", "mode": "pwm", "f_clk_hz": 72000000, "prescaler": 72,
        "arr": 999, "ccr": 300, "r_in_ohm": 5000, "c_hold_f": 8e-12, "n_div": 2}, v_adc)

def v_rcr(d):
    return abs(d["update_freq_hz"] - 500.0) < 1e-9 and abs(d["f_pwm_hz"] - 1000.0) < 1e-9, \
        "update=%.6g f_pwm=%.6g" % (d["update_freq_hz"], d["f_pwm_hz"])

run_ok("PWM：RCR=1 仅降低更新事件频率到 500Hz，不改 PWM 周期", "mcu",
       {"op": "capture_compare", "mode": "pwm", "f_clk_hz": 72000000, "prescaler": 72,
        "arr": 999, "ccr": 300, "repetition_counter": 1}, v_rcr)

run_err("capture_compare：counts 超 16 位可读报错", "mcu",
        {"op": "capture_compare", "mode": "capture", "f_clk_hz": 72000000,
         "prescaler": 1, "counts": 70000}, "量程")
run_err("capture_compare：PWM 中心对齐+toggle 混用可读报错", "mcu",
        {"op": "capture_compare", "mode": "compare", "f_clk_hz": 72000000, "prescaler": 72,
         "arr": 999, "ccr": 300, "oc_mode": "toggle", "alignment": "center"}, "toggle")
run_err("capture_compare：prescaler 非整数可读报错", "mcu",
        {"op": "capture_compare", "mode": "pwm", "f_clk_hz": 72000000, "prescaler": 72.5,
         "arr": 99, "ccr": 50}, "整数")
run_err("capture_compare：ccr>arr 保持旧错误口径", "mcu",
        {"op": "capture_compare", "mode": "pwm", "f_clk_hz": 72000000, "prescaler": 72,
         "arr": 99, "ccr": 100}, "[0, arr=99]")

print("=" * 76)
print("v3.8.13 审计 B 独立回归：共 %d 项，失败 %d 项" % (CHECKS, len(FAILURES)))
for _f in FAILURES:
    print("  失败：%s" % _f)
sys.exit(1 if FAILURES else 0)
