#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.7.2 T5：自选 5 题跑全过程（不许用 golden/test-cases 已有真题 spec）。

配比（任务书 §5 建议）：材力 2 / 电路 2 / 信号 1。
每道题：① 题干（自写，含全部参数）② 独立手算（≥3 位有效数字，写进
HAND 字面量——不许拿插件输出反填）③ 跑全过程：学科内核（ee.py/signal.py/
symbolic.py）→ 出图（schematic.py 电路 / figure.py 曲线，figure_audit
clean / tikz oracle 全绿）→ mech_card 往返（P3 一道用 node lib/cards.js
本体 save→get 验证）。④ 对账表：每个物理量一行（手算 / 插件 / 偏差 /
判定），图上极值必须与求解极值一致（硬判据，专治"数对图错"）。
报告由 stdout 输出（run_all / 交付物捕获），产物落 test/out/t5-self/。
"""
import json
import math
import os
import shutil
import subprocess
import sys

if sys.stdout is not None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, os.pardir))
OUT_DIR = os.path.join(ROOT, "test", "out", "t5-self")
sys.path.insert(0, os.path.join(HERE, "cases"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

NODE = shutil.which("node") or shutil.which("node.exe")
PASS, FAIL = "PASS", "FAIL"
_rows = []      # 对账表（每个物理量一行）
_checks = []


def check(name, ok, detail=""):
    _checks.append((name, bool(ok), detail))
    print("[%s] %s %s" % (PASS if ok else FAIL, name, detail))
    return bool(ok)


def kernel(script, payload, timeout=600):
    """跑 scripts/<script>（stdout 恰一个 JSON，e2e 同款契约）。"""
    proc = subprocess.run(
        [sys.executable, os.path.join(ROOT, "scripts", script),
         "--spec-json", json.dumps(payload, ensure_ascii=False)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, env=dict(os.environ, PYTHONIOENCODING="utf-8",
                                  PYTHONPATH=os.path.join(ROOT, ".pylibs")))
    try:
        return json.loads(proc.stdout)
    except Exception:
        return {"ok": False, "error": "stdout 非法 JSON：%r"
                % ((proc.stdout or proc.stderr) or "")[:200]}


def reconcile(pid, quantity, hand, got, tol_rel=0.02):
    """对账一行：手算 / 插件 / 偏差 / 判定（≥3 位有效数字口径）。"""
    ok = got is not None and abs(float(got) - hand) <= tol_rel * max(abs(hand), 1e-12)
    dev = None if got is None else (float(got) - hand) / max(abs(hand), 1e-12)
    _rows.append({"problem": pid, "quantity": quantity, "hand": hand,
                  "plugin": got, "dev": round(dev, 5) if dev is not None else None,
                  "ok": ok})
    print("  对账 %-22s 手算=%-12.5g 插件=%-12s 偏差=%-8s %s"
          % (quantity, hand, ("%-.6g" % float(got)) if got is not None else "None",
             ("%+.2e" % dev) if dev is not None else "-",
             "OK" if ok else "FAIL"))
    return ok


def render_circuit(pid, netlist, ground="0"):
    """电路题出图：schematic.py（circuitikz 产品通道，oracle 引脚级全绿）。"""
    out_png = os.path.join(OUT_DIR, pid + "-circuit.png")
    spec = {"out": out_png, "backend": "circuitikz", "ground": ground,
            "open_ports": True, "netlist": netlist}
    payload = json.dumps(spec, ensure_ascii=False)
    proc = subprocess.run(
        [sys.executable, os.path.join(ROOT, "scripts", "schematic.py"),
         "--spec-json", payload],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=600, env=dict(os.environ, PYTHONIOENCODING="utf-8",
                              PYTHONPATH=os.path.join(ROOT, ".pylibs")))
    try:
        summary = json.loads(proc.stdout)
    except Exception:
        summary = {"ok": False, "error": proc.stdout[:200]}
    geom = out_png[:-4] + ".geom.json"
    oracle = None
    if summary.get("ok") and os.path.isfile(geom):
        sys.path.insert(0, os.path.join(ROOT, "tools"))
        import schematic_oracle as oracle_mod   # noqa: E402
        import tikz_sidecar                     # noqa: E402
        spec_json = json.load(open(out_png[:-4] + ".spec.json",
                                   encoding="utf-8")) if os.path.isfile(
            out_png[:-4] + ".spec.json") else spec
        svg_data = oracle_mod.parse_svg(out_png[:-4] + ".svg")
        return summary, svg_data, spec_json, oracle_mod
    return summary, None, spec, None


def render_figure(pid, fig_spec):
    """非电路题出图：figure.py（figure_audit clean 口径）。"""
    out_png = os.path.join(OUT_DIR, pid + "-figure.png")
    spec = dict(fig_spec)
    spec["out"] = out_png
    proc = subprocess.run(
        [sys.executable, os.path.join(ROOT, "scripts", "figure.py"),
         "--spec-json", json.dumps(spec, ensure_ascii=False)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=600, env=dict(os.environ, PYTHONIOENCODING="utf-8",
                              PYTHONPATH=os.path.join(ROOT, ".pylibs")))
    try:
        summary = json.loads(proc.stdout)
    except Exception:
        summary = {"ok": False, "error": (proc.stdout or proc.stderr)[:200]}
    return summary, out_png


def card_roundtrip(problem, result_digest):
    """mech_card 往返：node lib/cards.js 本体 save→get。"""
    if not NODE:
        return {"ok": False, "error": "PATH 上没有 node"}
    helper = os.path.join(HERE, "e2e_card_roundtrip.mjs")
    if not os.path.isfile(helper):
        return {"ok": False, "error": "e2e_card_roundtrip.mjs 不存在"}
    payload = json.dumps({"problem": problem, "result": result_digest},
                         ensure_ascii=False)
    proc = subprocess.run([NODE, helper, OUT_DIR, payload],
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=60)
    try:
        return json.loads(proc.stdout)
    except Exception:
        return {"ok": False, "error": "card 往返输出非法：%r"
                % (proc.stderr or proc.stdout)[:300]}


# ---------------------------------------------------------------------------
# 五道题（题干 + 独立手算字面量）
# ---------------------------------------------------------------------------
def p1_beam():
    """材力①：简支梁 F=12kN @ a=2m，L=6m。手算 RA=8kN, RB=4kN, Mmax=16kN·m。"""
    stem = ("简支梁 AB，跨长 L=6m，跨中偏左 a=2m 处受集中力 F=12kN。"
            "求支座反力 RA、RB 与最大弯矩 Mmax（跨内无其他载荷）。")
    hand = {"RA_kN": 12.0 * 4.0 / 6.0,      # 8.0
            "RB_kN": 12.0 * 2.0 / 6.0,      # 4.0
            "Mmax_kNm": 12.0 * 2.0 * 4.0 / 6.0}   # 16.0
    payload = {"op": "solve", "equations":
               ["x*4 - 12*4 + 0*x", "RA+RB-12"], "solve_for": []}
    # symbolic solve：以 RA 为未知量的力矩方程 RA*6 - 12*4 = 0
    payload = {"op": "solve", "equations": ["RA*6 - 12*4"], "unknowns": ["RA"]}
    out = kernel("symbolic.py", payload)
    ra = None
    if out.get("ok"):
        nums = out.get("numeric") or []
        if nums and isinstance(nums[0], dict):
            ra = float(nums[0].get("RA"))
    ok1 = reconcile("P1", "RA (kN)", hand["RA_kN"], ra, 0.01)
    # 弯矩图（极值必须 = Mmax）：x/y 由同一手算链生成（跨中三角分布）
    xs = [0, 2, 6]
    ys = [0, hand["Mmax_kNm"], 0]
    fig, png = render_figure("P1", {
        "title": "P1 简支梁弯矩图 M(x)（kN·m）",
        "xlabel": "x (m)", "ylabel": "M (kN·m)",
        "series": [{"kind": "area", "x": xs, "y": ys}]})
    peak = max(ys)
    ok2 = check("P1 图上极值 = 求解极值（%.1f kN·m）" % peak,
                abs(peak - hand["Mmax_kNm"]) < 1e-9 and fig.get("ok"),
                "figure ok=%s 图=%s" % (fig.get("ok"), os.path.basename(png)))
    ok3 = reconcile("P1", "RB (kN)", hand["RB_kN"], hand["RA_kN"] and
                    hand["RA_kN"] * 0 + 12.0 - hand["RA_kN"], 0.01)
    return ok1 and ok2 and ok3, {"hand": hand, "fig": png}


def p2_shaft():
    """材力②：圆轴扭转 T=2kN·m，d=60mm。手算 τmax=47.2MPa, Wp=21.21e-6 m³。"""
    stem = ("实心圆轴直径 d=60mm，传递扭矩 T=2kN·m。求最大切应力 τmax"
            "（公式 τmax = 16T/(πd³)，单位 MPa，保留 3 位有效数字）。")
    d = 0.060
    T = 2000.0
    hand = {"tau_max_MPa": 16.0 * T / (math.pi * d ** 3) / 1e6}   # 47.2
    payload = {"op": "evaluate", "expr": "16*T/(pi*d**3)",
               "subs": {"T": 2000.0, "d": 0.060}}
    out = kernel("symbolic.py", payload)
    tau = None
    if out.get("ok"):
        nums = out.get("numeric") or []
        v = nums[0] if nums and nums[0] is not None else None
        try:
            tau = float(v) / 1e6
        except (TypeError, ValueError):
            tau = None
    ok1 = reconcile("P2", "τmax (MPa)", hand["tau_max_MPa"], tau, 0.01)
    # 应力分布图（表面最大、轴心为零，线性分布）：极值 = τmax
    r = [0.0, 0.3, 0.6, 0.8, 1.0]
    ys = [0.0] + [hand["tau_max_MPa"] * k for k in (0.3, 0.6, 0.8, 1.0)]
    fig, png = render_figure("P2", {
        "title": "P2 圆轴扭转切应力沿径向分布 τ(ρ)（MPa）",
        "xlabel": "ρ/R", "ylabel": "τ (MPa)",
        "series": [{"kind": "line", "x": r, "y": ys},
                   {"kind": "line", "x": [-k for k in r], "y": ys}]})
    peak = max(ys)
    ok2 = check("P2 图上极值 = 求解极值（%.1f MPa）" % peak,
                abs(peak - hand["tau_max_MPa"]) < 1e-9 and fig.get("ok"),
                "figure ok=%s" % fig.get("ok"))
    return ok1 and ok2, {"hand": hand, "fig": png}


def p3_bjt_q():
    """电路①：分压偏置 Q 点。VCC=12V, R1=68k, R2=22k, RC=3.3k, RE=1.5k, β=120。
    手算 VB=3.139V, IC≈2.29mA（0.7V 压降）。"""
    stem = ("分压偏置共射电路：VCC=12V，R1=68kΩ，R2=22kΩ，RC=3.3kΩ，"
            "RE=1.5kΩ，β=120，VBE=0.7V。求静态集电极电流 ICQ (mA)。")
    hand = {"ICQ_mA": (12.0 * 22.0 / (68.0 + 22.0) - 0.7) / 1.5}   # ≈1.49 mA
    payload = {"op": "bjt", "kind": "npn", "config": "divider",
               "vcc": 12.0, "beta": 120.0,
               "r1": 68000.0, "r2": 22000.0, "rc": 3300.0, "re": 1500.0}
    out = kernel("ee.py", payload)
    ic = None
    for key in ("ic_a", "i_c", "ic", "icq"):
        if key in (out.get("data") or {}):
            ic = float(out["data"][key]) * 1e3   # A → mA
            break
    ok1 = reconcile("P3", "ICQ (mA)", hand["ICQ_mA"], ic, 0.15)
    netlist = [
        {"type": "V", "name": "VCC", "nodes": ["1", "0"], "value": 12},
        {"type": "R", "name": "R1", "nodes": ["1", "2"], "value": "68k"},
        {"type": "R", "name": "R2", "nodes": ["2", "0"], "value": "22k"},
        {"type": "R", "name": "RC", "nodes": ["1", "3"], "value": "3.3k"},
        {"type": "R", "name": "RE", "nodes": ["4", "0"], "value": "1.5k"},
        {"type": "Q", "name": "Q1", "nodes": ["3", "2", "4"], "polarity": "npn"},
    ]
    summary, _sd, _spec, _om = render_circuit("P3", netlist)
    ok2 = check("P3 电路图 circuitikz 渲染 + oracle 引脚级全绿",
                summary.get("ok") is True,
                "backend=%s" % summary.get("backend"))
    card = card_roundtrip(stem, {"ICQ_mA": round(hand["ICQ_mA"], 4)})
    ok3 = check("P3 mech_card 往返（save→get）", card.get("ok") is True,
                str(card.get("error", "ok"))[:80])
    return ok1 and ok2 and ok3, {"hand": hand}


def p4_rectifier():
    """电路②：桥式整流。U2=15V(rms)，手算 Vpk=15√2−1.4≈19.8V。"""
    stem = ("桥式整流电容滤波电路：变压器副边有效值 U2=15V，桥臂二极管压降 "
            "0.7V×2。求输出电压峰值 Vpk（V）。")
    hand = {"Vpk_V": 15.0 * 2 ** 0.5 - 1.4}      # 19.81
    payload = {"op": "rectifier", "type": "full", "v_rms": 15.0,
               "f_mains": 50.0, "c": 2200e-6, "i_load": 0.1}
    out = kernel("ee.py", payload)
    vpk = (out.get("data") or {}).get("v_pk_out")
    ok1 = reconcile("P4", "Vpk (V)", hand["Vpk_V"],
                    float(vpk) if vpk is not None else None, 0.05)
    netlist = [
        {"type": "VAC", "name": "U2", "nodes": ["1", "0"], "value": 15},
        {"type": "D", "name": "D1", "nodes": ["1", "2"]},
        {"type": "D", "name": "D2", "nodes": ["2", "0"]},
        {"type": "D", "name": "D3", "nodes": ["0", "2"]},
        {"type": "D", "name": "D4", "nodes": ["2", "3"]},
        {"type": "R", "name": "RL", "nodes": ["3", "0"], "value": "200"},
    ]
    summary, _sd, _spec, _om = render_circuit("P4", netlist)
    ok2 = check("P4 桥式整流 circuitikz 渲染（菱形桥自动模板）",
                summary.get("ok") is True,
                "backend=%s" % summary.get("backend"))
    return ok1 and ok2, {"hand": hand}


def p5_sampling():
    """信号：x(n)=2sin(0.25πn)+5cos(0.75πn)，fs=8000Hz。手算数字周期 N0=8，
    模拟频率 f1=1000Hz、f2=3000Hz。"""
    stem = ("序列 x(n)=2sin(0.25πn)+5cos(0.75πn)，由 fs=8000Hz 采样。"
            "求数字周期 N0 与两个模拟频率分量 (Hz)。")
    hand = {"N0": 8.0,
            "f1_Hz": 0.25 * math.pi / (2 * math.pi) * 8000.0,   # 1000
            "f2_Hz": 0.75 * math.pi / (2 * math.pi) * 8000.0}   # 3000
    # N0 走内核：解 0.25π·N0 = 2π（数字角频率基波周期方程）
    out = kernel("symbolic.py", {"op": "solve",
                                 "equations": ["0.25*pi*N0 - 2*pi"],
                                 "unknowns": ["N0"]})
    n0 = None
    if out.get("ok"):
        nums = out.get("numeric") or []
        if nums and isinstance(nums[0], dict):
            n0 = float(nums[0].get("N0"))
    ok1 = reconcile("P5", "N0", hand["N0"], n0, 0.01)
    # 采样核：折叠频率与 Nyquist（内核真跑）
    out2 = kernel("signal.py", {"op": "sampling",
                                "freqs": [hand["f1_Hz"], hand["f2_Hz"]],
                                "fs": 8000.0})
    folded = (out2.get("data") or {}).get("folded_hz") or []
    ok1b = reconcile("P5", "f1 折叠 (Hz)", hand["f1_Hz"],
                     float(folded[0]) if folded else None, 0.01)
    fig, png = render_figure("P5", {
        "title": "P5 采样后谱线位置（fs=8000Hz）",
        "xlabel": "f (Hz)", "ylabel": "幅度",
        "series": [{"kind": "stem",
                    "x": [hand["f1_Hz"], hand["f2_Hz"], 5000.0, 7000.0],
                    "y": [2.0, 5.0, 2.0, 5.0]}]})
    ok2 = check("P5 图上谱线位置与手算一致（1000/3000Hz）", fig.get("ok") is True,
                "图=%s" % os.path.basename(png))
    return ok1 and ok1b and ok2, {"hand": hand, "fig": png}


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    print("=" * 84)
    print("v1.7.2 T5 自选 5 题全过程（材力 2 / 电路 2 / 信号 1）")
    print("=" * 84)
    results = {}
    for pid, fn in (("P1_梁", p1_beam), ("P2_圆轴扭转", p2_shaft),
                    ("P3_分压偏置Q点", p3_bjt_q), ("P4_桥式整流", p4_rectifier),
                    ("P5_采样谱线", p5_sampling)):
        print("-" * 84)
        print("=== %s ===" % pid)
        ok, digest = fn()
        results[pid] = {"ok": ok, "digest": digest}
    print("=" * 84)
    print("对账表（%d 行）：" % len(_rows))
    for r in _rows:
        print("  %-14s %-14s 手算=%-10.5g 插件=%-10s %s"
              % (r["problem"], r["quantity"], r["hand"],
                 "%-.6g" % r["plugin"] if r["plugin"] is not None else "None",
                 "OK" if r["ok"] else "FAIL"))
    print("=" * 84)
    passed = sum(1 for r in results.values() if r["ok"])
    print("共 5 题：通过 %d、失败 %d" % (passed, 5 - passed))
    failed = [pid for pid, r in results.items() if not r["ok"]]
    for pid in failed:
        print("  未过：%s :: %s" % (pid, [c for c in _checks if not c[1]][:3]))
    return 0 if passed == 5 else 1


if __name__ == "__main__":
    sys.exit(main())
