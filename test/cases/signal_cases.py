#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""signal_analyze 离线自测（M3）：信号与系统 / DSP 全 op。

验收（任务书 §四）：每个 op 3 个真题级用例（教材数字）+ 1 个退化边界（可读 SpecError）
+ 1 条量级哨兵；独立复核（不同公式/不同算法）FAIL 必须进 warnings。

跑法：python test/cases/signal_cases.py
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
SCRIPT = os.path.join(os.path.dirname(os.path.dirname(HERE)), "scripts", "signal.py")

CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-58s %s" % ("PASS" if ok else "FAIL", name, str(note)[:110]))


def run(spec):
    payload = json.dumps(spec, ensure_ascii=False)
    proc = subprocess.run([sys.executable, SCRIPT, "--spec-json", payload],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    lines = [line for line in (proc.stdout or "").strip().splitlines() if line.strip()]
    if len(lines) != 1:
        return {"ok": False, "error": "stdout 不是单个 JSON（%d 行）" % len(lines)}
    try:
        return json.loads(lines[0])
    except Exception as exc:
        return {"ok": False, "error": "stdout 不是合法 JSON（%s）" % exc}


def run_spec_file(spec_path):
    """大 spec 走 --spec 文件（Windows argv ~32KB 放不下巨数组）。"""
    proc = subprocess.run([sys.executable, SCRIPT, "--spec", spec_path],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    lines = [line for line in (proc.stdout or "").strip().splitlines() if line.strip()]
    if len(lines) != 1:
        return {"ok": False, "error": "stdout 不是单个 JSON（%d 行）" % len(lines)}
    try:
        return json.loads(lines[0])
    except Exception as exc:
        return {"ok": False, "error": "stdout 不是合法 JSON（%s）" % exc}


def run_ok(name, spec, verify=None, note=""):
    value = run(spec)
    if not value.get("ok"):
        check(name, False, "内核报错：%s" % str(value.get("error"))[:110])
        return value
    failed = [item for item in value.get("checks", []) if not item.get("pass")]
    if failed:
        check(name, False, "复核未过：%s" % json.dumps(failed, ensure_ascii=False)[:110])
        return value
    if verify is not None:
        try:
            verdict = verify(value.get("data") or {})
        except Exception as exc:
            check(name, False, "校验抛异常：%s" % exc)
            return value
        if isinstance(verdict, tuple):
            good, vnote = verdict
        else:
            good, vnote = bool(verdict), ""
        if not good:
            check(name, False, vnote)
            return value
        note = vnote or note
    check(name, True, note)
    return value


def run_err(name, spec, expect):
    value = run(spec)
    error = str(value.get("error"))
    check(name, value.get("ok") is False and expect in error and "\n" not in error, error[:110])


def has_warning(value, key):
    return any(key in item for item in value.get("warnings", []))


PI = 3.141592653589793

# ---------------------------------------------------------------- fourier_series
run_ok("fourier_series：方波 sign(sin(t))，b_n=4/(nπ) 只含奇次（教材）",
       {"op": "fourier_series", "expr": "sign(sin(t))", "T": 2 * PI, "n": 7},
       lambda d: abs(d["b_n"][0] - 4 / PI) < 1e-3 and abs(d["b_n"][1]) < 5e-3
       and abs(d["b_n"][2] - 4 / (3 * PI)) < 1e-3 and abs(d["a_n"][0]) < 5e-3
       and abs(d["a0"]) < 5e-3,
       "b1=%.4f b3=%.4f（4/π=%.4f、4/3π=%.4f）" % (1.273239, 0.424413, 4 / PI, 4 / (3 * PI)))

run_ok("fourier_series：三角 |t-π|，a0/2=π/2、a_n=+4/(πn²) 奇次（教材）",
       {"op": "fourier_series", "expr": "abs(t-pi)", "T": 2 * PI, "n": 9},
       lambda d: abs(d["a0"] / 2 - PI / 2) < 1e-3 and max(abs(v) for v in d["b_n"]) < 5e-3
       and abs(d["a_n"][0] - 4 / PI) < 1e-3,
       "a0/2=π/2=%.4f、a1=+4/π=%.4f（波峰在 t=0/2π）" % (PI / 2, 4 / PI))

run_ok("fourier_series：收敛性 + 双算法 + Bessel 三复核全过（锯齿 t-π）",
       {"op": "fourier_series", "expr": "t-pi", "T": 2 * PI, "n": 11},
       lambda d: (d["coef_dual_dev"] <= 1e-9 and d["bessel_ok"],
                  "锯齿 b_n=2(-1)^{n+1}/n，双算法偏差 %.2g" % (d["coef_dual_dev"],)))

run_err("fourier_series：缺 expr 给可读错误",
        {"op": "fourier_series", "T": 2 * PI}, "expr")

run_err("fourier_series：T=0 给可读错误",
        {"op": "fourier_series", "expr": "sign(sin(t))", "T": 0}, "> 0")

value = run({"op": "fourier_series", "expr": "sign(sin(t))", "T": 2 * PI, "n": 3})
check("fourier_series：n=3 方波重建误差大 → Gibbs 收敛慢提示（如实不静默）",
      value.get("ok") is True and has_warning(value, "跳变"), str(value.get("warnings"))[:110])

# ---------------------------------------------------------------- fourier_transform
run_ok("fourier_transform：高斯 e^{-t²} → X(ω)=√π e^{-ω²/4}（教材变换对）",
       {"op": "fourier_transform", "expr": "exp(-t**2)", "t_min": -12, "t_max": 12,
        "w_max": 24, "at": [0, 1, 2]},
       lambda d: abs(d["at"][0]["abs_X"] - math.sqrt(PI)) < 1e-4
       and abs(d["at"][1]["abs_X"] - math.sqrt(PI) * math.exp(-0.25)) < 1e-4
       and abs(d["at"][2]["abs_X"] - math.sqrt(PI) * math.exp(-1.0)) < 1e-4,
       "|X(0)|=%.6f（√π=1.772454）" % math.sqrt(PI))

run_ok("fourier_transform：矩形窗 → X(ω)=2sin(ω)/ω（教材；ω=π/2 处 4/π）",
       {"op": "fourier_transform", "expr": "(sign(t+1)-sign(t-1))/2",
        "t_min": -8, "t_max": 8, "w_max": 16, "at": [0, PI / 2, 2 * PI]},
       lambda d: abs(d["at"][0]["abs_X"] - 2.0) < 2e-3
       and abs(d["at"][1]["abs_X"] - 4 / PI) < 2e-3
       and abs(d["at"][2]["abs_X"]) < 2e-3,
       "|X(0)|=2、|X(π/2)|=4/π=%.4f、|X(2π)|≈0（Gibbs 已排除）" % (4 / PI))

run_ok("fourier_transform：单边指数 e^{-t}u(t) → |X|=1/√(1+ω²)（教材）",
       {"op": "fourier_transform", "expr": "exp(-t)*(sign(t)+1)/2",
        "t_min": 0, "t_max": 25, "w_max": 20, "at": [0, 1]},
       lambda d: abs(d["at"][0]["abs_X"] - 1.0) < 2e-3
       and abs(d["at"][1]["abs_X"] - 1 / math.sqrt(2)) < 2e-3,
       "|X(0)|=1、|X(1)|=1/√2=%.4f" % (1 / math.sqrt(2)))

run_err("fourier_transform：缺 expr 给可读错误",
        {"op": "fourier_transform", "t_min": 0, "t_max": 1}, "expr")

run_err("fourier_transform：t_max ≤ t_min 给可读错误",
        {"op": "fourier_transform", "expr": "exp(-t**2)", "t_min": 1, "t_max": 1}, "t_max")

value = run({"op": "fourier_transform", "expr": "exp(t)", "t_min": 0, "t_max": 2, "w_max": 5})
check("fourier_transform：窗口截断发散信号 → 如实警告不可用（不静默）",
      value.get("ok") is False or has_warning(value, "不可用"), str(value.get("warnings"))[:110])

# ---------------------------------------------------------------- ztransform / iztransform
run_ok("ztransform：x=[1,2,1] → |X(e^{jπ/2})|=2（教材 FIR）",
       {"op": "ztransform", "x": [1, 2, 1], "at": [PI / 2]},
       lambda d: abs(d["at"][0]["abs_X"] - 2.0) < 1e-9, "|X|=|1+2(-j)+(-1)|=2")

run_ok("ztransform：单位脉冲 δ[n] → |X(e^{jω})|≡1（全通）",
       {"op": "ztransform", "x": [1, 0, 0, 0], "at": [0.3, 1.1, 2.7]},
       lambda d: all(abs(item["abs_X"] - 1.0) < 1e-9 for item in d["at"]), "δ 的 DTFT 恒 1")

run_err("ztransform：空序列给可读错误", {"op": "ztransform", "x": []}, "'x'")

run_ok("iztransform：H(z)=1/(1-0.5z⁻¹) → h[n]=0.5ⁿ（教材几何级数）+ 稳定",
       {"op": "iztransform", "b": [1], "a": [1, -0.5], "n": 12},
       lambda d: abs(d["h"][5] - 0.03125) < 1e-12 and d["stable"]
       and abs(d["max_pole_abs"] - 0.5) < 1e-12, "h[5]=0.5⁵=0.03125、max|p|=0.5")

run_ok("iztransform：滑动平均 H(z)=(1+z⁻¹)/2 → h=[0.5,0.5,0,…]（FIR）",
       {"op": "iztransform", "b": [0.5, 0.5], "a": [1], "n": 6},
       lambda d: d["h"][0] == 0.5 and d["h"][1] == 0.5 and all(v == 0.0 for v in d["h"][2:]),
       "FIR 无极点")

value = run({"op": "iztransform", "b": [1], "a": [1, -2], "n": 16})
check("iztransform：极点 |p|=2>1 → 不稳定哨兵（如实警告）",
      value.get("ok") is True and has_warning(value, "不稳定"), str(value.get("warnings"))[:110])

run_err("iztransform：a[0]=0 给可读错误",
        {"op": "iztransform", "b": [1], "a": [0, 1]}, "a[0]")

# ---------------------------------------------------------------- convolution
run_ok("convolution 离散：[1,2,3]∗[0,1,0.5] = [0,1,2.5,4,1.5]（教材经典）",
       {"op": "convolution", "x": [1, 2, 3], "h": [0, 1, 0.5]},
       lambda d: d["y"] == [0.0, 1.0, 2.5, 4.0, 1.5] and d["len_y"] == 5, "双算法偏差 ≤1e-9")

run_ok("convolution 离散：δ∗x = x（单位元性质）",
       {"op": "convolution", "x": [3, 1, 4, 1, 5], "h": [1]},
       lambda d: d["y"] == [3.0, 1.0, 4.0, 1.0, 5.0], "δ 是卷积单位元")

run_ok("convolution 连续：两指数卷积 → τe^{-τ}（教材解析解对照）",
       {"op": "convolution", "mode": "continuous", "expr": "exp(-t)",
        "h_expr": "exp(-t)*(sign(t)+1)/2", "t_min": 0, "t_max": 25,
        "taus": [0, 1, 2, 3], "ans": "t*exp(-t)"},
       lambda d: abs(d["y"][1] - 1 / math.e) < 0.01, "y(1)=1/e=%.6f" % (1 / math.e))

run_err("convolution：空序列给可读错误", {"op": "convolution", "x": [], "h": [1]}, "'x'")

value = run({"op": "convolution", "mode": "continuous", "expr": "exp(-t)",
             "h_expr": "exp(-t)*(sign(t)+1)/2", "t_min": 0, "t_max": 25, "taus": [1]})
check("convolution 连续：无 ans → 如实提示无独立复核（不静默）",
      value.get("ok") is True and has_warning(value, "独立复核"), str(value.get("warnings"))[:110])

run_err("convolution：mode 非法给可读错误", {"op": "convolution", "mode": "both"}, "mode")

# ---------------------------------------------------------------- sampling
run_ok("sampling：1kHz 正弦 @8kHz 无混叠 + sinc 重建内窗误差 ≤0.02（教材）",
       {"op": "sampling", "fs": 8000, "freqs": [1000], "expr": "sin(2*pi*1000*t)"},
       lambda d: (not d["aliased"] and d["recon_rel_err"] < 0.02,
                  "内窗重建误差 %.4g" % (d["recon_rel_err"],)))

run_ok("sampling：1kHz @1.5kHz → 混叠折叠 500Hz（教材折叠公式）",
       {"op": "sampling", "fs": 1500, "freqs": [1000], "expr": "sin(2*pi*1000*t)"},
       lambda d: d["aliased"] == [1000.0] and abs(d["folded_hz"][0] - 500) < 1e-6,
       "f_alias=|1000−1500|=500Hz（FFT 谱峰验证同值）")

run_ok("sampling：多分量 700Hz @2kHz → 700>1000? 否（临界不混叠判断）",
       {"op": "sampling", "fs": 2000, "freqs": [700, 300]},
       lambda d: not d["aliased"], "fs/2=1000 ≥ 700")

run_err("sampling：fs ≤ 0 给可读错误", {"op": "sampling", "fs": 0, "freqs": [100]}, "fs")

run_err("sampling：空 freqs 给可读错误", {"op": "sampling", "fs": 8000, "freqs": []}, "freqs")

# ---------------------------------------------------------------- dft
run_ok("dft：[1,2,3,4] → X=[10,−2+2j,−2,−2−2j]（教材手算）",
       {"op": "dft", "x": [1, 2, 3, 4]},
       lambda d: abs(d["X_re"][0] - 10) < 1e-9 and abs(d["X_re"][1] + 2) < 1e-9
       and abs(d["X_im"][1] - 2) < 1e-9 and abs(d["X_re"][2] + 2) < 1e-9,
       "与手算 N=4 DFT 矩阵一致")

run_ok("dft：8 点余弦 → 谱峰在 bin 1 与 bin 7（对称）",
       {"op": "dft", "x": [math.cos(2 * PI * k / 8) for k in range(8)]},
       lambda d: abs(d["magnitude"][1] - 4.0) < 1e-9 and abs(d["magnitude"][7] - 4.0) < 1e-9,
       "|X[1]|=|X[7]|=N/2=4")

run_ok("dft：THD（基波+1/3 幅三次谐波 → THD≈1/3）",
       {"op": "dft", "x": [math.cos(2 * PI * k / 16) + (1.0 / 3.0) * math.cos(2 * PI * 3 * k / 16)
                           for k in range(16)], "fundamental_bin": 1, "harmonics": 2},
       lambda d: (d["thd"] is not None and abs(d["thd"] - 1 / 3.0) < 0.02,
                  "THD=%.4f（期望 1/3）" % (d["thd"],)))

run_err("dft：空序列给可读错误", {"op": "dft", "x": []}, "'x'")

run_err("dft：fundamental_bin 越界给可读错误",
        {"op": "dft", "x": [1, 2, 3, 4], "fundamental_bin": 10}, "fundamental_bin")

# ---------------------------------------------------------------- filter_design
run_ok("filter_design FIR：fc=0.25fs N=31 hamming → |H(0)|≈1、线性相位群延时 15 采样（教材）",
       {"op": "filter_design", "mode": "fir", "fs": 8000, "fc": 2000, "n_taps": 31},
       lambda d: abs([r for r in d["response_check"] if r["f_hz"] == 0][0]["abs_H"] - 1) < 0.02
       and d["group_delay_samples"] == 15.0, "群延时 (N−1)/2=15")

run_ok("filter_design FIR：阻带衰减（hamming ≈53dB 设计余量）",
       {"op": "filter_design", "mode": "fir", "fs": 8000, "fc": 2000, "n_taps": 63},
       lambda d: [r for r in d["response_check"] if r["f_hz"] == 3600][0]["abs_H"] < 0.01,
       "|H(0.45fs)|<0.01（≤−40dB）")

run_ok("filter_design IIR：4 阶 Butterworth fc=1kHz → |H(fc)|=1/√2（−3dB 教科书锚点）",
       {"op": "filter_design", "mode": "iir", "fs": 8000, "fc": 1000, "order": 4},
       lambda d: abs([r for r in d["response_check"] if r["f_hz"] == 1000][0]["abs_H"]
                     - 1 / math.sqrt(2)) < 1e-3,
       "|H(fc)|=%.7f（1/√2=%.7f）" % (0.70710678, 1 / math.sqrt(2)))

run_ok("filter_design IIR：1 阶双线性 vs 解析一阶 RC（|H(fc)|=0.7071 同锚点）",
       {"op": "filter_design", "mode": "iir", "fs": 8000, "fc": 500, "order": 1},
       lambda d: abs([r for r in d["response_check"] if r["f_hz"] == 500][0]["abs_H"]
                     - 1 / math.sqrt(2)) < 1e-3 and d["a"][0] == 1.0,
       "a[0]=1 约定")

run_err("filter_design：偶数 n_taps 给可读错误",
        {"op": "filter_design", "mode": "fir", "fs": 8000, "fc": 2000, "n_taps": 30}, "奇数")

run_err("filter_design：fc ≥ Nyquist 给可读错误",
        {"op": "filter_design", "mode": "fir", "fs": 8000, "fc": 5000}, "Nyquist")

run_err("filter_design：order=0 给可读错误",
        {"op": "filter_design", "mode": "iir", "fs": 8000, "fc": 1000, "order": 0}, "order")

# R 加固回归：巨输入必须秒级给可读错误（v1.0.3 实测 1e5×1e5 卷积 51s、2e5 点 LMS 55s）。
# 大 spec 走 --spec 文件（test/cases/specs/r_big_*.json，Windows argv ~32KB 放不下）；
# 2e5 点 LMS / n=1e7 table 级别的上限由 round2 的文件战役验证（D:\DSHwork\tmp\intense\round2\）。
run_err("convolution：序列规模超限给可读错误（R）",
        {"op": "convolution", "x": [1] * 3300, "h": [1] * 3300}, "O(N·M)")

run_err("convolution 连续：taus 超限给可读错误（R）",
        {"op": "convolution", "mode": "continuous", "expr": "t", "h_expr": "t",
         "t_max": 1, "taus": [1] * 4200}, "4096")

_value = run_spec_file(os.path.join(HERE, "specs", "r_big_ztrans.json"))
check("ztransform：序列超长给可读错误（R，spec 走文件）",
      _value.get("ok") is False and "65536" in str(_value.get("error")),
      str(_value.get("error"))[:110])
run_ok("ztransform：大序列向量化 DTFT 正常出结果（R 性能回归）",
       {"op": "ztransform", "x": [0.5] * 5000},
       lambda d: abs(d["at"][0]["abs_X"] - 2500.0) < 1e-6,
       "直流 DTFT = Σx = 2500")

# ---------------------------------------------------------------- 汇总
print("\n%d 项检查，%d 项失败" % (CHECKS, len(FAILURES)))
if FAILURES:
    print("失败项：")
    for name in FAILURES:
        print("  - %s" % name)
sys.exit(1 if FAILURES else 0)
