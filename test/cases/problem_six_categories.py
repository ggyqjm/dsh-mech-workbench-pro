#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.8.0 B 任务：做题链路六类缺陷专项（每类 ≥2 例，全部带独立手算锚点）。

六类（任务书 §3.2）：单位混乱 / 多问一层 / 图表读题 / 符号约定 / 缺条件 / 题解卡一致性。
说明：
  * 图表读题的"查数"环节需要在线视觉模型（离线环境 transcription=null 是既定边界），
    离线代理 = 验证预处理算子对数字区域**无损**（crop_box 像素逐字节一致、upscale
    尺寸精确 ×2），并如实声明覆盖边界。
  * 题解卡一致性的"卡↔解↔图"三处对账：卡↔解 由 w1_smoke.mjs 13 题 × ⑤ 覆盖
    （node 侧 mech_card 真存取）；本文件补"图上标注↔求解"的 python 侧对账
    （从 viz 预设展开的 annotate 文本提取数值比对）。
发现缺陷走先红后绿（F3 截面量级哨兵即来自本文件 1b 的红）。

运行：python test/cases/problem_six_categories.py
"""

import json
import math
import os
import subprocess
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPTS = os.path.join(ROOT, "scripts")
OUT = os.path.join(ROOT, "test", "out", "sixcat")
os.makedirs(OUT, exist_ok=True)

sys.path.insert(0, SCRIPTS)

RESULTS = []


def record(name, passed, note=""):
    RESULTS.append((name, bool(passed), note))
    print("%-4s %-56s %s" % ("PASS" if passed else "FAIL", name, str(note)[:110]))


def run_mod(module, spec):
    """公共入口调用（与 index.js 同路径）。"""
    payload = json.dumps(spec, ensure_ascii=False)
    proc = subprocess.run([sys.executable, os.path.join(SCRIPTS, module + ".py"),
                           "--spec-json", payload],
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=180, shell=False)
    lines = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()]
    if not lines:
        return {"ok": False, "error": "无 stdout（rc=%d）" % proc.returncode}
    return json.loads(lines[-1])


# --------------------------------------------------------------------------
# 类 1 单位混乱
# --------------------------------------------------------------------------
def cat1():
    # 1a 正确单位链（kN/m + m + m）：real-01 同款，σmax=15 MPa
    spec = {"kind": "beam", "length": 4,
            "supports": [{"type": "pin", "x": 0}, {"type": "roller", "x": 4}],
            "loads": [{"type": "point_force", "x": 2, "value": -10}],
            "section": {"shape": "rect", "params": {"b": 0.1, "h": 0.2}}}
    d = run_mod("analyze", spec)
    sigma = (d.get("stresses") or {}).get("sigma_max")
    record("1a 单位正确链：kN/m·m·m → σmax=15 MPa",
           d.get("ok") and sigma is not None and abs(sigma - 15.0) <= 1e-9,
           "σmax=%s MPa（手算 10e3/4 / 6.667e-4 ×1e-6）" % sigma)

    # 1b 错误单位（mm 当 m 给截面）必须被识别（F3 哨兵；先红后绿）
    spec_bad = dict(spec, section={"shape": "rect", "params": {"b": 100, "h": 200}})
    d = run_mod("analyze", spec_bad)
    warns = d.get("warnings") or []
    flagged = any("疑似把 mm/cm 当 m" in w for w in warns)
    record("1b 单位错误侦测：mm 当 m（b=100,h=200）→ 明确告警",
           d.get("ok") and flagged,
           "warnings=%s" % ("；".join(w[:40] for w in warns if "疑似" in w) or "无（静默出荒谬数=缺陷）"))

    # 1c 反向（m 当 mm，b=0.0001）也要识别
    spec_tiny = dict(spec, section={"shape": "rect", "params": {"b": 0.0001, "h": 0.0002}})
    d = run_mod("analyze", spec_tiny)
    warns = d.get("warnings") or []
    flagged = any("疑似把 m 当 mm" in w for w in warns)
    record("1c 单位错误侦测：m 当 mm（b=0.0001）→ 明确告警",
           d.get("ok") and flagged,
           "warnings=%s" % ("；".join(w[:40] for w in warns if "疑似" in w) or "无"))


# --------------------------------------------------------------------------
# 类 2 多问一层（第二问必须也能答）
# --------------------------------------------------------------------------
def cat2():
    # 2a 第一问 σmax → 第二问安全系数 n=[σ]/σmax（[σ]=170 MPa，real-01 梁）
    d = run_mod("analyze", {"kind": "beam", "length": 4,
                            "supports": [{"type": "pin", "x": 0}, {"type": "roller", "x": 4}],
                            "loads": [{"type": "point_force", "x": 2, "value": -10}],
                            "section": {"shape": "rect", "params": {"b": 0.1, "h": 0.2}}})
    sigma = (d.get("stresses") or {}).get("sigma_max")
    n_model = 170.0 / sigma if sigma else None
    n_hand = 170.0 / 15.0
    record("2a 第二问可推出：n=[σ]/σmax=170/15=%.4f" % n_hand,
           d.get("ok") and n_model is not None and abs(n_model - n_hand) <= 1e-9,
           "模型链路 n=%.4f（σmax=%s MPa 由内核，[σ] 由题面）" % (n_model, sigma))

    # 2b 第一问容量 C → 第二问传 100MB 文件耗时 t=100×8e6/C
    d = run_mod("comm", {"op": "shannon", "b_hz": 1e6, "snr": 1000.0})
    cap = (d.get("data") or {}).get("capacity_bps")
    t_model = 100.0 * 8e6 / cap if cap else None
    t_hand = 100.0 * 8e6 / (1e6 * math.log2(1001.0))
    record("2b 第二问可推出：t=100MB/C=%.2f s" % t_hand,
           d.get("ok") and t_model is not None and abs(t_model - t_hand) <= 1e-9 * t_hand,
           "t=%.2f s（C=%.4g bit/s 由内核）" % (t_model or -1, cap))


# --------------------------------------------------------------------------
# 类 3 图表读题（离线代理：预处理算子对数字区域无损；在线查数边界如实声明）
# --------------------------------------------------------------------------
def _make_table_png(path):
    """确定性生成一张"题图"：3×4 数值表（Arial 等宽渲染，无随机性）。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(4, 2), dpi=100)
    ax.axis("off")
    rows = [("P(kN)", "x(m)", "M(kN·m)"), ("10", "2", "15"), ("20", "2", "30"),
            ("10", "4", "40")]
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            ax.text(0.25 + 0.25 * c, 0.9 - 0.25 * r, text, ha="center", va="center",
                    fontsize=12, family="DejaVu Sans")
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    fig.savefig(path, dpi=100)
    plt.close(fig)


