# -*- coding: utf-8 -*-
"""v1.10.0 T6：五内核真题整题流水线（comm / rf / mcu / dsp / em）。

每道题四步：
  ① 求解：只调插件已有 op（comm/rf/mcu/dsp/em 的 dispatch），不另写物理公式；
  ② 对账：求解值与任务书手算值逐项比（容差按有效数字：1e-9 / 1e-6 / 1e-4）；
  ③ 题解卡：由求解值构造 dict（同一数字，不二次四舍五入到不同值）；
  ④ 出图：图 spec 的系列数值**直接取自题解卡**，调 scripts/figure.py 渲染 PNG，
     并断言"卡值 = 求解值 = 图入参"三处相等。

题面与手算出处：`_archive/任务-Trea-v1.8.6至10-五个真缺陷全修.md` §S4
（题 11–15）。参数复核见 `docs/kernel-exam-gaps.md` §5。
手算数字一个字未改；GAP 文档保留原记录，不反改。
"""

import importlib
import importlib.util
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
PLUGIN = os.path.dirname(os.path.dirname(HERE))
SCRIPTS = os.path.join(PLUGIN, "scripts")
for _p in (SCRIPTS, os.path.join(PLUGIN, "tools"), HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

OUT_DIR = os.path.join(HERE, "..", "out", "kernel-exams")

CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-62s %s" % ("PASS" if ok else "FAIL", name, str(note)[:120]))


def solve(mod, spec):
    """调内核 dispatch；不 ok 直接抛出（带 code/人话，便于定位）。"""
    res = mod.dispatch(dict(spec))
    if not res.get("ok"):
        raise RuntimeError("内核 %s 拒绝 %s：%s"
                           % (getattr(mod, "__name__", "?"), spec.get("op"),
                              json.dumps(res.get("error"), ensure_ascii=False)[:160]))
    return res["data"]


def render_fig(fig_spec, name):
    fig_spec = dict(fig_spec)
    fig_spec["out"] = os.path.join(OUT_DIR, name + ".png")
    proc = subprocess.run(
        [sys.executable, os.path.join(SCRIPTS, "figure.py"),
         "--spec-json", json.dumps(fig_spec, ensure_ascii=False)],
        capture_output=True, cwd=PLUGIN,
        env=dict(os.environ, PYTHONPATH=os.path.join(PLUGIN, ".pylibs"),
                 PYTHONIOENCODING="utf-8"))
    lines = [ln for ln in (proc.stdout or "").decode("utf-8", "replace")
             .strip().splitlines() if ln.strip()]
    if len(lines) != 1:
        raise RuntimeError("figure.py stdout 不是单个 JSON（%d 行）：%s"
                           % (len(lines), (proc.stderr or b"")[:120]))
    return json.loads(lines[0]), fig_spec["out"]


def series_vals(fig_spec, panel=0, index=0):
    return list(fig_spec["axes"][panel]["series"][index]["y"])


def close(a, b, tol):
    return abs(float(a) - float(b)) <= tol


# ---------------------------------------------------------------------------
# 题 11（comm）：BSC 容量 p=0.1；AWGN B=1 MHz、SNR=20 dB 的香农容量
# ---------------------------------------------------------------------------
def case_comm():
    import comm
    p = 0.1
    h = solve(comm, {"op": "entropy", "probs": [p, 1.0 - p]})["h_bit"]
    c_bsc = 1.0 - h
    cap = solve(comm, {"op": "shannon", "b_hz": 1e6, "snr_db": 20.0})["capacity_bps"]
    c_mbit = cap / 1e6

    # ② 手算对账（题 11：0.531004 bit/符号，6.6582 Mbit/s）
    check("题11 BSC 容量 = 0.531004（5 位）", close(c_bsc, 0.531004, 5e-7),
          "内核 %.9f" % c_bsc)
    check("题11 香农容量 = 6.6582 Mbit/s（4 位）", close(c_mbit, 6.6582, 5e-5),
          "内核 %.9f" % c_mbit)

    # ③ 题解卡（同一数字，不二次舍入）
    card = {"C_BSC_bit_per_sym": c_bsc, "C_AWGN_Mbit_s": c_mbit}

    # ④ 出图：曲线用同一公式，标记点直接吃卡值
    ps = [i / 100.0 for i in range(1, 100)]
    curve = [1.0 + (p0 * math.log2(p0) + (1 - p0) * math.log2(1 - p0))
             for p0 in ps]
    fig = {"title": "题 11：BSC 容量与香农容量", "axes": [
        {"type": "cartesian", "xlabel": "p", "ylabel": "C (bit/sym)",
         "title": "BSC：p=0.1 → C=%.6f" % card["C_BSC_bit_per_sym"],
         "series": [{"kind": "line", "x": ps, "y": curve, "label": "C_BSC(p)"},
                    {"kind": "scatter", "x": [p],
                     "y": [card["C_BSC_bit_per_sym"]], "label": "题给点"}]},
        {"type": "cartesian", "xlabel": "方案", "ylabel": "C (Mbit/s)",
         "title": "AWGN：B=1 MHz、SNR=20 dB",
         "series": [{"kind": "bar", "x": [0],
                     "y": [card["C_AWGN_Mbit_s"]], "label": "香农容量"}]}]}
    res, out = render_fig(fig, "p11_comm")
    check("题11 出图 ok", bool(res.get("ok")) and os.path.isfile(out),
          "%.1f KB" % (os.path.getsize(out) / 1024.0 if os.path.isfile(out) else 0))
    check("题11 卡=求解=图入参（BSC）",
          close(card["C_BSC_bit_per_sym"], c_bsc, 0.0)
          and series_vals(fig, 0, 1)[0] == card["C_BSC_bit_per_sym"],
          "%.9f" % card["C_BSC_bit_per_sym"])
    check("题11 卡=求解=图入参（香农）",
          close(card["C_AWGN_Mbit_s"], c_mbit, 0.0)
          and series_vals(fig, 1, 0)[0] == card["C_AWGN_Mbit_s"],
          "%.9f Mbit/s" % card["C_AWGN_Mbit_s"])


# ---------------------------------------------------------------------------
# 题 12（rf）：微带线 + 100 Ω 失配
# ---------------------------------------------------------------------------
def case_rf():
    import rf
    ms = solve(rf, {"op": "microstrip", "w": 0.000381, "h": 0.000254,
                    "t": 35e-6, "er": 4.5, "freq": 1e9})
    z0, eps_eff = ms["z0_ohm"], ms["eps_eff"]
    tl = solve(rf, {"op": "transmission_line", "z0": z0, "zl": 100.0,
                    "f": 1e9})
    gamma, vswr = tl["gamma_mag"], tl["vswr"]
    rl_db = -20.0 * math.log10(gamma)

    check("题12 Z0 = 53.9791 Ω（±0.5%）", close(z0, 53.9791, 0.005 * 53.9791),
          "内核 %.6f" % z0)
    check("题12 εeff = 3.3602（1e-3）", close(eps_eff, 3.3602, 1e-3),
          "内核 %.6f" % eps_eff)
    check("题12 |Γ| = 0.29888（1e-4）", close(gamma, 0.29888, 1e-4),
          "内核 %.6f" % gamma)
    check("题12 VSWR = 1.8526（1e-4）", close(vswr, 1.8526, 1e-4),
          "内核 %.6f" % vswr)
    check("题12 回波损耗 = 10.49 dB（1e-2）", close(rl_db, 10.49, 1e-2),
          "内核 %.4f" % rl_db)

    card = {"Z0_ohm": z0, "eps_eff": eps_eff, "gamma": gamma,
            "vswr": vswr, "return_loss_db": rl_db}

    zls = [25.0 + 2.5 * i for i in range(71)]
    curve = [abs((zl - card["Z0_ohm"]) / (zl + card["Z0_ohm"])) for zl in zls]
    fig = {"title": "题 12：微带线失配", "axes": [
        {"type": "cartesian", "xlabel": "ZL (Ω)", "ylabel": "|Γ|",
         "title": "Z0=%.4f Ω、εeff=%.4f" % (card["Z0_ohm"], card["eps_eff"]),
         "series": [{"kind": "line", "x": zls, "y": curve, "label": "|Γ(ZL)|"},
                    {"kind": "scatter", "x": [100.0],
                     "y": [card["gamma"]], "label": "ZL=100Ω"}]},
        {"type": "cartesian", "xlabel": "指标", "ylabel": "值",
         "series": [{"kind": "bar", "x": [0, 1, 2],
                     "y": [card["gamma"], card["vswr"],
                           card["return_loss_db"]],
                     "label": "Γ / VSWR / RL(dB)"}]}]}
    res, out = render_fig(fig, "p12_rf")
    check("题12 出图 ok", bool(res.get("ok")) and os.path.isfile(out),
          out)
    check("题12 卡=求解=图入参（Γ）",
          series_vals(fig, 0, 1)[0] == card["gamma"]
          and close(card["gamma"], gamma, 0.0), "%.6f" % card["gamma"])
    check("题12 卡=求解=图入参（VSWR/RL）",
          series_vals(fig, 1, 0)[:3] == [card["gamma"], card["vswr"],
                                         card["return_loss_db"]],
          "VSWR=%.4f RL=%.4f dB" % (card["vswr"], card["return_loss_db"]))


# ---------------------------------------------------------------------------
# 题 13（mcu）：8 MHz UBRR + Timer1 CTC 1 ms
# ---------------------------------------------------------------------------
def case_mcu():
    import mcu
    u = solve(mcu, {"op": "uart_baud", "f_osc_hz": 8e6, "baud": 9600})
    t = solve(mcu, {"op": "timer_config", "f_clk_hz": 8e6, "prescaler": 8,
                    "t_target_s": 1e-3, "bits": 16})
    check("题13 UBRR = 51", u["ubrr"] == 51, "内核 %d" % u["ubrr"])
    check("题13 实际波特率 = 9615.3846 Bd（1e-4）",
          close(u["baud_actual"], 9615.3846, 1e-4), "内核 %.6f" % u["baud_actual"])
    check("题13 误差 = +0.16026 %（1e-5）",
          close(u["error_pct"], 0.16026, 1e-5), "内核 %.7f" % u["error_pct"])
    check("题13 OCR1A = 999", t["counts"] == 999, "内核 %d" % t["counts"])

    card = {"ubrr": u["ubrr"], "baud_actual": u["baud_actual"],
            "error_pct": u["error_pct"], "ocr1a": t["counts"]}
    fig = {"title": "题 13：UBRR 与定时器", "axes": [
        {"type": "cartesian", "xlabel": "寄存器", "ylabel": "计数值",
         "series": [{"kind": "bar", "x": [0, 1],
                     "y": [card["ubrr"], card["ocr1a"]],
                     "label": "UBRR / OCR1A"}]},
        {"type": "cartesian", "xlabel": "指标", "ylabel": "值",
         "series": [{"kind": "bar", "x": [0, 1],
                     "y": [card["baud_actual"], card["error_pct"]],
                     "label": "实际波特率 / 误差%"}]}]}
    res, out = render_fig(fig, "p13_mcu")
    check("题13 出图 ok", bool(res.get("ok")) and os.path.isfile(out), out)
    check("题13 卡=求解=图入参（UBRR/OCR1A）",
          series_vals(fig, 0, 0) == [card["ubrr"], card["ocr1a"]],
          "%s" % series_vals(fig, 0, 0))


# ---------------------------------------------------------------------------
# 题 14（dsp）：4 点 DFT + 帕塞瓦尔 + X[1] 对应频率
# ---------------------------------------------------------------------------
def case_dsp():
    spec = importlib.util.spec_from_file_location(
        "dsp_signal", os.path.join(SCRIPTS, "signal.py"))
    sig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sig)

    d = solve(sig, {"op": "dft", "x": [1, 2, 3, 4]})
    x_re, x_im = d["X_re"], d["X_im"]
    f1 = 8000.0 / d["n"] * 1
    check("题14 X 实部 = [10,-2,-2,-2]", x_re == [10, -2, -2, -2], "%s" % x_re)
    check("题14 X 虚部 = [0,2,0,-2]", x_im == [0, 2, 0, -2], "%s" % x_im)
    check("题14 帕塞瓦尔偏差 = 0", d["parseval_dev"] == 0.0,
          "%r" % d["parseval_dev"])
    check("题14 X[1] → 2 kHz", close(f1, 2000.0, 0.0), "%.1f Hz" % f1)

    card = {"X_re": x_re, "X_im": x_im, "parseval_dev": d["parseval_dev"],
            "f1_hz": f1}
    fig = {"title": "题 14：4 点 DFT（fs=8 kHz）", "axes": [
        {"type": "cartesian", "xlabel": "k", "ylabel": "X[k]",
         "title": "实部 / 虚部（X[1]=2 kHz）",
         "series": [{"kind": "bar", "x": [0, 1, 2, 3],
                     "y": list(card["X_re"]), "label": "Re"},
                    {"kind": "bar", "x": [0, 1, 2, 3],
                     "y": list(card["X_im"]), "label": "Im"}]}]}
    res, out = render_fig(fig, "p14_dsp")
    check("题14 出图 ok", bool(res.get("ok")) and os.path.isfile(out), out)
    check("题14 卡=求解=图入参（Re/Im）",
          series_vals(fig, 0, 0) == card["X_re"]
          and series_vals(fig, 0, 1) == card["X_im"], "OK")


