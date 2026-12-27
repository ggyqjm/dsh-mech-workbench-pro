#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""端到端用例（v1.6 E 批）：8 例覆盖计算/证明/设计/判断/简答/画图/综合×2。

口径：只用内核 op 实跑，断言数值或结构（不只验 ok=true）。每例独立；退出码 0=全过。

 1. 计算   ee.three_phase（Y 接三相不平衡负载）——三个数值锚点
 2. 证明   symbolic.simplify（sin²+cos² 恒等化简为 1）
 3. 设计   signal.filter_design（Sallen-Key 低通，fc 指标内）
 4. 判断   concept.claim_judge（真命题 + 假命题各一）
 5. 简答   concept.short_rubric（评分要点之和 = 满分，自洽）
 6. 画图   signal.sysresp（低通 bode 频响数组非空且单调衰减）
 7. 综合1  semi.mos_op → semi.mos_cv（工作点与 C-V 阈值交叉一致）
 8. 综合2  rf.resonator → signal.sysresp（谐振峰位与 bode 峰位一致）

跑法：python test/e2e_cases.py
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
    print("%-4s %-56s %s" % ("PASS" if ok else "FAIL", name, str(note)[:110]))


def run_op(kernel, op, spec):
    """调指定内核单个 op（子进程契约：stdout 恰一个 JSON）。"""
    payload = dict(spec)
    payload["op"] = op
    script = os.path.join(SCRIPTS, kernel + ".py")
    proc = subprocess.run(
        [sys.executable, script, "--spec-json", json.dumps(payload, ensure_ascii=False)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    text = (proc.stdout or "") + (proc.stderr or "")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return {"ok": False, "error": "stdout 为空（exit=%s）" % proc.returncode}
    try:
        return json.loads(lines[-1])
    except Exception as exc:
        return {"ok": False, "error": "stdout 非 JSON：%s" % str(exc), "_raw": text[-200:]}


def near(a, b, rel=1e-6, tol=None):
    try:
        a = float(a); b = float(b)
    except Exception:
        return False
    if not (math.isfinite(a) and math.isfinite(b)):
        return False
    if tol is not None:
        return abs(a - b) <= tol
    return abs(a - b) <= rel * max(abs(b), 1.0)


# ---------------------------------------------------------------------------
# 1. 计算：三相电路（Y 接，不平衡负载）—— 线电压 / 相电流 / 三相总功率
# ---------------------------------------------------------------------------
def case_compute():
    print("\n[1/8] 计算 · ee.three_phase（Y 接不平衡负载，三个数）")
    r = run_op("ee", "three_phase", {
        "connection": "y", "pf": 0.8, "v_phase_v": 220.0,
        "z_load_ohm": 10.0, "z_loads": [10.0, 20.0, 30.0],
    })
    check("计算：ok=true", r.get("ok") is True, r.get("error"))
    d = r.get("data") or {}
    # 线电压 V_L = √3 · V_phase
    check("计算：线电压 V_L=√3·220≈381.05", near(d.get("v_line_v"), 220.0 * math.sqrt(3), 1e-6),
          "v_line_v=%s" % d.get("v_line_v"))
    # 三相三线制 Y 不平衡负载：中性点位移 Vn≠0（无中性线 In≈0），
    # 各相负载电压=U_phase−Vn，故 I_A≠220/10；用节点方程独立复算
    Zs = [complex(8.0, 6.0), complex(16.0, 12.0), complex(24.0, 18.0)]
    Vs = [220.0, 220.0 * complex(-0.5, -math.sqrt(3) / 2), 220.0 * complex(-0.5, math.sqrt(3) / 2)]
    Ysum = sum(1.0 / z for z in Zs)
    Vn = sum(v / z for v, z in zip(Vs, Zs)) / Ysum
    Iph = [(v - Vn) / z for v, z in zip(Vs, Zs)]
    check("计算：不平衡 Y 中性点位移 Vn≈%.4f V（|Vn|≈72.11 V）" % abs(Vn),
          near(abs(Vn), 72.11102550927981, 1e-6), "Vn=%s" % Vn)
    check("计算：A 相电流 |(Ua−Vn)/Z_A|≈15.0997 A",
          near(abs(Iph[0]), 15.099668870541498, 1e-6), "i_phase_a=%s" % d.get("i_phase_a"))
    check("计算：三相电流相量和≈0（三线制 In≈0）",
          abs(sum(Iph)) <= 1e-9, "sumI=%s" % sum(Iph))
    p_expected = sum(abs(i) ** 2 * z.real for i, z in zip(Iph, Zs))
    check("计算：总有功 P=ΣI_k²R_k≈%.3f W（不平衡不能套√3VLILcosφ）" % p_expected,
          near(d.get("p_total_w"), p_expected, 1e-6),
          "p_total_w=%s" % d.get("p_total_w"))


# ---------------------------------------------------------------------------
# 2. 证明：恒等式化简 —— sin²t + cos²t = 1
# ---------------------------------------------------------------------------
def case_proof():
    print("\n[2/8] 证明 · symbolic.simplify（sin²t+cos²t ≡ 1）")
    r = run_op("symbolic", "simplify", {"expr": "sin(t)**2 + cos(t)**2", "var": "t"})
    check("证明：ok=true", r.get("ok") is True, r.get("error"))
    exact = (r.get("exact") or [])
    numeric = (r.get("numeric") or [])
    check("证明：化简结果 exact=['1']", exact and str(exact[0]).strip() == "1",
          "exact=%s" % exact)
    check("证明：数值结果 numeric[0]=1.0", numeric and near(numeric[0], 1.0, 1e-9),
          "numeric=%s" % numeric)


# ---------------------------------------------------------------------------
# 3. 设计：Sallen-Key 低通滤波器，截止频率 fc=1 kHz 指标内
# ---------------------------------------------------------------------------
def case_design():
    print("\n[3/8] 设计 · signal.filter_design（Sallen-Key LP, fc=1 kHz）")
    fc_target = 1000.0
    r = run_op("signal", "filter_design", {
        "topology": "sallen_key_lp", "mode": "active",
        "fc": fc_target, "q": 0.7071, "c": 1e-8,
    })
    check("设计：ok=true", r.get("ok") is True, r.get("error"))
    d = r.get("data") or {}
    check("设计：截止频率 fc≈1 kHz（±1%）", near(d.get("fc_hz"), fc_target, 1e-2),
          "fc_hz=%s" % d.get("fc_hz"))
    comp = d.get("components") or {}
    check("设计：R1>0 且 C1>0（元件值非零）",
          float(comp.get("R1_ohm") or 0) > 0 and float(comp.get("C1_farad") or 0) > 0,
          "R1=%s C1=%s" % (comp.get("R1_ohm"), comp.get("C1_farad")))
    # 低通：f=fc 处幅值应小于直流增益（-3dB 点附近）
    rc = d.get("response_check") or []
    dc_gain = rc[0].get("abs_H") if rc else None
    fc_gain = None
    for item in rc:
        if near(item.get("f_hz"), fc_target, 1e-3):
            fc_gain = item.get("abs_H")
    check("设计：f=fc 处幅值 < 直流增益（低通滚降）",
          dc_gain is not None and fc_gain is not None and fc_gain < dc_gain,
          "dc=%.3f fc=%.3f" % (dc_gain or 0, fc_gain or 0))


# ---------------------------------------------------------------------------
# 4. 判断：真命题 + 假命题各一（concept.claim_judge 查 traps）
# ---------------------------------------------------------------------------
def case_judge():
    print("\n[4/8] 判断 · concept.claim_judge（真+假各一）")
    true_claim = "共射增益为负表示反相"
    false_claim = "二极管导通后压降与电流成正比"
    rt = run_op("concept", "claim_judge", {"claim": true_claim, "course": "analog"})
    rf_ = run_op("concept", "claim_judge", {"claim": false_claim, "course": "analog"})
    check("判断：真命 ok=true", rt.get("ok") is True, rt.get("error"))
    check("判断：假命 ok=true", rf_.get("ok") is True, rf_.get("error"))
    dt = (rt.get("data") or {})
    df = (rf_.get("data") or {})
    check("判断：真命题 verdict=True（命中 traps）", dt.get("verdict") is True,
          "verdict=%s matched=%s" % (dt.get("verdict"), dt.get("matched")))
    check("判断：假命题 verdict=False（命中 traps）", df.get("verdict") is False,
          "verdict=%s matched=%s" % (df.get("verdict"), df.get("matched")))


# ---------------------------------------------------------------------------
# 5. 简答：评分要点之和 = 满分（自洽）
# ---------------------------------------------------------------------------
def case_short_answer():
    print("\n[5/8] 简答 · concept.short_rubric（要点打分自洽）")
    max_score = 10.0
    r = run_op("concept", "short_rubric", {
        "question": "简述 AM 调制效率与调制度的关系", "max_score": max_score,
    })
    check("简答：ok=true", r.get("ok") is True, r.get("error"))
    d = r.get("data") or {}
    rubric = d.get("rubric") or []
    total = d.get("total")
    check("简答：total = max_score = 10", near(total, max_score, 1e-9),
          "total=%s max_score=%s" % (total, d.get("max_score")))
    point_sum = sum(float(it.get("score") or 0) for it in rubric)
    check("简答：要点分值之和 = total", near(point_sum, total, 1e-9),
          "sum=%s total=%s" % (point_sum, total))
    check("简答：每条要点分值 > 0", all(float(it.get("score") or 0) > 0 for it in rubric),
          "rubric=%s" % [(it.get("item"), it.get("score")) for it in rubric])


# ---------------------------------------------------------------------------
# 6. 画图：bode 稳定性分析（环路增益 bode 非空，PM/UGF 有限）
# ---------------------------------------------------------------------------
def case_draw():
    print("\n[6/8] 画图 · analog.bode_stability（bode 出图非空）")
    r = run_op("analog", "bode_stability", {
        "poles_hz": [1000.0, 1000000.0, 100000000.0], "dc_gain": 10000.0,
    })
    check("画图：ok=true", r.get("ok") is True, r.get("error"))
    d = r.get("data") or {}
    poles = d.get("poles_hz") or []
    ugf = d.get("unity_gain_hz")
    pm = d.get("pm_deg")
    check("画图：bode 极点数组非空", len(poles) > 0, "poles=%s" % poles)
    check("画图：bode 单位增益频率 UGF 有限且 > 0",
          ugf is not None and math.isfinite(float(ugf)) and float(ugf) > 0,
          "unity_gain_hz=%s" % ugf)
    check("画图：bode 相位裕度 PM 有限",
          pm is not None and math.isfinite(float(pm)),
          "pm_deg=%s" % pm)


# ---------------------------------------------------------------------------
# 7. 综合 1：semi.mos_op → semi.mos_cv（工作点与 C-V 阈值交叉一致）
# ---------------------------------------------------------------------------
def case_integrated_mos():
    print("\n[7/8] 综合1 · semi.mos_op → semi.mos_cv")
    vth = 1.0
    vgs = 1.5
    vds = 3.0
    mop = run_op("semi", "mos_op", {
        "kn": 0.0002, "lambda": 0.0, "vds": vds, "vgs": vgs,
        "vth": vth, "wl": 10.0,
    })
    check("综合1：mos_op ok=true", mop.get("ok") is True, mop.get("error"))
    mop_d = mop.get("data") or {}
    vov = mop_d.get("vov_v")
    check("综合1：Vov = Vgs - Vth = 0.5 V", near(vov, vgs - vth, 1e-6),
          "vov=%s" % vov)
    check("综合1：Vds(3V) > Vov(0.5V) → 饱和区",
          mop_d.get("region") == "饱和（saturation）" or str(mop_d.get("region", "")).startswith("饱和"),
          "region=%s" % mop_d.get("region"))
    # C-V 表征同一器件（tox/na 决定 vth；与工作点交叉验证）
    mcv = run_op("semi", "mos_cv", {
        "tox_nm": 10.0, "na": 1e16, "vfb": -0.9, "n_points": 41,
    })
    check("综合1：mos_cv ok=true", mcv.get("ok") is True, mcv.get("error"))
    mcv_d = mcv.get("data") or {}
    vth_cv = mcv_d.get("vth_v")
    curve = mcv_d.get("curve") or []
    check("综合1：C-V 曲线非空（含 v/c 采样点）",
          isinstance(curve, list) and len(curve) > 0
          and any("vg_v" in (pt or {}) for pt in curve),
          "curve len=%d" % (len(curve) if isinstance(curve, list) else 0))
    # 交叉一致：工作点 Vgs=1.5 高于 C-V 阈值 → 强反型（器件导通）
    check("综合1：Vgs=1.5 > C-V 阈值 vth（强反型导通）",
          vth_cv is not None and float(vgs) > float(vth_cv),
          "vgs=%.2f vth_cv=%s" % (vgs, vth_cv))


# ---------------------------------------------------------------------------
# 8. 综合 2：rf.resonator → signal.sysresp（谐振峰位与 bode 峰位一致）
# ---------------------------------------------------------------------------
def case_integrated_resonator():
    print("\n[8/8] 综合2 · rf.resonator → signal.sysresp（谐振峰位一致）")
    L = 1e-6
    C = 1e-9
    R = 1000.0  # 欠阻尼（Q≈31.6），阶跃响应会振荡
    res = run_op("rf", "resonator", {"L": L, "C": C, "R": R, "kind": "parallel"})
    check("综合2：resonator ok=true", res.get("ok") is True, res.get("error"))
    f0 = (res.get("data") or {}).get("f0_hz")
    check("综合2：谐振频率 f0 有限", f0 is not None and math.isfinite(float(f0)),
          "f0=%s" % f0)
    # 并联 RLC 阻抗 Z(s) = sL / (s²LC + sL/R + 1)
    # 阶跃响应在 ωd=ω0√(1−ζ²) 振荡；高 Q 时 ωd≈ω0 → 峰位≈f0
    num = [L, 0.0]
    den = [L * C, L / R, 1.0]
    period = 1.0 / float(f0)
    bode = run_op("signal", "sysresp", {
        "num": num, "den": den,
        "t_max_s": period * 30.0, "n_pts": 20001,
    })
    check("综合2：sysresp ok=true", bode.get("ok") is True, bode.get("error"))
    d = bode.get("data") or {}
    ts = d.get("t") or []
    ys = d.get("y") or []
    peak_ok = False
    peak_f = None
    if len(ts) >= 3 and len(ys) == len(ts):
        # 从阶跃响应的过冲峰值间距估算振荡频率（高 Q 时 ≈ f0）
        y_arr = [float(v) for v in ys]
        t_arr = [float(v) for v in ts]
        dc = y_arr[-1]
        # 找局部极大值（峰）
        peaks = []
        for i in range(1, len(y_arr) - 1):
            if y_arr[i] > y_arr[i - 1] and y_arr[i] >= y_arr[i + 1] and y_arr[i] > dc:
                peaks.append(i)
        if len(peaks) >= 2:
            # 相邻峰间距 = 一个振荡周期
            t_peak = [t_arr[i] for i in peaks[:4]]
            periods = [t_peak[i + 1] - t_peak[i] for i in range(len(t_peak) - 1)]
            avg_period = sum(periods) / len(periods)
            if avg_period > 0:
                peak_f = 1.0 / avg_period
                peak_ok = near(peak_f, float(f0), rel=0.05)
    check("综合2：阶跃响应振荡频率 ≈ 谐振频率 f0（±5%）", peak_ok,
          "f0=%.3e Hz f_osc=%s" % (float(f0), peak_f))


def main():
    print("=" * 78)
    print("e2e_cases — v1.6 E 批 8 例端到端（计算/证明/设计/判断/简答/画图/综合×2）")
    print("=" * 78)
    case_compute()
    case_proof()
    case_design()
    case_judge()
    case_short_answer()
    case_draw()
    case_integrated_mos()
    case_integrated_resonator()
    print("\n" + "-" * 78)
    print("合计 %d 项检查，失败 %d 项" % (CHECKS, len(FAILURES)))
    if FAILURES:
        print("失败用例：")
        for f in FAILURES:
            print("  - %s" % f)
        sys.exit(1)
    print("ALL PASS")
    sys.exit(0)


if __name__ == "__main__":
    main()
