#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Z1 刚度层用例：≥12 条，每条都配独立手算锚点（不取自本工具输出）。

锚点来源：材料力学标准解析式（教材公式），或对同一题的静力/位移法手推。
运行：python test/cases/stiffness_cases.py
"""

import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import analyze  # noqa: E402

FAILS = []


def chk(name, actual, expected, tol=1e-6, rel=True):
    if actual is None:
        ok = False
        err = float("inf")
    else:
        err = abs(actual - expected)
        if rel:
            ok = err <= tol * max(abs(expected), 1e-12)
        else:
            ok = err <= tol
    if not ok:
        FAILS.append(name)
    print("%s %-46s actual=%-18.10g expected=%-18.10g" %
          ("PASS" if ok else "FAIL", name, actual if actual is not None else float("nan"),
           expected))
    return ok


def run(spec):
    return analyze.analyze(spec)


def rect(b, h):
    return {"shape": "rect", "params": {"b": b, "h": h}, "E": 200000.0,
            "material": "Q235"}


E = 200000.0                        # MPa（spec 里的 E 按 units.stress 解释）
E_PA = E * 1e6
I1 = 0.1 * 0.1 ** 3 / 12.0          # 0.1×0.1 方截面
EI1 = E_PA * I1
I2 = 0.1 * 0.2 ** 3 / 12.0
EI2 = E_PA * I2


def case1():
    """简支梁均布：v_max = 5qL⁴/(384EI) 跨中；θ_A = qL³/(24EI)。"""
    L, qN = 4.0, 10000.0
    spec = {"kind": "beam", "length": L,
            "supports": [{"type": "pin", "x": 0}, {"type": "roller", "x": L}],
            "loads": [{"type": "distributed", "x0": 0, "x1": L,
                       "q0": -qN / 1000.0, "q1": -qN / 1000.0}],
            "section": rect(0.1, 0.2), "stations": [L / 2]}
    r = run(spec)
    v = r["deformation"]
    chk("1 简支均布 v_max", v["v_min"], -5 * qN * L ** 4 / (384 * EI2), 1e-9)
    chk("1 简支均布 θ_A", v["theta_A"], -qN * L ** 3 / (24 * EI2), 1e-9)
    chk("1 简支均布 v(跨中)", v["at"]["2"]["v"], -5 * qN * L ** 4 / (384 * EI2), 1e-9)


def case2():
    """悬臂自由端集中：v_tip = PL³/(3EI)、θ_tip = PL²/(2EI)。"""
    L, PN = 2.0, 10000.0
    spec = {"kind": "beam", "length": L,
            "supports": [{"type": "fixed", "x": 0}],
            "loads": [{"type": "point_force", "x": L, "value": -PN / 1000.0}],
            "section": rect(0.1, 0.2), "stations": [L]}
    r = run(spec)
    v = r["deformation"]
    chk("2 悬臂端载 v_tip", v["v_min"], -PN * L ** 3 / (3 * EI2), 1e-9)
    chk("2 悬臂端载 θ_tip", v["theta_B"], -PN * L ** 2 / (2 * EI2), 1e-9)


def case3():
    """悬臂均布 q=10kN/m、L=2m、E=200GPa、100×100 → σ_max=120MPa、v_tip=0.012m。"""
    L, qN = 2.0, 10000.0
    spec = {"kind": "beam", "length": L,
            "supports": [{"type": "fixed", "x": 0}],
            "loads": [{"type": "distributed", "x0": 0, "x1": L,
                       "q0": -qN / 1000.0, "q1": -qN / 1000.0}],
            "section": rect(0.1, 0.1), "stations": [L]}
    r = run(spec)
    v = r["deformation"]
    chk("3 悬臂均布 v_tip", v["v_min"], -0.012, 1e-9)
    chk("3 悬臂均布 σ_max(MPa)", r["stresses"]["sigma_max"], 120.0, 1e-9)


def case4():
    """简支跨中集中：v_max = PL³/(48EI)。"""
    L, PN = 4.0, 10000.0
    spec = {"kind": "beam", "length": L,
            "supports": [{"type": "pin", "x": 0}, {"type": "roller", "x": L}],
            "loads": [{"type": "point_force", "x": L / 2, "value": -PN / 1000.0}],
            "section": rect(0.1, 0.2), "stations": [L / 2]}
    r = run(spec)
    v = r["deformation"]
    chk("4 简支跨中载 v_max", v["v_min"], -PN * L ** 3 / (48 * EI2), 1e-9)


def m_at(x_val, r):
    """内力图在 x 处的 M（取该 x 的第一个采样点）。"""
    vals = [p["value"] for p in r["diagrams"]["M"] if abs(p["x"] - x_val) < 1e-9]
    return vals[0] if vals else None


def case5():
    """两端固定梁均布（一次超静定）：R=qL/2、M(0)=M(L)=−qL²/12、|v|max=qL⁴/(384EI)。"""
    L, q = 4.0, 10.0
    spec = {"kind": "beam", "length": L,
            "supports": [{"type": "fixed", "x": 0}, {"type": "fixed", "x": L}],
            "loads": [{"type": "distributed", "x0": 0, "x1": L, "q0": -q, "q1": -q}],
            "section": rect(0.1, 0.2), "stations": [L / 2]}
    r = run(spec)
    v = r["deformation"]
    chk("5 固端均布 R_A(kN)", r["reactions"][0]["Ry"], q * L / 2.0, 1e-8)
    chk("5 固端均布 M(0)(kN·m)", m_at(0.0, r), -q * L ** 2 / 12.0, 1e-8)
    chk("5 固端均布 M(L)(kN·m)", m_at(L, r), -q * L ** 2 / 12.0, 1e-8)
    chk("5 固端均布 |v|max", v["v_abs_max"], q * 1000.0 * L ** 4 / (384 * EI2), 1e-8)
    chk("5 固端均布 θ_A", v["theta_A"], 0.0, 1e-12, rel=False)


def case6():
    """两端固定梁中部集中（一次超静定）：M(0) = M(L) = −PL/8。"""
    L, P = 4.0, 10.0
    spec = {"kind": "beam", "length": L,
            "supports": [{"type": "fixed", "x": 0}, {"type": "fixed", "x": L}],
            "loads": [{"type": "point_force", "x": L / 2, "value": -P}],
            "section": rect(0.1, 0.2), "stations": [L / 2]}
    r = run(spec)
    chk("6 固端中部载 M(0)(kN·m)", m_at(0.0, r), -P * L / 8.0, 1e-8)
    chk("6 固端中部载 M(L)(kN·m)", m_at(L, r), -P * L / 8.0, 1e-8)
    chk("6 固端中部载 R_A(kN)", r["reactions"][0]["Ry"], P / 2.0, 1e-8)


def case7():
    """阶梯轴扭转：τ₁ = 15.915494 MPa、φ = 9.947184e-3 rad。"""
    d, L, T, G = 0.02, 0.5, 25.0, 80000.0      # G 按 MPa
    spec = {"kind": "shaft", "length": L,
            "supports": [{"type": "fixed", "x": 0}],
            "loads": [{"type": "point_torque", "x": L, "value": T / 1000.0}],
            "section": {"shape": "circle", "params": {"d": d}, "E": 200000.0},
            "G": G, "stations": [L]}
    r = run(spec)
    G_PA = G * 1e6
    J = math.pi * d ** 4 / 32.0
    chk("7 阶梯轴 τ₁(MPa)", r["stresses"]["tau_torsion_max"], T * d / (2 * J) / 1e6, 1e-9)
    chk("7 阶梯轴 φ(rad)", r["deformation"]["at"]["0.5"]["phi"],
        T * L / (G_PA * J), 1e-9)


def case8():
    """静定桁架 3 杆：AD/CD = −7.0711 kN（压）、BD 为零杆。"""
    nodes = [{"name": "A", "x": 0, "y": 0}, {"name": "B", "x": 2, "y": 0},
             {"name": "C", "x": 4, "y": 0}, {"name": "D", "x": 2, "y": 2}]
    members = [{"name": "AB", "a": "A", "b": "B"}, {"name": "BC", "a": "B", "b": "C"},
               {"name": "BD", "a": "B", "b": "D"}, {"name": "AD", "a": "A", "b": "D"},
               {"name": "CD", "a": "C", "b": "D"}]
    for m in members:
        m["section"] = rect(0.05, 0.05)
    spec = {"kind": "truss", "nodes": nodes, "members": members,
            "supports": [{"node": "A", "type": "pin"}, {"node": "C", "type": "roller"}],
            "loads": [{"node": "D", "Fy": -10.0}]}
    r = run(spec)
    by = {m["name"]: m["N"] for m in r["members"]}
    chk("8 桁架 N_AD(kN)", by["AD"], -10.0 / math.sqrt(2.0), 1e-9)
    chk("8 桁架 N_CD(kN)", by["CD"], -10.0 / math.sqrt(2.0), 1e-9)
    chk("8 桁架 N_BD(kN)", by["BD"], 0.0, 1e-12, rel=False)
    chk("8 桁架 零杆识别", 1.0 if "BD" in r["zero_members"] else 0.0, 1.0, 0.0, rel=False)


def case9():
    """单跨门式刚架（铰支）：M_CA = M_CD = 8.889 kN·m、梁跨中 11.111 kN·m。

    手推（对称、两铰支、无侧移）：θ_C(2EI/L + 3EI/h) = qL²/12
    → θ_C = qL²/(12EI·1.5) = 8.889/EI；M_CA = 3EI/h·θ_C = 8.889，
    M_CD = 2EI/L·θ_C − qL²/12 = −8.889；M_mid = qL²/8 − 8.889 = 11.111。
    """
    L, h, q = 4.0, 3.0, 10.0
    nodes = [{"name": "A", "x": 0, "y": 0}, {"name": "B", "x": L, "y": 0},
             {"name": "C", "x": 0, "y": h}, {"name": "D", "x": L, "y": h}]
    members = [{"name": "AC", "a": "A", "b": "C"}, {"name": "CD", "a": "C", "b": "D"},
               {"name": "DB", "a": "D", "b": "B"}]
    for m in members:
        m["section"] = rect(0.1, 0.1)
    spec = {"kind": "frame", "nodes": nodes, "members": members,
            "supports": [{"node": "A", "type": "pin"}, {"node": "B", "type": "pin"}],
            "loads": [], "member_udl": [{"member": "CD", "q": -q}]}
    r = run(spec)
    mby = {m["name"]: m for m in r["members"]}
    chk("9 刚架 R_Ay+R_By(kN)", r["reactions"][0]["Fy"] + r["reactions"][1]["Fy"], q * L, 1e-9)
    chk("9 刚架 R_Ay(kN)", r["reactions"][0]["Fy"], q * L / 2.0, 1e-9)
    chk("9 刚架 柱顶 |M_CA|(kN·m)", abs(mby["AC"]["M_b"]), 8.8889, 1e-4)
    chk("9 刚架 梁端 |M_CD|(kN·m)", abs(mby["CD"]["M_a"]), 8.8889, 1e-4)


def case10():
    """二次超静定连续梁（等跨两跨均布）：R_B = 1.25qL、M_B = −qL²/8。"""
    L, q = 4.0, 10.0
    spec = {"kind": "beam", "length": 2 * L,
            "supports": [{"type": "pin", "x": 0}, {"type": "roller", "x": L},
                         {"type": "roller", "x": 2 * L}],
            "loads": [{"type": "distributed", "x0": 0, "x1": 2 * L, "q0": -q, "q1": -q}],
            "section": rect(0.1, 0.2), "stations": [L]}
    r = run(spec)
    chk("10 连续梁 R_B(kN)", r["reactions"][1]["Ry"], 1.25 * q * L, 1e-6)
    chk("10 连续梁 R_A(kN)", r["reactions"][0]["Ry"], 0.375 * q * L, 1e-6)
    m_at = [p["value"] for p in r["diagrams"]["M"] if abs(p["x"] - L) < 1e-9]
    chk("10 连续梁 M_B(kN·m)", min(m_at) if m_at else None, -q * L ** 2 / 8.0, 1e-6)


def case11():
    """变截面悬臂：v_tip = −P[(7/3)/EI₁ + (1/3)/EI₂]（逐段积分）。"""
    PN = 10000.0
    spec = {"kind": "beam", "length": 2.0,
            "supports": [{"type": "fixed", "x": 0}],
            "loads": [{"type": "point_force", "x": 2.0, "value": -PN / 1000.0}],
            "section": rect(0.1, 0.1),
            "segments": [{"x0": 0.0, "x1": 1.0, "E": E, "I": I1},
                         {"x0": 1.0, "x1": 2.0, "E": E, "I": I2}],
            "stations": [2.0]}
    r = run(spec)
    expect = -PN * ((7.0 / 3.0) / EI1 + (1.0 / 3.0) / EI2)
    chk("11 变截面悬臂 v_tip", r["deformation"]["v_min"], expect, 1e-8)


def case12():
    """缺 E 的梁：必须明确"变形不可算"，不许静默给 0。"""
    spec = {"kind": "beam", "length": 4.0,
            "supports": [{"type": "pin", "x": 0}, {"type": "roller", "x": 4.0}],
            "loads": [{"type": "distributed", "x0": 0, "x1": 4.0, "q0": -10000.0,
                       "q1": -10000.0}],
            "section": {"shape": "rect", "params": {"b": 0.1, "h": 0.2}}}
    r = run(spec)
    d = r.get("deformation") or {}
    ok = (d.get("available") is False) and bool(d.get("reason"))
    has_warn = any("缺 section.E" in w or "不可算" in w for w in r.get("warnings") or [])
    if not ok or not has_warn:
        FAILS.append("12 缺 E 明说不可算")
    print("%s %-46s available=%s warn=%s" %
          ("PASS" if (ok and has_warn) else "FAIL", "12 缺 E 明说不可算",
           d.get("available"), has_warn))


def case13():
    """两端固定拉压杆（轴向一次超静定）：R_A=20、R_B=10、N=+20/−10 kN。"""
    spec = {"kind": "bar", "length": 3.0,
            "supports": [{"type": "fixed", "x": 0}, {"type": "fixed", "x": 3.0}],
            "loads": [{"type": "point_force", "x": 1.0, "value": 30.0, "dir": "axial"}],
            "section": rect(0.05, 0.05),
            "stations": [0.5, 2.0]}
    r = run(spec)
    chk("13 固定杆 R_A 大小(kN)", abs(r["reactions"][0]["Rx"]), 20.0, 1e-9)
    chk("13 固定杆 R_B 大小(kN)", abs(r["reactions"][1]["Rx"]), 10.0, 1e-9)
    nmax = max(p["value"] for p in r["diagrams"]["N"])
    nmin = min(p["value"] for p in r["diagrams"]["N"])
    chk("13 固定杆 N_max(kN)", nmax, 20.0, 1e-9)
    chk("13 固定杆 N_min(kN)", nmin, -10.0, 1e-9)


def case14():
    """v3.3.1 回归护栏：桁架/刚架缺 EI 的分叉行为。

    v3.3.0 把 `EI = EA×0.01` 的占位逻辑放进了桁架/刚架**共用**函数，
    结果刚架缺 EI 时静默用占位值，实测门式刚架 u_C 错 26.6 倍、v_C 错 30 倍。
    本用例把两条路径都钉死：

      * 桁架（只有轴力）：允许缺 EI，但 **warnings 必须说明**；
      * 刚架（位移/弯矩分配依赖 EI）：**必须报错**，且错误里点名 "EI"。
    """
    # 桁架：缺 EI 应可用，且给出占位说明
    t_nodes = [{"name": "A", "x": 0, "y": 0}, {"name": "B", "x": 2, "y": 0},
               {"name": "C", "x": 1, "y": 1.5}]
    t_spec = {"kind": "truss", "nodes": t_nodes,
              "members": [{"name": "AB", "a": "A", "b": "B", "EA": 1e6},
                          {"name": "AC", "a": "A", "b": "C", "EA": 1e6},
                          {"name": "BC", "a": "B", "b": "C", "EA": 1e6}],
              "supports": [{"node": "A", "type": "pin"},
                           {"node": "B", "type": "roller"}],
              "loads": [{"node": "C", "Fx": 0, "Fy": -10}]}
    tr = run(t_spec)
    warns = " ".join(tr.get("warnings") or [])
    chk("14 桁架缺 EI 仍可解(ok)", 1.0 if tr.get("ok") else 0.0, 1.0, 1e-12)
    chk("14 桁架缺 EI 有占位告警(1=有)", 1.0 if ("EI" in warns and "占位" in warns) else 0.0, 1.0, 1e-12)
    mby = {m["name"]: m for m in tr["members"]}
    chk("14 桁架 AB 轴力(kN)", mby["AB"]["N"], 3.3333, 1e-4)

    # 刚架：缺 EI 必须报错（不能静默用占位值）
    f_nodes = [{"name": "A", "x": 0, "y": 0}, {"name": "B", "x": 0, "y": 3},
               {"name": "C", "x": 4, "y": 3}]
    f_spec = {"kind": "frame", "nodes": f_nodes,
              "members": [{"name": "AB", "a": "A", "b": "B", "EA": 1000},
                          {"name": "BC", "a": "B", "b": "C", "EA": 1000}],
              "supports": [{"node": "A", "type": "fixed"}],
              "loads": [{"node": "C", "Fx": 10, "Fy": 0}]}
    raised = None
    try:
        run(f_spec)
    except Exception as exc:  # noqa: BLE001 —— 这里要的正是"抛错"
        raised = exc
    chk("14 刚架缺 EI 必须报错(1=报错)",
        1.0 if raised is not None else 0.0, 1.0, 1e-12)
    chk("14 报错点名 EI(1=点名)",
        1.0 if (raised is not None and "EI" in str(raised)) else 0.0, 1.0, 1e-12)

    # 刚架给了 EI 就该正常解（防止把合法输入一起拒掉）
    f2 = {"kind": "frame", "nodes": f_nodes,
          "members": [{"name": "AB", "a": "A", "b": "B", "EA": 1000, "EI": 300.0},
                      {"name": "BC", "a": "B", "b": "C", "EA": 1000, "EI": 300.0}],
          "supports": [{"node": "A", "type": "fixed"}],
          "loads": [{"node": "C", "Fx": 10, "Fy": 0}]}
    fr = run(f2)
    nb = {n["name"]: n for n in fr["nodes"]}
    chk("14 刚架 EI=300 的 u_C", nb["C"]["u"], 0.34, 1e-6)


def main():
    bad_cases = []
    for fn in (case1, case2, case3, case4, case5, case6, case7, case8,
               case9, case10, case11, case12, case13, case14):
        before = len(FAILS)
        try:
            fn()
        except Exception as exc:  # 任何异常都算该条失败
            FAILS.append("%s 抛异常" % fn.__name__)
            print("FAIL %s 抛异常：%s: %s" % (fn.__name__, type(exc).__name__, exc))
        if len(FAILS) > before:
            bad_cases.append(fn.__name__)
    print("-" * 72)
    print("%d/%d 条用例通过（%d 个检查点）；未通过：%s" %
          (14 - len(bad_cases), 14, len(FAILS), bad_cases or "无"))
    return 0 if not bad_cases else 1


if __name__ == "__main__":
    sys.exit(main())