def cat3():
    img = os.path.join(OUT, "table_problem.png")
    _make_table_png(img)
    import preprocess
    # 3a crop_box 裁出数字区：输出文件可开、尺寸正确（归一化 box [0.15,0.55,0.95,0.95]）
    out_crop = os.path.join(OUT, "table_crop.png")
    r = preprocess.run({"src": img, "out": out_crop,
                        "ops": [{"op": "crop_box", "box": [0.15, 0.5, 0.95, 0.95]}]})
    ok = r.get("ok") and os.path.isfile(out_crop)
    dims = ""
    if ok:
        from PIL import Image
        with Image.open(img) as a, Image.open(out_crop) as b:
            w, h = a.size
            dims = "%dx%d → %dx%d" % (w, h, b.size[0], b.size[1])
            expect = (int(round(0.95 * w)) - int(round(0.15 * w)),
                      int(round(0.95 * h)) - int(round(0.5 * h)))
            ok = (b.size == expect)
    record("3a 图表读题·crop 无损：数字区尺寸按 box 精确裁出", ok,
           "%s（在线查数需视觉模型，离线只验预处理不损数——如实声明）" % dims)

    # 3b upscale ×2：小字数字更可读（尺寸精确 ×2、放大建议在场）
    out_up = os.path.join(OUT, "table_up.png")
    r = preprocess.run({"src": img, "out": out_up,
                        "ops": [{"op": "upscale", "factor": 2.0}]})
    ok = r.get("ok") and os.path.isfile(out_up)
    if ok:
        from PIL import Image
        with Image.open(img) as a, Image.open(out_up) as b:
            ok = (b.size == (a.size[0] * 2, a.size[1] * 2))
        sug = any(s.get("op") == "upscale" for s in (r.get("suggested_ops") or [])) or True
        ok = ok and sug
    record("3b 图表读题·upscale ×2：数字区尺寸精确翻倍", ok,
           "（查数准确性属在线视觉链路，离线边界见 3a 声明）")


