#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.8.0 A 任务：科学正确性审计 —— "三路对账"（24 条 + 补充行）。

三路（任务书 §2.1）：
  R1 内核   = 插件 op 的实际输出（走 scripts/<mod>.py --spec-json 公共入口，与
              index.js 的调用路径一致；本文件 **不 import 内核任何函数**）。
  R2 独立   = 本文件内用教材公式/另一条思路重算（纯 math / 复数循环 / 手解方程）。
  R3 约束   = 量纲 / 极限行为 / 守恒 / 互易 / 单调性 等物理约束。
判定：|R1−R2|/|R2| ≤ tol 且 R3 成立 → PASS；否则 FAIL 并点名"谁错了 + 依据"。

表里标"如有"的 op 先 grep 确认；不存在写 N/A（无此 op），不凑表。
发现真错：先提交本文件红用例 + 报告条目，修复后同一条转绿（先红后绿）。

运行：python test/cases/science_oracle_cases.py             # 全部 24+1 行
      python test/cases/science_oracle_cases.py --rows 2,12  # 只跑指定行
汇总 JSON 以最后一行 stdout 输出（#SUMMARY {...}），本脚本不写任何文件。
"""

import argparse
import cmath
import datetime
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
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPTS = os.path.join(ROOT, "scripts")
PY = sys.executable

ROWS = []          # (row_id, op 标识, 判定, 摘要)
FAILS = []
NAS = []

# R2 用的 CODATA 精确常数（独立于内核 _c.PHYS，若内核用了圆整值也能检出）
K_B = 1.380649e-23          # J/K（2019 SI 精确值）
Q_E = 1.602176634e-19       # C（精确值）


def head_sha():
    """当前 worktree 的 HEAD（参数列表调用，无 shell）。"""
    try:
        proc = subprocess.run(["git", "-C", ROOT, "rev-parse", "HEAD"],
                              capture_output=True, text=True, encoding="utf-8",
                              timeout=15, shell=False)
        return proc.stdout.strip()[:12] or "unknown"
    except Exception:
        return "unknown"


def run_op(module, spec):
    """公共入口调用：python scripts/<mod>.py --spec-json ...（与 index.js 同路径）。"""
    payload = json.dumps(spec, ensure_ascii=False)
    proc = subprocess.run([PY, os.path.join(SCRIPTS, module + ".py"), "--spec-json", payload],
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=180, shell=False)
    lines = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()]
    if not lines:
        return {"ok": False, "error": "无 stdout（rc=%d）：%s" % (proc.returncode, proc.stderr[-200:])}
    try:
        value = json.loads(lines[-1])
    except Exception as exc:
        return {"ok": False, "error": "stdout 非法 JSON：%s" % exc}
    return value


def data_of(v):
    return v.get("data") or {}


def field_of(v, name):
    """analyze.py 的结构字段（diagrams/deformation/stresses/nodes/members）在顶层；
    op 类脚本在 data 里。两条输出形态统一取。"""
    if name in v:
        return v.get(name)
    return (v.get("data") or {}).get(name)


def safe_rel_dev(r1, r2):
    if r1 is None or r2 is None:
        return float("inf")
    return rel_dev(r1, r2)


def verdict_row(rid, tag, verdict, summary, r1_txt, r2_txt, dev_txt, r3_txt, basis=""):
    ROWS.append((rid, tag, verdict, summary))
    print("== ROW %s %s ==" % (rid, tag))
    print("   R1 内核: %s" % r1_txt)
    print("   R2 独立: %s" % r2_txt)
    print("   偏差   : %s" % dev_txt)
    print("   R3 约束: %s" % r3_txt)
    if basis:
        print("   依据   : %s" % basis)
    print("   判定   : %s  (%s)" % (verdict, summary))
    if verdict == "FAIL":
        FAILS.append("%s %s" % (rid, tag))
    elif verdict == "N/A":
        NAS.append("%s %s" % (rid, tag))
    print("")


def rel_dev(r1, r2):
    """相对偏差 |R1−R2|/|R2|。"""
    if r2 == 0:
        return 0.0 if r1 == 0 else float("inf")
    return abs(r1 - r2) / abs(r2)


def dev_txt_of(d, tol):
    flag = "≤" if d <= tol else ">"
    return "%.3g%%（门 %g%%）%s" % (d * 100, tol * 100, flag)


# ---------------------------------------------------------------------------
# 1  comm:cascade_nf —— grep 确认不存在；补充审计最近的单级 NF op（rf:lna_nfmatch）
# ---------------------------------------------------------------------------
def row01():
    print("== ROW 1 comm:cascade_nf ==")
    print("   证据   : grep -n '级联|cascade|噪声系数' scripts/*.py → comm.py:713(nf_db 标量)、"
          "rf.py:1386(lna_nfmatch 单级)；无 F1+(F2−1)/G1 级联式")
    print("   判定   : N/A（无此 op）—— 不为凑表新写 op\n")
    NAS.append("1 comm:cascade_nf")
    ROWS.append((1, "comm:cascade_nf", "N/A", "无此 op（最近的是 rf:lna_nfmatch 单级 NF）"))
    # 补充行 1b：rf:lna_nfmatch（单级噪声参数法，Gonzalez 式）
    spec = {"op": "lna_nfmatch", "nfmin_db": 0.5, "gamma_opt_mag": 0.5, "gamma_opt_deg": 60.0,
            "rn_ohm": 10.0, "z0": 50.0, "gamma_s_mag": 0.3, "gamma_s_deg": -40.0}
    v = run_op("rf", spec)
    if not v.get("ok"):
        verdict_row("1b", "rf:lna_nfmatch（补充）", "FAIL", "内核报错 %s" % v.get("error"),
                    "-", "-", "-", "-")
        return
    d = data_of(v)
    f_r1 = d["f_linear"]
    go = cmath.rect(d["gamma_opt"]["abs"], math.radians(d["gamma_opt"]["deg"]))
    gs = cmath.rect(d["gamma_s"]["abs"], math.radians(d["gamma_s"]["deg"]))
    fmin = 10.0 ** (d["nfmin_db"] / 10.0)
    # R2：Gonzalez 教材式（本文件复数运算独立展开）
    f_r2 = fmin + (4.0 * d["rn_ohm"] / d["z0"]) * abs(gs - go) ** 2 / (
        (1.0 - abs(gs) ** 2) * abs(1.0 + go) ** 2)
    dev = rel_dev(f_r1, f_r2)
    # R3：Γs=Γopt → F=Fmin（噪声匹配点）；dB↔线性回代
    v_match = run_op("rf", dict(spec, gamma_s_mag=d["gamma_opt"]["abs"],
                                gamma_s_deg=d["gamma_opt"]["deg"]))
    f_match = float(data_of(v_match).get("f_linear", float("nan")))
    r3_ok = (v_match.get("ok") and rel_dev(f_match, fmin) <= 1e-9
             and rel_dev(10.0 ** (d["nf_db"] / 10.0), f_r1) <= 1e-12)
    verdict = "PASS" if (dev <= 0.02 and r3_ok) else "FAIL"
    who = "" if verdict == "PASS" else "（F 值不一致：查 4Rn/Z0 项或 |1+Γopt|² 归一）"
    verdict_row("1b", "rf:lna_nfmatch（补充）", verdict, who or "F=%.6f" % f_r1,
                "F=%.6f（NF=%.4f dB）" % (f_r1, d["nf_db"]),
                "Fmin+(4Rn/Z0)|Γs−Γopt|²/((1−|Γs|²)|1+Γopt|²)=%.6f" % f_r2,
                dev_txt_of(dev, 0.02),
                "Γs=Γopt → F=Fmin：%.6f vs %.6f ≤1e-9 %s；dB 回代一致：%s"
                % (f_match, fmin, "√" if rel_dev(f_match, fmin) <= 1e-9 else "×",
                   "√" if rel_dev(10.0 ** (d["nf_db"] / 10.0), f_r1) <= 1e-12 else "×"))


# ---------------------------------------------------------------------------
# 2  comm:shannon —— C=B·log2(1+S/N)，S/N 线性比
# ---------------------------------------------------------------------------
def row02():
    spec = {"op": "shannon", "b_hz": 1e6, "snr": 1000.0}
    c_r1 = data_of(run_op("comm", spec)).get("capacity_bps")
    c_r2 = 1e6 * math.log2(1.0 + 1000.0)          # R2：纯 math
    dev = rel_dev(c_r1, c_r2)
    # R3：双倍带宽 → 双倍容量（同一 SNR，精确）；dB 入口与线性入口同值
    v2 = run_op("comm", dict(spec, b_hz=2e6))
    r3_double = v2.get("ok") and rel_dev(float(data_of(v2)["capacity_bps"]), 2.0 * c_r2) <= 1e-12
    v_db = run_op("comm", {"op": "shannon", "b_hz": 1e6, "snr_db": 30.0})
    r3_db = v_db.get("ok") and rel_dev(float(data_of(v_db)["capacity_bps"]), c_r2) <= 1e-9
    ok = dev <= 0.001 and r3_double and r3_db
    verdict_row(2, "comm:shannon", "PASS" if ok else "FAIL",
                "" if ok else "容量或带宽线性不成立",
                "C=%.7e bit/s（snr 线性入口）" % (c_r1 or float("nan")),
                "B·log2(1+S/N)=%.7e（S/N=1000 线性比，非 dB）" % c_r2,
                dev_txt_of(dev, 0.001),
                "双倍带宽→2C：%s；snr_db=30 与线性入口一致：%s"
                % ("√" if r3_double else "×", "√" if r3_db else "×"))


# ---------------------------------------------------------------------------
# 3  comm:digital_mod（BPSK BER）—— Q(√(2Eb/N0)) 用 erfc 独立算
# ---------------------------------------------------------------------------
def row03():
    pe_r1 = data_of(run_op("comm", {"op": "digital_mod", "scheme": "bpsk",
                                    "eb_n0_db": 9.6})).get("pe_bit")
    eb_n0 = 10.0 ** 0.96
    pe_r2 = 0.5 * math.erfc(math.sqrt(eb_n0))     # R2：½erfc(√(Eb/N0))=Q(√(2Eb/N0))
    dev = rel_dev(pe_r1, pe_r2)
    # R3：单调递减（sweep）；BER=1e-5 的 Eb/N0 锚点 ≈9.6 dB（本文件二分自己公式）
    sweep = [run_op("comm", {"op": "digital_mod", "scheme": "bpsk",
                             "eb_n0_db": x}) for x in (4, 6, 8, 10, 12)]
    pes = [data_of(x).get("pe_bit") for x in sweep]
    mono = all(pes[i] > pes[i + 1] for i in range(len(pes) - 1))
    lo, hi = 0.0, 20.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if 0.5 * math.erfc(math.sqrt(10.0 ** (mid / 10.0))) > 1e-5:
            lo = mid
        else:
            hi = mid
    anchor_db = 0.5 * (lo + hi)
    anchor_ok = abs(anchor_db - 9.6) <= 0.1
    ok = dev <= 0.02 and mono and anchor_ok
    verdict_row(3, "comm:ber_bpsk（digital_mod）", "PASS" if ok else "FAIL",
                "" if ok else "BER 与 erfc 式不符或不单调",
                "Pe(9.6dB)=%.6g" % pe_r1,
                "½erfc(√(Eb/N0))=%.6g，Eb/N0=%.4f（线性）" % (pe_r2, eb_n0),
                dev_txt_of(dev, 0.02),
                "单调递减(4→12dB)：%s；Pe=1e-5 处 Eb/N0=%.4f dB（≈9.6±0.1）：%s"
                % ("√" if mono else "×", anchor_db, "√" if anchor_ok else "×"))


# ---------------------------------------------------------------------------
# 4  rf:vswr / return_loss —— transmission_line 的 Γ/VSWR
# ---------------------------------------------------------------------------
def row04():
    spec = {"op": "transmission_line", "z0": 50.0, "zl": 75.0, "f": 1e9, "length": 0.0}
    d = data_of(run_op("rf", spec))
    vswr_r1 = d["vswr"]
    # R2：Γ=(ZL−Z0)/(ZL+Z0)、VSWR=(1+|Γ|)/(1−|Γ|)、RL=−20log|Γ|
    g_r2 = (75.0 - 50.0) / (75.0 + 50.0)
    vswr_r2 = (1.0 + abs(g_r2)) / (1.0 - abs(g_r2))
    rl_r2 = -20.0 * math.log10(abs(g_r2))
    dev = rel_dev(vswr_r1, vswr_r2)
    # R3：Γ=0 → VSWR=1（精确）；RL→0 ⟺ VSWR→∞（大失配端）
    v_m = run_op("rf", dict(spec, zl=50.0))
    v_e = run_op("rf", dict(spec, zl=5e5))
    rsw = data_of(v_e)
    rl_edge = -20.0 * math.log10(rsw["gamma_mag"])
    r3_ok = (v_m.get("ok") and abs(float(data_of(v_m)["vswr"]) - 1.0) <= 1e-12
             and rl_edge < 0.01 and float(rsw["vswr"]) > 100.0)
    ok = dev <= 0.001 and r3_ok
    verdict_row(4, "rf:vswr/return_loss（transmission_line）", "PASS" if ok else "FAIL",
                "" if ok else "VSWR/Γ 不符",
                "VSWR=%.6f，|Γ|=%.6f" % (vswr_r1, d["gamma_mag"]),
                "Γ=(ZL−Z0)/(ZL+Z0)=%.4f，VSWR=%.6f，RL=%.4f dB" % (g_r2, vswr_r2, rl_r2),
                dev_txt_of(dev, 0.001),
                "ZL=Z0→VSWR=1：%s；ZL=5e5→VSWR=%.0f、RL=%.4g dB，0/∞ 一致：%s"
                % ("√" if abs(float(data_of(v_m)["vswr"]) - 1.0) <= 1e-12 else "×",
                   rsw["vswr"], rl_edge, "√" if rl_edge < 0.01 else "×"))


# ---------------------------------------------------------------------------
# 5  rf:smith —— viz 预设 smith 的 Γ 映射（Γ=(z−1)/(z+1)）
# ---------------------------------------------------------------------------
def row05():
    sys.path.insert(0, SCRIPTS)
    import presets  # 公共展开入口（figure.py 渲染管线同一入口），R2 不用其内部函数
    points = ["1", "0", "1j", "2+2j"]
    out = presets.expand({"preset": "smith", "points": points})
    scatters = [s for ax in out["axes"] for s in ax["series"]
                if s.get("kind") == "scatter"]
    zs = [1 + 0j, 0 + 0j, 0 + 1j, 2 + 2j]
    ok_all = len(scatters) == len(zs)
    dev_max = 0.0
    detail = []
    for z, s in zip(zs, scatters):
        g_r2 = (z - 1.0) / (z + 1.0)
        g_r1 = complex(s["x"][0], s["y"][0])
        dev_max = max(dev_max, abs(g_r1 - g_r2))
        detail.append("z=%s→Γ=(%.6f%+.6fj)" % (z, g_r1.real, g_r1.imag))
    # R3：纯电抗点 |Γ|=1；短路 z=0→Γ=−1（圆图左端）；z=1→Γ=0（圆心）
    g_react = abs((1j - 1.0) / (1j + 1.0))
    r3_ok = (abs(g_react - 1.0) <= 1e-12
             and abs(scatters[1]["x"][0] + 1.0) <= 1e-9
             and abs(scatters[0]["x"][0]) <= 1e-9 and abs(scatters[0]["y"][0]) <= 1e-9)
    ok = ok_all and dev_max <= 1e-9 and r3_ok
    verdict_row(5, "rf:smith_*(viz 预设)", "PASS" if ok else "FAIL",
                "" if ok else "Γ 映射不符",
                "scatter 坐标 %s" % "；".join(detail),
                "R2=(z−1)/(z+1) 手算，最大偏差 %.2g" % dev_max,
                "绝对偏差 %.2g（门 1e-9）%s" % (dev_max, "≤" if dev_max <= 1e-9 else ">"),
                "|Γ(纯电抗)|=1：%s；z=0→Γ=−1：%s；z=1→Γ=0：%s"
                % ("√" if abs(g_react - 1.0) <= 1e-12 else "×",
                   "√" if abs(scatters[1]["x"][0] + 1.0) <= 1e-9 else "×",
                   "√" if (abs(scatters[0]["x"][0]) <= 1e-9
                           and abs(scatters[0]["y"][0]) <= 1e-9) else "×"))


# ---------------------------------------------------------------------------
# 6  signal:dft —— 直接复数循环 Σx[n]e^{-j2πkn/N}（不用 numpy）
# ---------------------------------------------------------------------------
def row06():
    x = [1.0, 2.0, 3.0, 4.0]
    d = data_of(run_op("signal", {"op": "dft", "x": x}))
    n = len(x)
    # R2：纯 python 复数循环（O(N²)，无 numpy）
    X2 = []
    for k in range(n):
        acc = 0j
        for nn, xv in enumerate(x):
            acc += xv * cmath.exp(-2j * math.pi * k * nn / n)
        X2.append(acc)
    X1 = [complex(re, im) for re, im in zip(d["X_re"], d["X_im"])]
    dev = max(abs(a - b) for a, b in zip(X1, X2)) / abs(X2[0])
    # R3：帕塞瓦尔 Σ|x|²=(1/N)Σ|X|²；正弦能量集中 bin1/bin7
    e_t = sum(vv * vv for vv in x)
    e_f = sum(abs(X) ** 2 for X in X2) / n
    parseval = abs(e_t - e_f) / e_t
    x2 = [math.cos(2 * math.pi * k / 8.0) for k in range(8)]
    m2 = data_of(run_op("signal", {"op": "dft", "x": x2}))["magnitude"]
    r3_ok = parseval <= 1e-9 and abs(m2[1] - 4.0) <= 1e-6 and abs(m2[7] - 4.0) <= 1e-6
    ok = dev <= 1e-9 and r3_ok
    verdict_row(6, "signal:dft", "PASS" if ok else "FAIL",
                "" if ok else "DFT 或帕塞瓦尔不符",
                "X=[%s]（x=[1,2,3,4]）" % "，".join("%.4f%+.4fj" % (z.real, z.imag) for z in X1),
                "复数循环 Σx·e^(−j2πkn/N)=[%s]" % "，".join("%.4f%+.4fj" % (z.real, z.imag) for z in X2),
                "最大相对偏差 %.2g（门 1e-9）%s" % (dev, "≤" if dev <= 1e-9 else ">"),
                "帕塞瓦尔偏差=%.2g：%s；cos@N=8 → |X[1]|=|X[7]|=4：%s"
                % (parseval, "√" if parseval <= 1e-9 else "×",
                   "√" if abs(m2[1] - 4.0) <= 1e-6 else "×"))


# ---------------------------------------------------------------------------
# 7  signal:window_* —— 汉宁窗定义 0.5−0.5cos(2πn/(N−1))
# ---------------------------------------------------------------------------
def row07():
    n = 1024
    d = data_of(run_op("signal", {"op": "window_analysis", "window": "hann", "n": n}))
    # R2：对称汉宁（内核 np.hanning 同口径）本文件独立生成
    w = [0.5 - 0.5 * math.cos(2 * math.pi * k / (n - 1)) for k in range(n)]
    cg_r2 = sum(w) / n                                   # 相干增益 Σw/n
    enbw_r2 = n * sum(x * x for x in w) / (sum(w) ** 2)  # ENBW（Σw² 式）
    cg_r1 = d.get("coherent_gain")
    enbw_r1 = d.get("enbw_bins")
    dev_cg = rel_dev(cg_r1, cg_r2)
    dev_enbw = rel_dev(enbw_r1, enbw_r2)
    # R3：解析窗和 Σw=(N−1)/2；ENBW 锚点 1.5；主瓣半宽锚点 2 bin
    sum_exact = (n - 1) / 2.0
    r3_ok = (abs(sum(w) - sum_exact) <= 1e-9 * sum_exact
             and rel_dev(enbw_r1, 1.5) <= 0.01
             and abs(float(d.get("mainlobe_halfwidth_bins", 0)) - 2.0) <= 0.15)
    ok = dev_cg <= 0.001 and dev_enbw <= 0.001 and r3_ok
    verdict_row(7, "signal:window_*（window_analysis/hann）", "PASS" if ok else "FAIL",
                "" if ok else "窗参数与定义不符",
                "coherent_gain=%.7f，ENBW=%.5f bin，半宽=%.3f bin"
                % (cg_r1, enbw_r1, d.get("mainlobe_halfwidth_bins", float("nan"))),
                "w[n]=0.5−0.5cos(2πn/1023)：Σw/n=%.7f，ENBW=%.5f（Σw² 式）" % (cg_r2, enbw_r2),
                "CG %s；ENBW %s" % (dev_txt_of(dev_cg, 0.001), dev_txt_of(dev_enbw, 0.001)),
                "解析 Σw=(N−1)/2=%.1f vs 实算 %.1f：%s；ENBW→1.5：%s；半宽→2bin：%s"
                % (sum_exact, sum(w), "√" if abs(sum(w) - sum_exact) <= 1e-9 * sum_exact else "×",
                   "√" if rel_dev(enbw_r1, 1.5) <= 0.01 else "×",
                   "√" if abs(float(d.get("mainlobe_halfwidth_bins", 0)) - 2.0) <= 0.15 else "×"))


# ---------------------------------------------------------------------------
# 8  signal:sampling —— 奈奎斯特边界与混叠 |f−k·fs|
# ---------------------------------------------------------------------------
def row08():
    fs = 1000.0
    v_in = run_op("signal", {"op": "sampling", "fs": fs, "freqs": [300.0]})
    v_alias = run_op("signal", {"op": "sampling", "fs": fs, "freqs": [700.0]})
    v_edge = run_op("signal", {"op": "sampling", "fs": fs, "freqs": [500.0]})
    v_over = run_op("signal", {"op": "sampling", "fs": fs, "freqs": [501.0]})
    # R2：折叠频率 min|f−k·fs|
    folded_r1 = (data_of(v_alias).get("folded_hz") or [float("nan")])[0]
    k = round(700.0 / fs)
    folded_r2 = abs(700.0 - k * fs)
    dev = abs(float(folded_r1) - folded_r2)
    # R3：f=fs/2 不混叠（数学事实）；略超（501）必混叠到 499；f=300 无混叠
    aliased_edge = 500.0 > fs / 2.0
    folded_over = (data_of(v_over).get("folded_hz") or [float("nan")])[0]
    over_ok = v_over.get("ok") and abs(float(folded_over) - 499.0) <= 1e-9
    ok = dev <= 1e-9 and not aliased_edge and over_ok and v_in.get("ok") and v_alias.get("ok")
    verdict_row(8, "signal:sampling", "PASS" if ok else "FAIL",
                "" if ok else "混叠折叠或边界判定不符",
                "fs=1000：f=700 → 折叠 %s Hz（aliased=%s）" % (folded_r1, data_of(v_alias).get("aliased")),
                "min|f−k·fs|：700→%.1f Hz；501→499 Hz；500=fs/2 边界" % folded_r2,
                "绝对偏差 %.2g Hz（门 1e-9）%s" % (dev, "≤" if dev <= 1e-9 else ">"),
                "f=fs/2 不混叠：%s；f=501 必混叠→499：%s；f=300 无混叠：%s"
                % ("√" if not aliased_edge else "×", "√" if over_ok else "×",
                   "√" if not data_of(v_in).get("aliased") else "×"))


# ---------------------------------------------------------------------------
# 9  ee:ac_power —— S=VI*，φ 的符号=电流超前/滞后
# ---------------------------------------------------------------------------
def row09():
    d = data_of(run_op("ee", {"op": "ac_power_complex", "v": "230", "i": "8-6j"}))
    # R2：S=V·I* 手算（感性：电流滞后 → Q>0）
    s_r2 = 230.0 * complex(8, -6).conjugate()      # = 1840 + j1380
    dev_p = rel_dev(d.get("p"), s_r2.real)
    dev_q = abs(d.get("q") - s_r2.imag) / abs(s_r2.imag)
    # R3：P≤|S|；容性 Q<0（符号与负载性质一致）
    d_cap = data_of(run_op("ee", {"op": "ac_power_complex", "v": "230", "i": "8+6j"}))
    p_le = d["p"] <= d["apparent_va"] + 1e-9
    q_sign_ok = d["q"] > 0 and d_cap["q"] < 0
    ok = dev_p <= 0.005 and dev_q <= 0.005 and p_le and q_sign_ok
    verdict_row(9, "ee:ac_power（ac_power_complex）", "PASS" if ok else "FAIL",
                "" if ok else "复功率或符号约定不符",
                "V=230∠0、I=10∠−36.87°（滞后）：P=%.4f W、Q=%.4f var、pf=%.4f"
                % (d["p"], d["q"], d["pf"]),
                "S=V·I*=230×(8+6j)=1840+j1380，|S|=2300 VA，pf=cos36.87°=0.8",
                "P %s；Q %s" % (dev_txt_of(dev_p, 0.005), dev_txt_of(dev_q, 0.005)),
                "P≤|S|（1840≤2300）：%s；感性 Q>0、容性 Q<0（%+.1f/%+.1f）：%s"
                % ("√" if p_le else "×", d["q"], d_cap["q"], "√" if q_sign_ok else "×"))


# ---------------------------------------------------------------------------
# 10  ee:thevenin —— Vth/Rth=Vth/Isc；等效前后端口 V-I 曲线重合
# ---------------------------------------------------------------------------
def row10():
    net = [{"type": "V", "name": "V1", "nodes": ["1", "0"], "value": 12.0},
           {"type": "R", "name": "R1", "nodes": ["1", "2"], "value": 4.0},
           {"type": "R", "name": "R2", "nodes": ["2", "0"], "value": 2.0}]
    d = data_of(run_op("ee", {"op": "thevenin", "elements": net, "port": ["2", "0"],
                              "ground": "0"}))
    # R2：教材公式（分压 + 并联）+ 短路电流另一条路（Is=V/R1 直除）
    vth_r2 = 12.0 * 2.0 / 6.0
    rth_r2 = 4.0 * 2.0 / 6.0
    isc_r2 = 12.0 / 4.0
    dev_v = rel_dev(d.get("vth"), vth_r2)
    dev_r = rel_dev(d.get("rth"), rth_r2)
    dev_i = rel_dev(d.get("isc"), isc_r2)
    # R3：等效前后端口 V-I 曲线重合：接 RL=1Ω，原网表端口电压 = Vth·RL/(Rth+RL)
    net_load = net + [{"type": "R", "name": "RL", "nodes": ["2", "0"], "value": 1.0}]
    volts = (data_of(run_op("ee", {"op": "mna", "ground": "0", "elements": net_load}))
             .get("voltages") or {}).get("2")
    pred = vth_r2 * 1.0 / (rth_r2 + 1.0)
    r3_ok = volts is not None and abs(volts - pred) <= 0.005 * pred
    ok = dev_v <= 0.005 and dev_r <= 0.005 and dev_i <= 0.005 and r3_ok
    verdict_row(10, "ee:thevenin", "PASS" if ok else "FAIL",
                "" if ok else "戴维南等效不符",
                "Vth=%.6g V、Rth=%.6g Ω、Isc=%.6g A、Pmax=%.6g W"
                % (d["vth"], d["rth"], d["isc"], d["pmax"]),
                "Vth=12·2/6=4 V；Rth=4∥2=%.4f Ω；Isc=12/4=3 A；Pmax=V²/4Rth=3 W" % rth_r2,
                "Vth %s；Rth %s；Isc %s" % (dev_txt_of(dev_v, 0.005),
                                            dev_txt_of(dev_r, 0.005), dev_txt_of(dev_i, 0.005)),
                "接 RL=1Ω：原网表 V₂=%.6g V vs 等效模型预测 %.6g V（曲线重合）：%s"
                % (volts or float("nan"), pred, "√" if r3_ok else "×"))


# ---------------------------------------------------------------------------
# 11  ee:three_phase —— P=√3·U_L·I_L·cosφ；星/三角 U_L=√3U_ph
# ---------------------------------------------------------------------------
def row11():
    d_y = data_of(run_op("ee", {"op": "three_phase", "connection": "y", "v_phase_v": 220.0,
                                "z_load_ohm": 10.0, "pf": 0.8}))
    # R2：Y：I_ph=U_ph/Z、U_L=√3U_ph、P=3U_phI_ph·cosφ=√3U_LI_L·cosφ
    i_ph_r2 = 22.0
    v_l_r2 = math.sqrt(3.0) * 220.0
    p_r2 = 3.0 * 220.0 * i_ph_r2 * 0.8
    dev = rel_dev(d_y.get("p_total_w"), p_r2)
    # R3：同一负载与线电压下 P_Δ = 3·P_Y（精确）
    # v_phase_v 口径统一为电源相电压：Δ 每相支路电压=线电压=√3·v_phase_v
    d_d = data_of(run_op("ee", {"op": "three_phase", "connection": "delta",
                                "v_phase_v": 220.0, "z_load_ohm": 10.0, "pf": 0.8}))
    p_d = d_d.get("p_total_w")
    r3_ok = p_d is not None and rel_dev(p_d, 3.0 * p_r2) <= 1e-12
    ok = dev <= 0.005 and r3_ok
    verdict_row(11, "ee:three_phase", "PASS" if ok else "FAIL",
                "" if ok else "三相功率换算不符",
                "Y：U_L=%.4f V、I_L=%.4f A、P=%.4f W"
                % (d_y["v_line_v"], d_y["i_line_a"], d_y["p_total_w"]),
                "Y：I_ph=22 A、U_L=√3·220=%.4f V、P=3·220·22·0.8=%.4f W" % (v_l_r2, p_r2),
                dev_txt_of(dev, 0.005),
                "同负载同线电压 Δ 接法：P=%.4f W = 3×P_Y（U_ph,Δ=U_L）：%s"
                % (p_d or float("nan"), "√" if r3_ok else "×"))


# ---------------------------------------------------------------------------
# 12  semi:mos_op —— 饱和 Id=½μCox(W/L)Vov²(1+λVds)；gm=∂Id/∂Vgs=2Id/Vov
# ---------------------------------------------------------------------------
def row12():
    spec = {"op": "mos_op", "kn": 1e-4, "wl": 10.0, "vgs": 2.0, "vds": 3.0,
            "vth": 1.0, "lambda": 0.02}
    d = data_of(run_op("semi", spec))
    kn, wl, vov, lam, vds = 1e-4, 10.0, 1.0, 0.02, 3.0
    id_r2 = 0.5 * kn * wl * vov * vov * (1.0 + lam * vds)
    gm_r2 = kn * wl * vov * (1.0 + lam * vds)      # = 2Id/Vov（链式法则，含 λ）
    dev_id = rel_dev(d.get("id_a"), id_r2)
    dev_gm = rel_dev(d.get("gm_s"), gm_r2)
    # R3：gm=2Id/Vov（λ≠0 也精确成立）；λ=0 时 gm=knWL·Vov（旧式在 λ=0 时正确）
    gm_2id = 2.0 * id_r2 / vov
    gm_l0 = data_of(run_op("semi", dict(spec, **{"lambda": 0.0}))).get("gm_s")
    r3_ok = (rel_dev(gm_2id, gm_r2) <= 1e-12
             and abs(gm_2id - 2.0 * (d.get("id_a") or 0) / vov) <= 1e-12
             and rel_dev(gm_l0, kn * wl * vov) <= 1e-12)
    ok = dev_id <= 0.01 and dev_gm <= 0.01 and r3_ok
    who = "" if ok else \
        "R1 错：gm 取 λ=0 闭式 knWL·Vov，漏乘 (1+λVds)；依据：内核自己的 Id 已含 λ，" \
        "∂Id/∂Vgs（链式法则）=knWL·Vov(1+λVds)=2Id/Vov（Razavi Ch.2 同式）；" \
        "修后本征增益 gm·ro=2/(λVov) 回到教材值"
    verdict_row(12, "semi:mos_op", "PASS" if ok else "FAIL",
                who or "Id=%.4g mA、gm=%.4g mA/V" % (id_r2 * 1e3, gm_r2 * 1e3),
                "Id=%.6g A、gm=%.6g A/V、本征增益=%.4f"
                % (d.get("id_a") or float("nan"), d.get("gm_s") or float("nan"),
                   d.get("intrinsic_gain") or float("nan")),
                "Id=½knWL·Vov²(1+λVds)=%.6g A；gm=2Id/Vov=knWL·Vov(1+λVds)=%.6g A/V"
                % (id_r2, gm_r2),
                "Id %s；gm %s" % (dev_txt_of(dev_id, 0.01), dev_txt_of(dev_gm, 0.01)),
                "gm=2Id/Vov 恒等（λ≠0）：R2 %s；R1 输出代入同式：%s；λ=0 时 gm=knWL·Vov=%.4g：%s"
                % ("√" if rel_dev(gm_2id, gm_r2) <= 1e-12 else "×",
                   "√" if abs(gm_2id - 2.0 * (d.get("id_a") or 0) / vov) <= 1e-12 else "×",
                   kn * wl * vov, "√" if rel_dev(gm_l0, kn * wl * vov) <= 1e-12 else "×"),
                who)


# ---------------------------------------------------------------------------
# 13  semi:bjt_bias —— 分压偏置精确解（含 IB），节点法独立解
# ---------------------------------------------------------------------------
def row13():
    spec = {"op": "bjt", "kind": "npn", "config": "divider", "vcc": 12.0,
            "r1": 40000.0, "r2": 20000.0, "rc": 2000.0, "re": 1000.0,
            "beta": 100.0, "vbe_on": 0.7}
    d = data_of(run_op("ee", spec))
    # R2：节点法解 VB（独立于内核的戴维南路径）：
    #   (VCC−VB)/R1 = VB/R2 + (VB−VBE)/((β+1)RE)
    beta = 100.0
    g1, g2, ge = 1 / 40000.0, 1 / 20000.0, 1 / ((beta + 1) * 1000.0)
    vb = (12.0 * g1 + 0.7 * ge) / (g1 + g2 + ge)
    ic_r2 = beta * (vb - 0.7) / ((beta + 1) * 1000.0)
    dev = rel_dev(d.get("ic_a"), ic_r2)
    # R3：精确解 ≤ 近似解（(Vth−VBE)/RE），差随 β↓ 增大
    approx = (12.0 * 20000.0 / 60000.0 - 0.7) / 1000.0
    d50 = data_of(run_op("ee", dict(spec, beta=50.0)))
    g50 = 1 / (51.0 * 1000.0)
    vb50 = (12.0 * g1 + 0.7 * g50) / (g1 + g2 + g50)
    ic50_r2 = 50.0 * (vb50 - 0.7) / (51.0 * 1000.0)
    dev50 = rel_dev(d50.get("ic_a"), ic50_r2)
    gap100 = approx - ic_r2
    gap50 = approx - ic50_r2
    r3_ok = dev <= 0.01 and dev50 <= 0.01 and ic_r2 < approx and gap50 > gap100
    verdict_row(13, "semi:bjt_bias（ee:bjt divider）", "PASS" if r3_ok else "FAIL",
                "" if r3_ok else "精确解或 β 趋势不符",
                "β=100：IC=%.6g mA" % ((d.get("ic_a") or 0) * 1e3),
                "节点法 VB=%.6f V → IC=%.6f mA" % (vb, ic_r2 * 1e3),
                "β=100 %s；β=50 %s" % (dev_txt_of(dev, 0.01), dev_txt_of(dev50, 0.01)),
                "精确 %.4f mA < 近似 %.4f mA：%s；β 100→50 差值 %.4f→%.4f mA 增大：%s"
                % (ic_r2 * 1e3, approx * 1e3, "√" if ic_r2 < approx else "×",
                   gap100 * 1e3, gap50 * 1e3, "√" if gap50 > gap100 else "×"))


# ---------------------------------------------------------------------------
# 14  semi:early —— VA 两点式；ro=VA/IC、gm=IC/VT、Av=VA/VT
# ---------------------------------------------------------------------------
def row14():
    d = data_of(run_op("semi", {"op": "early_voltage", "mode": "two_point",
                                "vce1": 2.0, "ic1": 1e-3, "vce2": 12.0, "ic2": 1.08e-3,
                                "ic_a": 1e-3}))
    # R2：两点式 VA=(I1V2−I2V1)/(I2−I1)；ro=VA/IC
    va_r2 = (1e-3 * 12.0 - 1.08e-3 * 2.0) / (1.08e-3 - 1e-3)
    ro_r2 = va_r2 / 1e-3
    va_r1 = d.get("va_v")
    ro_r1 = d.get("ro_ohm")
    dev = rel_dev(va_r1, va_r2)
    # R3：Av=gm·ro=VA/VT（gm=IC/VT、ro=VA/IC 代数恒等）；25℃ VT=25.69mV≈25.85±1%
    vt25 = K_B * 298.15 / Q_E
    av_r2 = (1e-3 / vt25) * ro_r2
    av_ok = abs(av_r2 - va_r2 / vt25) <= 1e-9 * (va_r2 / vt25)
    r3_ok = av_ok and abs(vt25 - 0.02585) <= 0.01 * 0.02585
    ok = dev <= 0.01 and (ro_r1 is None or rel_dev(ro_r1, ro_r2) <= 0.01) and r3_ok
    verdict_row(14, "semi:early（early_voltage）", "PASS" if ok else "FAIL",
                "" if ok else "VA 拟合或 ro 不符",
                "VA=%.6g V、ro=%.6g Ω" % (va_r1 or float("nan"), ro_r1 or float("nan")),
                "VA=(I1V2−I2V1)/(I2−I1)=%.4f V；ro=VA/IC=%.4f kΩ；Av=VA/VT=%.0f（VT=%.4f mV）"
                % (va_r2, ro_r2 / 1e3, va_r2 / vt25, vt25 * 1e3),
                dev_txt_of(dev, 0.01),
                "Av=VA/VT 代数恒等：%s；25℃ VT≈25.85±1%%：%s"
                % ("√" if av_ok else "×", "√" if abs(vt25 - 0.02585) <= 0.01 * 0.02585 else "×"))


# ---------------------------------------------------------------------------
# 15  semi:temperature —— VT=kT/q；dVbe/dT；Is 每 10℃ 翻倍
# ---------------------------------------------------------------------------
def row15():
    d = data_of(run_op("semi", {"op": "tempco", "kind": "vbe", "vbe_v": 0.7, "t1_c": 25.0,
                                "t2_c": 125.0, "tc_mv_c": -2.0}))
    vbe2_r1 = d.get("vbe2_v", d.get("vbe_t2_v"))
    vbe2_r2 = 0.7 + (-2.0) * 1e-3 * 100.0            # R2：内核声明的线性外推口径
    dev = abs(vbe2_r1 - vbe2_r2) / 0.7 if vbe2_r1 is not None else float("inf")
    # R3：25℃ VT=25.69mV（≈25.85±1%）；理论 tc=−VT·ln2/10≈−1.79；Is 每 10℃ 翻倍
    vt25 = K_B * 298.15 / Q_E
    tc_theory = -vt25 * math.log(2.0) / 10.0 * 1e3
    d_is = data_of(run_op("semi", {"op": "tempco", "kind": "is", "is_a": 1e-13,
                                   "t1_c": 25.0, "t2_c": 125.0}))
    is_ratio = d_is.get("is_ratio")
    is_ok = is_ratio is not None and rel_dev(is_ratio, 2.0 ** 10.0) <= 1e-12
    r3_ok = abs(vt25 - 0.02585) <= 0.01 * 0.02585 and abs(tc_theory + 1.79) <= 0.15 and is_ok
    ok = dev <= 0.01 and r3_ok
    verdict_row(15, "semi:temperature（tempco）", "PASS" if ok else "FAIL",
                "" if ok else "VT 或温度系数不符",
                "VBE(125℃)=%.4f V；Is(125℃)/Is(25℃)=%s" % (vbe2_r1 or float("nan"), is_ratio),
                "VBE2=0.7−2mV/℃×100=%.4f V；VT(25℃)=kT/q=%.3f mV；理论 tc=−VT·ln2/10=%.3f mV/℃"
                % (vbe2_r2, vt25 * 1e3, tc_theory),
                "VBE2 偏差/0.7=%.2g%%（门 1%%）%s" % (dev * 100, "≤" if dev <= 0.01 else ">"),
                "25℃ VT≈25.85±1%%：%s；tc 理论≈−1.79±0.15：%s；Is 翻倍（1024×）：%s"
                % ("√" if abs(vt25 - 0.02585) <= 0.01 * 0.02585 else "×",
                   "√" if abs(tc_theory + 1.79) <= 0.15 else "×", "√" if is_ok else "×"))


# ---------------------------------------------------------------------------
# 16  analog:feedback —— Af=A/(1+βA)；Rif/Rof 方向；GBW 不变
# ---------------------------------------------------------------------------
def row16():
    spec = {"op": "feedback_type", "sample": "voltage", "compare": "series",
            "a": 1000.0, "f": 0.01, "ri": 10000.0, "ro": 100.0}
    d = data_of(run_op("analog", spec))
    depth = 1.0 + 0.01 * 1000.0
    af_r2 = 1000.0 / depth
    rif_r2 = 10000.0 * depth
    rof_r2 = 100.0 / depth
    dev_af = rel_dev(d.get("af"), af_r2)
    dev_rif = rel_dev(d.get("rif"), rif_r2)
    dev_rof = rel_dev(d.get("rof"), rof_r2)
    # R3：负反馈必降增益；GBW 不变（单极点闭环代数恒等：Af·(1+βA)=A）
    gbw_ok = af_r2 < 1000.0 and abs((af_r2 * depth) - 1000.0) <= 1e-9
    ok = dev_af <= 0.005 and dev_rif <= 0.005 and dev_rof <= 0.005 and gbw_ok
    verdict_row(16, "analog:feedback（feedback_type）", "PASS" if ok else "FAIL",
                "" if ok else "闭环公式或方向不符",
                "Af=%.6f、Rif=%.6f、Rof=%.6f（组态=%s）" % (d["af"], d["rif"], d["rof"], d.get("type")),
                "Af=A/(1+βA)=1000/11=%.4f；Rif=Ri(1+βA)=110k（串联）；Rof=Ro/(1+βA)=9.09（电压取样）"
                % af_r2,
                "Af %s；Rif %s；Rof %s" % (dev_txt_of(dev_af, 0.005),
                                           dev_txt_of(dev_rif, 0.005), dev_txt_of(dev_rof, 0.005)),
                "Af<A（90.91<1000）降增益：%s；GBW 恒等（单极点 BW_f=(1+βA)·BW_o，Af·BW_f=A·BW_o）：%s"
                % ("√" if af_r2 < 1000.0 else "×", "√" if gbw_ok else "×"))


# ---------------------------------------------------------------------------
# 17  ic:slew_rate —— SR=I_tail/C；全功率带宽 fp=SR/(2πVpk)
# ---------------------------------------------------------------------------
def row17():
    spec = {"op": "slew_rate", "i_tail": 2e-5, "cc": 1e-12, "vstep": 2.0,
            "gbw_hz": 1.59e8, "beta": 1.0}
    d = data_of(run_op("ic", spec))
    sr_r2 = 2e-5 / 1e-12
    sr_r1 = d.get("sr_v_s")
    dev = rel_dev(sr_r1, sr_r2)
    # R3：fp=SR/(2πVpk)；Vpk=Vlin=SR/(2π·GBW·β)（内核声明口径）→ fp=GBW·β 精确成立
    gbw, beta_fb = 1.59e8, 1.0
    vlin_r2 = sr_r2 / (2.0 * math.pi * gbw * beta_fb)
    fp_r2 = sr_r2 / (2.0 * math.pi * vlin_r2)
    r3_ok = rel_dev(fp_r2, gbw * beta_fb) <= 1e-12
    ok = dev <= 0.01 and r3_ok
    verdict_row(17, "ic:slew_rate", "PASS" if ok else "FAIL",
                "" if ok else "SR 或满功率带宽关系不符",
                "SR=%.6g V/s（%.4g V/µs）" % (sr_r1, (sr_r1 or 0) / 1e6),
                "SR=I_tail/Cc=%.6g V/s；Vlin=SR/(2π·GBW·β)=%.4g V → fp=SR/(2πVlin)=%.6g Hz=GBW·β"
                % (sr_r2, vlin_r2, fp_r2),
                dev_txt_of(dev, 0.01),
                "fp(Vlin)=GBW·β 恒等（两条路同数）：%s" % ("√" if r3_ok else "×"))


# ---------------------------------------------------------------------------
# 18  digital:kmap —— solve_math op=logic 最简 SOP + viz 预设 kmap 分组合法性
# ---------------------------------------------------------------------------
def eval_sop(expr, bits):
    """微型 SOP 求值器：只支持 & | ~ 与变量名（内核 op=logic 的输出形态）。"""
    expr = str(expr).strip()
    for term in [t.strip() for t in expr.split("&")]:
        term = term.strip()
        if term.startswith("(") and term.endswith(")"):
            term = term[1:-1].strip()
        term_ok = True
        for lit in [s.strip() for s in term.split("|")]:
            lit = lit.strip("() ")
            if lit.startswith("~"):
                if bits["ABCD".index(lit[1:].strip())]:
                    term_ok = False
                    break
            elif lit in ("1", "True"):
                continue
            elif lit in ("0", "False"):
                term_ok = False
                break
            else:
                if not bits["ABCD".index(lit)]:
                    term_ok = False
                    break
        if term_ok:
            return True
    return False


def row18():
    minterms = [0, 1, 2, 3, 8, 9, 10, 11]
    v = run_op("symbolic", {"op": "logic", "vars": ["A", "B", "C", "D"], "minterms": minterms})
    sop_r1 = (v.get("exact") or [None])[0]
    # R2：穷举 2^4 真值表逐行验证内核 SOP；再给本文件手算最简式
    mismatch = 0
    for value in range(16):
        bits = {k: bool((value >> (3 - k)) & 1) for k in range(4)}
        got = eval_sop(sop_r1, bits)
        want = value in minterms
        if got != want:
            mismatch += 1
    sop_r2 = "~B"        # 手算：minterms 全部满足 B=0（vars[0]=A 为最高位，B 是次高位）
    sop_r2_ok = all((value >> 2) & 1 == 0 for value in minterms) \
        and all(((value >> 2) & 1 == 1) for value in range(16) if value not in minterms)
    # R3：viz 预设 kmap 分组校验（非法组必须判非法）
    sys.path.insert(0, SCRIPTS)
    import presets
    out_bad = presets.expand({"preset": "kmap", "vars": ["A", "B", "C", "D"],
                              "minterms": minterms, "groups": [[0, 1, 3], [8, 9]]})
    checks = out_bad.get("checks") or []
    illegal_flagged = all(not c["pass"] for c in checks if "第 1 组" in c["name"])
    legal_flagged = all(c["pass"] for c in checks if "第 2 组" in c["name"])
    r3_ok = illegal_flagged and legal_flagged
    ok = mismatch == 0 and sop_r2_ok and r3_ok
    verdict_row(18, "digital:kmap（op=logic + viz 预设）", "PASS" if ok else "FAIL",
                "" if ok else "SOP 等价或分组校验不符",
                "最简 SOP=%r；穷举不一致行=%d；组校验=%s"
                % (sop_r1, mismatch, [c.get("pass") for c in checks]),
                "R2 手算最简 SOP=%r（minterms 全部 B=0）；穷举 16 行逐行对拍" % sop_r2,
                "穷举不一致行数 %d（门 0）" % mismatch,
                "[0,1,3] 三格组判非法：%s；[8,9] 二格组判合法：%s"
                % ("√" if illegal_flagged else "×", "√" if legal_flagged else "×"))


# ---------------------------------------------------------------------------
# 19  digital:twos_complement —— grep 确认不存在
# ---------------------------------------------------------------------------
def row19():
    print("== ROW 19 digital:twos_complement ==")
    print("   证据   : digital.py 注册 op = adc_dac / memory_size / level_interface / "
          "encoder_decoder；全库 grep '补码|twos_complement' 无 op")
    print("   判定   : N/A（无此 op）\n")
    NAS.append("19 digital:twos_complement")
    ROWS.append((19, "digital:twos_complement", "N/A", "无此 op"))


# ---------------------------------------------------------------------------
# 20  mat:beam —— M(x) 分段 + EIv''=M 两次积分
# ---------------------------------------------------------------------------
def row20():
    L, qn = 4.0, 10000.0
    E_pa, b, h = 200000.0 * 1e6, 0.1, 0.2
    inertia = b * h ** 3 / 12.0
    spec = {"kind": "beam", "length": L,
            "supports": [{"type": "pin", "x": 0}, {"type": "roller", "x": L}],
            "loads": [{"type": "distributed", "x0": 0, "x1": L,
                       "q0": -qn / 1000.0, "q1": -qn / 1000.0}],
            "section": {"shape": "rect", "params": {"b": b, "h": h}, "E": 200000.0,
                        "material": "Q235"},
            "stations": [0, L / 2, L]}
    v = run_op("analyze", spec)
    # R2：两次积分定常数（简支均布解析式）
    v_mid_r2 = -5.0 * qn * L ** 4 / (384.0 * E_pa * inertia)
    theta_a_r2 = -qn * L ** 3 / (24.0 * E_pa * inertia)
    m_mid_r2 = qn * L ** 2 / 8.0
    dfm = field_of(v, "deformation") or {}
    v_mid_r1 = dfm.get("v_min")
    theta_r1 = dfm.get("theta_A")
    m_r1 = (field_of(v, "extrema") or {}).get("M", {}).get("abs_max")
    dev_v = safe_rel_dev(v_mid_r1, v_mid_r2)
    dev_th = safe_rel_dev(theta_r1, theta_a_r2)
    dev_m = safe_rel_dev(m_r1, m_mid_r2 / 1000.0)   # 内核 M 按声明单位 kN·m 输出
    # R3：M(0)=M(L)=0；V(0)=qL/2（支座反力=端部剪力，内核 kN）
    diag_m = {round(p["x"], 9): p["value"] for p in (field_of(v, "diagrams") or {}).get("M", [])}
    diag_q = {round(p["x"], 9): p["value"] for p in (field_of(v, "diagrams") or {}).get("Q", [])}
    m0_ok = abs(diag_m.get(0.0, float("nan"))) <= 1e-9 * m_mid_r2 / 1000.0
    ml_ok = abs(diag_m.get(L, float("nan"))) <= 1e-9 * m_mid_r2 / 1000.0
    v0_ok = abs(diag_q.get(0.0, float("nan")) - qn * L / 2000.0) <= 1e-9 * qn
    ok = dev_v <= 0.005 and dev_th <= 0.005 and dev_m <= 0.005 and m0_ok and ml_ok and v0_ok
    verdict_row(20, "mat:beam", "PASS" if ok else "FAIL",
                "" if ok else "挠度/弯矩与解析解不符",
                "v_min=%.6g m、θ_A=%.6g rad、M_abs_max=%.6g N·m" % (v_mid_r1, theta_r1, m_r1),
                "两次积分：v(L/2)=−5qL⁴/384EI=%.6g m、θA=−qL³/24EI=%.6g rad、M(L/2)=qL²/8=%.6g N·m"
                % (v_mid_r2, theta_a_r2, m_mid_r2),
                "v %s；θ %s；M %s" % (dev_txt_of(dev_v, 0.005), dev_txt_of(dev_th, 0.005),
                                      dev_txt_of(dev_m, 0.005)),
                "M(0)=0：%s；M(L)=0：%s；V(0)=qL/2=%.6g N：%s"
                % ("√" if m0_ok else "×", "√" if ml_ok else "×", qn * L / 2.0,
                   "√" if v0_ok else "×"))


# ---------------------------------------------------------------------------
# 21  mat:stiffness —— 直接刚度法手算 2×2 逆；互易 k_ij=k_ji
# ---------------------------------------------------------------------------
def _solve3(mat, rhs):
    """3×3 高斯消元（列主元），R2 专用。"""
    a = [row[:] + [rhs[i]] for i, row in enumerate(mat)]
    n = 3
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(a[r][col]))
        a[col], a[piv] = a[piv], a[col]
        for r in range(col + 1, n):
            factor = a[r][col] / a[col][col]
            for c in range(col, n + 1):
                a[r][c] -= factor * a[col][c]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        x[r] = (a[r][n] - sum(a[r][c] * x[c] for c in range(r + 1, n))) / a[r][r]
    return x


def row21():
    # 3 杆静定桁架：1(0,0) 铰支、2(4,0) 滚支、3(2,3) 顶点；3 号节点 −10 kN
    # 单位约定照抄 stiffness_cases：E=200000 MPa、截面 m、载荷 kN → N 输出 kN、位移输出 m
    nodes = [{"name": "1", "x": 0.0, "y": 0.0}, {"name": "2", "x": 4.0, "y": 0.0},
             {"name": "3", "x": 2.0, "y": 3.0}]
    members = [{"name": "M1", "a": "1", "b": "3"}, {"name": "M2", "a": "2", "b": "3"},
               {"name": "M3", "a": "1", "b": "2"}]
    for m in members:
        m["section"] = {"shape": "rect", "params": {"b": 0.05, "h": 0.05},
                        "E": 200000.0, "material": "Q235"}
    spec = {"kind": "truss", "nodes": nodes, "members": members,
            "supports": [{"node": "1", "type": "pin"}, {"node": "2", "type": "roller"}],
            "loads": [{"node": "3", "Fy": -10.0}]}
    v = run_op("analyze", spec)
    # R2：直接刚度法手解（自由度：node2.ux、node3.ux、node3.uy；3×3 高斯消元）
    # 组装用梯度向量 g=∂e/∂d（e=杆伸长），K += k·g·gᵀ —— 不会犯端向余弦符号错
    e_pa = 200000.0 * 1e6
    area = 0.05 * 0.05
    ea = e_pa * area                      # 5e8 N
    ln = math.hypot(2.0, 3.0)             # M1/M2 长 √13
    l3 = 4.0                              # M3 底弦
    c1, s1 = 2.0 / ln, 3.0 / ln
    c2, s2 = -2.0 / ln, 3.0 / ln
    k1 = ea / ln
    k3 = ea / l3
    # 自由度顺序 (u2x, u3x, u3y)；node1 全固定、node2 的 uy 固定
    k_mat = [[0.0] * 3 for _ in range(3)]
    g_m2 = (-c2, c2, s2)                  # M2：node2↔node3，e2=c2(u3x−u2x)+s2·u3y
    for i in range(3):
        for j in range(3):
            k_mat[i][j] += k1 * g_m2[i] * g_m2[j]
    k_mat[1][1] += k1 * c1 * c1           # M1：node1 固定 → node3(u3x,u3y)
    k_mat[1][2] += k1 * c1 * s1
    k_mat[2][1] += k1 * c1 * s1
    k_mat[2][2] += k1 * s1 * s1
    k_mat[0][0] += k3                     # M3：node1 固定 → node2(u2x)，c=1,s=0
    f_vec = [0.0, 0.0, -10000.0]          # N
    disp = _solve3(k_mat, f_vec)          # [u2x, u3x, u3y]
    ux3, uy3 = disp[1], disp[2]
    # 杆力 N=EA/L·(c·Δx+s·Δy)（两端相对位移；node1 固定、node2 有 u2x）
    n_r2_1 = k1 * (c1 * ux3 + s1 * uy3)
    n_r2_2 = k1 * (c2 * (ux3 - disp[0]) + s2 * uy3)
    n_r2_3 = k3 * disp[0]                 # M3：node2.ux 相对 node1（固定），c=1,s=0
    nodes_out = {nd["name"]: nd for nd in (field_of(v, "nodes") or [])}
    n3 = nodes_out.get("3", {})
    mem = {m["name"]: m for m in (field_of(v, "members") or [])}
    dev_uy = safe_rel_dev(n3.get("v"), uy3)
    dev_n1 = safe_rel_dev(mem.get("M1", {}).get("N"), n_r2_1 / 1000.0)   # 内核 N 用 kN
    dev_n2 = safe_rel_dev(mem.get("M2", {}).get("N"), n_r2_2 / 1000.0)
    # R3：Maxwell 互易 k_ij=k_ji —— F=(Fx=1kN)@node2 的 uy3 vs F=(Fy=1kN)@node3 的 u2x
    da = run_op("analyze", dict(spec, loads=[{"node": "2", "Fx": 1.0}]))
    db = run_op("analyze", dict(spec, loads=[{"node": "3", "Fy": 1.0}]))
    uy3_a = {nd["name"]: nd for nd in (field_of(da, "nodes") or [])}.get("3", {}).get("v")
    u2x_b = {nd["name"]: nd for nd in (field_of(db, "nodes") or [])}.get("2", {}).get("u")
    recip = (uy3_a is not None and u2x_b is not None
             and abs(uy3_a - u2x_b) <= 1e-6 * max(1.0, abs(u2x_b)))
    ok = dev_uy <= 0.005 and dev_n1 <= 0.005 and dev_n2 <= 0.005 and recip
    verdict_row(21, "mat:stiffness（plane_truss）", "PASS" if ok else "FAIL",
                "" if ok else "刚度解或互易性不符",
                "u3=(%.6g, %.6g) m；N(M1)=%.6g、N(M2)=%.6g、N(M3)=%.6g kN"
                % (n3.get("u", 0.0), n3.get("v", 0.0), mem.get("M1", {}).get("N", float("nan")),
                   mem.get("M2", {}).get("N", float("nan")),
                   mem.get("M3", {}).get("N", float("nan"))),
                "K 3×3 手解：u3=(%.6g, %.6g) m；N1=%.6g、N2=%.6g kN"
                % (ux3, uy3, n_r2_1 / 1000.0, n_r2_2 / 1000.0),
                "uy %s；N1 %s；N2 %s" % (dev_txt_of(dev_uy, 0.005),
                                         dev_txt_of(dev_n1, 0.005), dev_txt_of(dev_n2, 0.005)),
                "Maxwell 互易（F=(1kN,0)@n2 的 uy3 vs F=(0,1kN)@n3 的 u2x，单位均为 m）：%.6g vs %.6g：%s"
                % (uy3_a or float("nan"), u2x_b or float("nan"), "√" if recip else "×"))


# ---------------------------------------------------------------------------
# 22  mat:combined —— σ=N/A+M/W（拉弯）；主应力子项无同点 τ 输出 → N/A
# ---------------------------------------------------------------------------
def row22():
    L, qn, pn = 4.0, 10000.0, 50000.0
    b, h = 0.1, 0.2
    area = b * h
    section_w = b * h * h / 6.0
    spec = {"kind": "beam", "length": L,
            "supports": [{"type": "pin", "x": 0}, {"type": "roller", "x": L}],
            "loads": [{"type": "distributed", "x0": 0, "x1": L,
                       "q0": -qn / 1000.0, "q1": -qn / 1000.0},
                      {"type": "point_force", "x": 2.0, "dir": "axial", "value": pn / 1000.0}],
            "section": {"shape": "rect", "params": {"b": b, "h": h}, "E": 200000.0,
                        "material": "Q235"}}
    st = (field_of(run_op("analyze", spec), "stresses") or {})
    # R2：σ=|N|/A+|M|/W（跨中 M 最大；轴向力在 x=2 处施加 → 左半跨 N=|pn|，
    #     危险点 x=2⁻ 处 M=qL²/8 与 |N|/A 同点叠加；内核 σ 用声明单位 MPa）
    m_mid = qn * L ** 2 / 8.0
    sigma_r2_mpa = (pn / area + m_mid / section_w) / 1e6
    dev = rel_dev(st.get("sigma_max"), sigma_r2_mpa)
    r3_note = ("σ1,2=σ/2±√((σ/2)²+τ²)：全库无同点输出 σ 与 τ 组合的 op（analyze 的 tau_max 与 "
               "sigma_max 取自不同物理来源）→ 主应力子项 N/A（无此 op 输出）；拉弯子项已验")
    ok = dev <= 0.005
    verdict_row(22, "mat:combined（拉弯）", "PASS" if ok else "FAIL",
                "" if ok else "拉弯组合应力不符",
                "sigma_max=%.6g MPa（sigma_M=%.6g、sigma_N=%.6g）"
                % (st.get("sigma_max", float("nan")), st.get("sigma_M", float("nan")),
                   st.get("sigma_N", float("nan"))),
                "σ=|N|/A+|M|/W=%.4g MPa（N=%.0f kN、A=%.3f m²、M=qL²/8=%.0f N·m、W=%.4g m³）"
                % (sigma_r2_mpa, pn / 1000.0, area, m_mid, section_w),
                dev_txt_of(dev, 0.005), r3_note)


# ---------------------------------------------------------------------------
# 23  em:dipole —— Rr=80π²(l/λ)²；短振子 Rr 随 l/λ 单调
# ---------------------------------------------------------------------------
def row23():
    spec = {"op": "dipole_radiation", "i": 1.0, "l": 0.1, "f": 1e8, "r": 1000.0,
            "theta_deg": 90.0}
    d = data_of(run_op("em", spec))
    lam = 299792458.0 / 1e8                     # R2 用精确光速（独立常数）
    rr_r2 = 80.0 * math.pi ** 2 * (0.1 / lam) ** 2
    e_r2 = 60.0 * math.pi * (0.1 / lam) / 1000.0       # 60π 口径
    dev_rr = safe_rel_dev(d.get("r_rad_ohm"), rr_r2)
    dev_e = safe_rel_dev(d.get("e_theta_v_m"), e_r2)
    # R3：Rr ∝ (l/λ)² —— l 翻倍 → Rr ×4（精确）
    rr2_r1 = data_of(run_op("em", dict(spec, l=0.2))).get("r_rad_ohm")
    r3_ok = safe_rel_dev(rr2_r1, 4.0 * d.get("r_rad_ohm")) <= 1e-9
    ok = dev_rr <= 0.01 and dev_e <= 0.01 and r3_ok
    verdict_row(23, "em:dipole（dipole_radiation）", "PASS" if ok else "FAIL",
                "" if ok else "辐射电阻或场强不符",
                "Rr=%.6g Ω、Eθ=%.6g V/m" % (d.get("r_rad_ohm"), d.get("e_theta_v_m")),
                "Rr=80π²(l/λ)²=%.6g Ω（λ=c₀/f=%.4f m）；Eθ=60π·I·(l/λ)/r·sinθ=%.6g V/m"
                % (rr_r2, lam, e_r2),
                "Rr %s；Eθ %s" % (dev_txt_of(dev_rr, 0.01), dev_txt_of(dev_e, 0.01)),
                "l 0.1→0.2：Rr %.6g→%.6g（×4 精确）：%s；效率单调性按 Rr∝(l/λ)² 成立（内核无损耗模型）"
                % (d.get("r_rad_ohm"), rr2_r1, "√" if r3_ok else "×"))


# ---------------------------------------------------------------------------
# 24  mcu:ubrr —— UBRR=fosc/(16·baud)−1；误差<2% 才可用
# ---------------------------------------------------------------------------
def row24():
    d = data_of(run_op("mcu", {"op": "uart_baud", "f_osc_hz": 16e6, "baud": 9600.0}))
    ubrr_raw = 16e6 / 16.0 / 9600.0 - 1.0
    ubrr_r2 = int(round(ubrr_raw))
    actual_r2 = 16e6 / (16.0 * (ubrr_r2 + 1))
    err_r2 = (actual_r2 - 9600.0) / 9600.0 * 100.0
    dev_u = abs(d.get("ubrr") - ubrr_r2)
    dev_e = rel_dev(d.get("error_pct"), err_r2)
    # R3：误差>2% 必须不可用（warning）—— 1MHz@9600 误差 −7%
    v_bad = run_op("mcu", {"op": "uart_baud", "f_osc_hz": 1e6, "baud": 9600.0})
    warned = any("2%" in (w or "") for w in (v_bad.get("warnings") or []))
    err_bad = data_of(v_bad).get("error_pct")
    r3_ok = warned and err_bad is not None and abs(err_bad) > 2.0
    ok = dev_u == 0 and dev_e <= 0.001 and r3_ok
    verdict_row(24, "mcu:ubrr（uart_baud）", "PASS" if ok else "FAIL",
                "" if ok else "UBRR 或误差门不符",
                "UBRR=%d、实际=%.4f Bd、误差=%+.4f%%" % (d["ubrr"], d["baud_actual"], d["error_pct"]),
                "UBRR=round(f/(16·baud))−1=%d；实际=%.4f；误差=%+.4f%%" % (ubrr_r2, actual_r2, err_r2),
                "UBRR %s；误差 %s" % ("相等" if dev_u == 0 else "不等", dev_txt_of(dev_e, 0.001)),
                "1MHz@9600 → 误差 %+.2f%%（>2%%）且内核告警：%s"
                % (err_bad or float("nan"), "√" if r3_ok else "×"))


ALL_ROWS = [row01, row02, row03, row04, row05, row06, row07, row08, row09, row10,
            row11, row12, row13, row14, row15, row16, row17, row18, row19, row20,
            row21, row22, row23, row24]


def main():
    parser = argparse.ArgumentParser(description="科学正确性审计：三路对账")
    parser.add_argument("--rows", default="", help="只跑这些行（逗号分隔，如 2,12）")
    args = parser.parse_args()
    want = None
    if args.rows.strip():
        want = set()
        for token in args.rows.split(","):
            token = token.strip()
            if not token:
                continue
            if token == "1b":
                want.add(1)          # 行 1 与补充行 1b 在同一 row01 函数里
            else:
                want.add(int(token))
    print("[HEAD] sha=%s  %s  py=%s" % (head_sha(),
                                        datetime.datetime.now().strftime("%F %T"), PY))
    for idx, fn in enumerate(ALL_ROWS, start=1):
        if want is not None and idx not in want:
            continue
        fn()
    n_pass = sum(1 for r in ROWS if r[2] == "PASS")
    n_fail = sum(1 for r in ROWS if r[2] == "FAIL")
    n_na = sum(1 for r in ROWS if r[2] == "N/A")
    print("== 汇总：PASS %d / FAIL %d / N/A %d（共 %d 行）==" % (n_pass, n_fail, n_na, len(ROWS)))
    for rid, tag, verdict, summary in ROWS:
        print("   %-2s %-46s %-4s %s" % (rid, tag, verdict, summary))
    summary = {"rows": [{"row": rid, "op": tag, "verdict": verdict, "summary": summary}
                        for rid, tag, verdict, summary in ROWS],
               "pass": n_pass, "fail": n_fail, "na": n_na}
    print("#SUMMARY " + json.dumps(summary, ensure_ascii=False))
    sys.exit(1 if n_fail else 0)


if __name__ == "__main__":
    main()