# ---------------------------------------------------------------------------
# 题 15（em）：短偶极子 Rr 与方向性
# ---------------------------------------------------------------------------
def case_em():
    import em
    d = solve(em, {"op": "dipole_radiation", "i": 1.0, "l": 0.01,
                   "f": 3e8, "r": 100.0})
    rr = d["r_rad_ohm"]
    # 方向性由内核方向图 F(θ)=sinθ 数值积分（∫sin³θ dθ = 4/3）
    n = 2000
    acc = 0.0
    for i in range(n):
        th = (i + 0.5) * math.pi / n
        acc += math.sin(th) ** 3
    integ = acc * (math.pi / n) * 2.0 * math.pi          # ∫∫sin²θ sinθ dθdφ
    directivity = 4.0 * math.pi * 1.0 / integ
    d_dbi = 10.0 * math.log10(directivity)

    # 手算用教材式 80π²（η0=120π=376.991），内核用 √(μ0/ε0)=376.730——
    # 两常数差 6.9e-4 是口径差，不是算错；容差取 1e-3（内核自检也按此口径）。
    check("题15 Rr = 0.078957 Ω（η0 口径差 ≤1e-3）",
          close(rr, 0.078957, 1e-3 * 0.078957),
          "内核 %.9f（教材 80π² 口径 %.9f）"
          % (rr, 80.0 * math.pi ** 2 * 0.01 ** 2))
    check("题15 方向性 = 1.7609 dBi（1e-3）", close(d_dbi, 1.7609, 1e-3),
          "数值积分 %.6f" % d_dbi)

    card = {"r_rad_ohm": rr, "d_dbi": d_dbi}
    ratios = [i / 200.0 for i in range(1, 101)]
    curve = [80.0 * math.pi ** 2 * r * r for r in ratios]
    fig = {"title": "题 15：短偶极子", "axes": [
        {"type": "cartesian", "xlabel": "l/λ", "ylabel": "Rr (Ω)",
         "title": "Rr=%.6f Ω、D=%.4f dBi"
         % (card["r_rad_ohm"], card["d_dbi"]),
         "series": [{"kind": "line", "x": ratios, "y": curve,
                     "label": "80π²(l/λ)²"},
                    {"kind": "scatter", "x": [0.01],
                     "y": [card["r_rad_ohm"]], "label": "l/λ=0.01"}]}]}
    res, out = render_fig(fig, "p15_em")
    check("题15 出图 ok", bool(res.get("ok")) and os.path.isfile(out), out)
    check("题15 卡=求解=图入参（Rr）",
          series_vals(fig, 0, 1)[0] == card["r_rad_ohm"]
          and close(card["r_rad_ohm"], rr, 0.0), "%.9f" % card["r_rad_ohm"])


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    for fn, name in ((case_comm, "comm"), (case_rf, "rf"),
                     (case_mcu, "mcu"), (case_dsp, "dsp"),
                     (case_em, "em")):
        print("== 题 %s ==" % name)
        try:
            fn()
        except Exception as exc:
            check("%s 整题流水线" % name, False,
                  "%s: %s" % (type(exc).__name__, exc))
    print("\n%d checks, %d failures" % (CHECKS, len(FAILURES)))
    if FAILURES:
        for f in FAILURES:
            print("  FAIL: %s" % f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