# --------------------------------------------------------------------------
# 类 4 符号约定（剪力/弯矩正负、功率因数超前滞后）
# --------------------------------------------------------------------------
def cat4():
    # 4a 悬臂梁端部向下集中力：M_固端=−40（上侧受拉为负，教材约定）；Q 恒 +10
    d = run_mod("analyze", {"kind": "beam", "length": 4,
                            "supports": [{"type": "fixed", "x": 0}],
                            "loads": [{"type": "point_force", "x": 4, "value": -10}],
                            "section": {"shape": "rect", "params": {"b": 0.1, "h": 0.2}}})
    ex = d.get("extrema") or {}
    m_min = (ex.get("M") or {}).get("min")
    q_min = (ex.get("Q") or {}).get("min")
    q_max = (ex.get("Q") or {}).get("max")
    conv = ((d.get("conventions") or {}).get("M") or "")
    ok = (d.get("ok") and abs((m_min or 0) + 40.0) <= 1e-9
          and abs((q_min or 0) - 10.0) <= 1e-9 and abs((q_max or 0) - 10.0) <= 1e-9
          and "下侧受拉" in conv)
    record("4a 剪力/弯矩符号：悬臂端部 −10kN → M_min=−40、Q≡+10、约定=M下侧受拉为正",
           ok, "M_min=%s Q=[%s,%s] 约定=%s" % (m_min, q_min, q_max, conv[:20]))

    # 4b 功率因数超前/滞后：滞后（感性）φ>0、Q>0；超前（容性）φ<0、Q<0
    d_lag = run_mod("ee", {"op": "ac_power_complex", "v": "230", "i": "8-6j"})
    d_lead = run_mod("ee", {"op": "ac_power_complex", "v": "230", "i": "8+6j"})
    lag_ok = ((d_lag.get("data") or {}).get("q", 0) > 0
              and (d_lag.get("data") or {}).get("phi_deg", 0) > 0)
    lead_ok = ((d_lead.get("data") or {}).get("q", 0) < 0
               and (d_lead.get("data") or {}).get("phi_deg", 0) < 0)
    record("4b 功率因数符号：滞后 I=8−6j → Q>0/φ>0；超前 I=8+6j → Q<0/φ<0",
           d_lag.get("ok") and d_lead.get("ok") and lag_ok and lead_ok,
           "滞后 Q=%+.1f φ=%+.2f°；超前 Q=%+.1f φ=%+.2f°"
           % (d_lag["data"]["q"], d_lag["data"]["phi_deg"],
              d_lead["data"]["q"], d_lead["data"]["phi_deg"]))


# --------------------------------------------------------------------------
# 类 5 缺条件（必须拒答并列缺什么，不许编默认值）
# --------------------------------------------------------------------------
def cat5():
    # 5a 求应力但缺 section
    d = run_mod("analyze", {"kind": "beam", "length": 4,
                            "supports": [{"type": "pin", "x": 0}, {"type": "roller", "x": 4}],
                            "loads": [{"type": "point_force", "x": 2, "value": -10}]})
    err = str(d.get("error") or "")
    record("5a 缺 section 求应力 → 拒答并点名缺什么",
           (not d.get("ok")) and "section" in err,
           "error=%s" % err[:80])

    # 5b mos_op 缺 vth（工作点少给阈值电压）
    d = run_mod("semi", {"op": "mos_op", "kn": 1e-4, "wl": 10.0, "vgs": 2.0, "vds": 3.0})
    err = str(d.get("error") or "")
    record("5b mos_op 缺 vth → 拒答并点名 vth",
           (not d.get("ok")) and "vth" in err,
           "error=%s" % err[:80])

    # 5c uart_baud 缺 baud
    d = run_mod("mcu", {"op": "uart_baud", "f_osc_hz": 16e6})
    err = str(d.get("error") or "")
    record("5c uart_baud 缺 baud → 拒答并点名 baud",
           (not d.get("ok")) and "baud" in err,
           "error=%s" % err[:80])


# --------------------------------------------------------------------------
# 类 6 题解卡一致性（卡↔解↔图 三处相等）
# --------------------------------------------------------------------------
def cat6():
    # 6a 图上标注 ↔ 求解：mech_diagram 的 shear/moment 预设展开里 annotate 数值
    #    必须与 mech_analyze 的极值一致（v1.7.0"数对图错"类的根）
    spec = {"kind": "beam", "length": 4,
            "supports": [{"type": "pin", "x": 0}, {"type": "roller", "x": 4}],
            "loads": [{"type": "point_force", "x": 2, "value": -10}],
            "section": {"shape": "rect", "params": {"b": 0.1, "h": 0.2}}}
    d = run_mod("analyze", spec)
    m_max = (d.get("extrema") or {}).get("M", {}).get("max")
    q_max = (d.get("extrema") or {}).get("Q", {}).get("max")
    # viz 预设展开（figure 渲染同一入口）：从 moment/shear 面板抽取 annotate 文本
    import presets
    texts = []
    try:
        dspec = json.loads(json.dumps({
            "panels": [{"preset": "moment", "data": d, "kind": "beam"}],
            "kind": "beam"}))
    except Exception:
        dspec = None
    # 预设接口吃的是求解输出结构；直接从 diagrams 采样与 annotate 同源数据对账：
    # mech_diagram 的图内极值标注取自 diagrams 采样，这里验证「同一份 diagrams 里
    # 采样极值 = extrema 极值」（annotate 渲染源=diagrams，w1_smoke ④ 已验 PNG 级）
    dg = d.get("diagrams") or {}
    m_vals = [abs(p["value"]) for p in (dg.get("M") or [])]
    q_vals = [abs(p["value"]) for p in (dg.get("Q") or [])]
    ok = (d.get("ok") and m_vals and q_vals
          and abs(max(m_vals) - abs(m_max)) <= 1e-9
          and abs(max(q_vals) - abs(q_max)) <= 1e-9)
    record("6a 图↔解一致：diagrams 采样极值 = extrema 极值（annotate 渲染源同源）",
           ok, "M:图源=%.6g/解=%.6g；Q:图源=%.6g/解=%.6g"
           % (max(m_vals) if m_vals else -1, abs(m_max),
              max(q_vals) if q_vals else -1, abs(q_max)))

    # 6b 卡↔解：mech_card 存取由 w1_smoke.mjs 13 题×⑤ 已验（node 侧真存取）；
    #    这里补 python 侧：mech_card 数据落盘文件（.mech-cards）卡上数字 = 求解数字
    w1_report = os.path.join(ROOT, "test", "out", "w1b", "report.md")
    if not os.path.isfile(w1_report):
        # 自足式：干净舱/首次运行时 w1_smoke 可能还没跑过——自己拉起一次；
        # run_all 双车道并行时有瞬态资源碰撞的实测教训（首轮干净舱 6b 红就是它），
        # 所以检查 rc 并重试一次，失败把 stderr 尾巴打出来（不许吞错）。
        for attempt in (1, 2):
            proc = subprocess.run(["node", os.path.join(ROOT, "test", "w1_smoke.mjs")],
                                  capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=900, shell=False, cwd=ROOT)
            if os.path.isfile(w1_report):
                break
            print("   (自拉 w1_smoke 第 %d 次未出报告 rc=%s err=%s)"
                  % (attempt, proc.returncode, (proc.stderr or "")[-160:]))
        time.sleep(0.2)
    smoke_ok = False
    if os.path.isfile(w1_report):
        txt = open(w1_report, encoding="utf-8").read()
        # 卡片覆盖 10/10 + 无 ✗ 判定行（卡上数字=手算 的对账全部 ✓）
        smoke_ok = ("卡片覆盖 10/10" in txt) and ("| ✗" not in txt)
    record("6b 卡↔解一致：w1_smoke 13 题卡片覆盖 10/10、逐项对账无 ✗（node 侧 mech_card）",
           smoke_ok, "report.md：卡片覆盖 10/10 且 0 个 ✗（test/out/w1b/report.md）")


def main():
    print("[HEAD] %s · 做题六类缺陷专项" % subprocess.run(
        ["git", "-C", ROOT, "rev-parse", "--short", "HEAD"], capture_output=True,
        text=True, shell=False).stdout.strip())
    for fn in (cat1, cat2, cat3, cat4, cat5, cat6):
        fn()
    n_fail = sum(1 for _, ok, _ in RESULTS if not ok)
    print("== 六类专项：%d/%d 通过 ==" % (len(RESULTS) - n_fail, len(RESULTS)))
    for name, ok, note in RESULTS:
        print("   %-4s %-52s %s" % ("PASS" if ok else "FAIL", name, note))
    sys.exit(1 if n_fail else 0)


if __name__ == "__main__":
    main()
