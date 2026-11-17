# -*- coding: utf-8 -*-
"""平面杆系刚度法：桁架（轴力）与刚架（杆端内力）。

analyze.py 的内力层只处理"单根构件沿 x 的静定问题"；本模块补上节点+杆件模型：
  - plane_truss：2 自由度/节点，只传轴力，输出各杆轴力（拉正压负）+ 零杆。
  - plane_frame：3 自由度/节点，杆端 6×6 单元刚度，输出杆端内力与弯矩图数据。

约定（与 analyze.py 一致）：x 向右、y 向上、转角逆时针为正；
长度基准 m、力基准 kN，故 EA 单位 kN、EI 单位 kN·m²。
"""
import math

import numpy as np


class StiffnessError(Exception):
    """刚度法建模/求解错误（analyze.py 转成 SpecError 的可读文案）。"""

    def __init__(self, msg, detail=""):
        super().__init__(msg)
        self.msg = msg
        self.detail = detail


def _node_index(nodes):
    idx = {}
    for i, n in enumerate(nodes):
        nm = n.get("name")
        if nm in idx:
            raise StiffnessError("节点名重复：%r" % (nm,))
        idx[nm] = i
    return idx


def _geom(nodes, idx, m):
    i, j = idx.get(m["a"]), idx.get(m["b"])
    if i is None or j is None:
        raise StiffnessError("杆件 %r 引用了不存在的节点（a=%r, b=%r）"
                             % (m.get("name"), m.get("a"), m.get("b")))
    x1, y1 = float(nodes[i]["x"]), float(nodes[i]["y"])
    x2, y2 = float(nodes[j]["x"]), float(nodes[j]["y"])
    L = math.hypot(x2 - x1, y2 - y1)
    if L <= 0.0:
        raise StiffnessError("杆件 %r 长度为 0（两端节点重合）" % (m.get("name"),))
    return i, j, x1, y1, x2, y2, L, (x2 - x1) / L, (y2 - y1) / L


def _supports(nodes, idx, supports, ndof_per_node):
    """返回 (固定自由度集合, 每个支座的约束分量列表)。"""
    fixed = []
    per = []
    for s in supports:
        nm = s.get("node")
        if nm not in idx:
            raise StiffnessError("支座引用了不存在的节点 %r" % (nm,))
        base = ndof_per_node * idx[nm]
        t = s.get("type")
        if t == "fixed":
            comps = list(range(ndof_per_node))
        elif t == "pin":
            comps = list(range(min(2, ndof_per_node)))
        elif t == "roller":
            # 竖向可动（只能承担 y 向反力）；roller_x 表示水平可动
            if s.get("axis") == "x":
                comps = [0]
            else:
                comps = [1]
        else:
            raise StiffnessError("未知支座类型 %r（node=%r）" % (t, nm))
        comps = [base + c for c in comps]
        fixed.extend(comps)
        per.append({"node": nm, "type": t, "dofs": comps})
    if len(set(fixed)) != len(fixed):
        raise StiffnessError("支座约束重复（同一节点同一方向被约束两次）")
    return fixed, per


# ---------------------------------------------------------------------
# 桁架
# ---------------------------------------------------------------------

def plane_truss(nodes, members, supports, loads):
    n = len(nodes)
    if n < 2:
        raise StiffnessError("桁架至少需要 2 个节点")
    idx = _node_index(nodes)
    ndof = 2 * n
    K = np.zeros((ndof, ndof))
    F = np.zeros(ndof)
    elems = []
    for m in members:
        i, j, x1, y1, x2, y2, L, c, s = _geom(nodes, idx, m)
        EA = m["EA"]
        if EA <= 0:
            raise StiffnessError("杆件 %r 的 EA 必须 > 0" % (m.get("name"),))
        k = EA / L
        kl = k * np.array([[c * c, c * s, -c * c, -c * s],
                           [c * s, s * s, -c * s, -s * s],
                           [-c * c, -c * s, c * c, c * s],
                           [-c * s, -s * s, c * s, s * s]])
        dofs = [2 * i, 2 * i + 1, 2 * j, 2 * j + 1]
        K[np.ix_(dofs, dofs)] += kl
        elems.append({"name": m.get("name"), "a": m["a"], "b": m["b"],
                      "L": L, "EA": EA, "c": c, "s": s, "dofs": dofs})
    for ld in loads:
        nm = ld.get("node")
        if nm not in idx:
            raise StiffnessError("载荷引用了不存在的节点 %r" % (nm,))
        base = 2 * idx[nm]
        F[base] += float(ld.get("Fx", 0.0))
        F[base + 1] += float(ld.get("Fy", 0.0))

    fixed, per = _supports(nodes, idx, supports, 2)
    fixed_set = set(fixed)
    free = [d for d in range(ndof) if d not in fixed_set]
    if not free:
        raise StiffnessError("桁架全部自由度被约束，无需求解（请检查 supports）")
    Kff = K[np.ix_(free, free)]
    if abs(np.linalg.det(Kff)) < 1e-12 * max(1.0, float(np.linalg.norm(Kff))):
        raise StiffnessError("约束不足/机构", "桁架刚度矩阵奇异：约束不足或存在机构")
    d = np.zeros(ndof)
    try:
        d[free] = np.linalg.solve(Kff, F[free])
    except np.linalg.LinAlgError:
        raise StiffnessError("约束不足/机构", "桁架刚度矩阵奇异：约束不足或存在机构")
    reactions = []
    Rvec = K @ d - F
    for s in per:
        rec = {"node": s["node"], "type": s["type"], "Fx": 0.0, "Fy": 0.0}
        for dof in s["dofs"]:
            if dof - 2 * idx[s["node"]] == 0:
                rec["Fx"] = float(Rvec[dof])
            else:
                rec["Fy"] = float(Rvec[dof])
        reactions.append(rec)
    out = []
    for e in elems:
        i, j = idx[e["a"]], idx[e["b"]]
        du = d[2 * j] - d[2 * i]
        dv = d[2 * j + 1] - d[2 * i + 1]
        N = e["EA"] / e["L"] * (du * e["c"] + dv * e["s"])
        out.append({"name": e["name"], "a": e["a"], "b": e["b"], "L": e["L"],
                    "N": float(N), "tension": bool(N > 0)})
    scale = max([abs(o["N"]) for o in out] + [1e-12])
    for o in out:
        o["zero_force"] = bool(abs(o["N"]) <= 1e-9 * scale)
    n_r = len(fixed)
    return {
        "nodes": [{"name": nd["name"], "x": float(nd["x"]), "y": float(nd["y"]),
                   "u": float(d[2 * idx[nd["name"]]]),
                   "v": float(d[2 * idx[nd["name"]] + 1])} for nd in nodes],
        "members": out,
        "reactions": reactions,
        "zero_members": [o["name"] for o in out if o["zero_force"]],
        "determinacy": {"m": len(members), "r": n_r, "j": n,
                        "static": 2 * n - n_r,
                        "degree": len(members) - (2 * n - n_r)},
        "u_max": float(max([abs(d[k]) for k in range(ndof)] + [0.0])),
    }


# ---------------------------------------------------------------------
# 刚架
# ---------------------------------------------------------------------

def _frame_local(EA, EI, L):
    a = EA / L
    b = 12.0 * EI / L ** 3
    c = 6.0 * EI / L ** 2
    dd = 4.0 * EI / L
    e = 2.0 * EI / L
    return np.array([
        [a, 0, 0, -a, 0, 0],
        [0, b, c, 0, -b, c],
        [0, c, dd, 0, -c, e],
        [-a, 0, 0, a, 0, 0],
        [0, -b, -c, 0, b, -c],
        [0, c, e, 0, -c, dd],
    ])


def _transform(c, s):
    return np.array([
        [c, s, 0, 0, 0, 0],
        [-s, c, 0, 0, 0, 0],
        [0, 0, 1, 0, 0, 0],
        [0, 0, 0, c, s, 0],
        [0, 0, 0, -s, c, 0],
        [0, 0, 0, 0, 0, 1],
    ])


def plane_frame(nodes, members, supports, loads, member_udl=None):
    n = len(nodes)
    idx = _node_index(nodes)
    ndof = 3 * n
    K = np.zeros((ndof, ndof))
    F = np.zeros(ndof)
    elems = []
    for m in members:
        i, j, x1, y1, x2, y2, L, c, s = _geom(nodes, idx, m)
        EA, EI = m["EA"], m["EI"]
        if EA <= 0 or EI < 0:
            raise StiffnessError("杆件 %r 的 EA 必须 > 0、EI 不能为负" % (m.get("name"),))
        kl = _frame_local(EA, EI, L)
        T = _transform(c, s)
        kg = T.T @ kl @ T
        dofs = [3 * i, 3 * i + 1, 3 * i + 2, 3 * j, 3 * j + 1, 3 * j + 2]
        K[np.ix_(dofs, dofs)] += kg
        elems.append({"name": m.get("name"), "a": m["a"], "b": m["b"], "L": L,
                      "EA": EA, "EI": EI, "c": c, "s": s, "dofs": dofs,
                      "kl": kl, "T": T, "q": 0.0})
    for ld in loads:
        nm = ld.get("node")
        if nm not in idx:
            raise StiffnessError("载荷引用了不存在的节点 %r" % (nm,))
        base = 3 * idx[nm]
        F[base] += float(ld.get("Fx", 0.0))
        F[base + 1] += float(ld.get("Fy", 0.0))
        F[base + 2] += float(ld.get("Mz", 0.0))
    for u in (member_udl or []):
        nm = u.get("member")
        hit = [e for e in elems if e["name"] == nm]
        if not hit:
            raise StiffnessError("分布载荷引用了不存在的杆件 %r" % (nm,))
        e = hit[0]
        q = float(u.get("q", 0.0))
        e["q"] = q
        Le = e["L"]
        feq = np.array([0.0, q * Le / 2.0, q * Le * Le / 12.0,
                        0.0, q * Le / 2.0, -q * Le * Le / 12.0])
        F[np.array(e["dofs"])] += e["T"].T @ feq

    fixed, per = _supports(nodes, idx, supports, 3)
    fixed_set = set(fixed)
    free = [d for d in range(ndof) if d not in fixed_set]
    if not free:
        raise StiffnessError("刚架全部自由度被约束（请检查 supports）")
    Kff = K[np.ix_(free, free)]
    if abs(np.linalg.det(Kff)) < 1e-14 * max(1.0, float(np.linalg.norm(Kff))):
        raise StiffnessError("约束不足/机构", "刚架刚度矩阵奇异：约束不足或存在机构")
    d = np.zeros(ndof)
    try:
        d[free] = np.linalg.solve(Kff, F[free])
    except np.linalg.LinAlgError:
        raise StiffnessError("约束不足/机构", "刚架刚度矩阵奇异：约束不足或存在机构")
    Rvec = K @ d - F
    reactions = []
    for s in per:
        rec = {"node": s["node"], "type": s["type"], "Fx": 0.0, "Fy": 0.0, "Mz": 0.0}
        base = 3 * idx[s["node"]]
        if base in s["dofs"]:
            rec["Fx"] = float(Rvec[base])
        if base + 1 in s["dofs"]:
            rec["Fy"] = float(Rvec[base + 1])
        if base + 2 in s["dofs"]:
            rec["Mz"] = float(Rvec[base + 2])
        reactions.append(rec)
    out = []
    for e in elems:
        de = d[np.array(e["dofs"])]
        fe = e["kl"] @ (e["T"] @ de)
        feq = np.array([0.0, e["q"] * e["L"] / 2.0, e["q"] * e["L"] * e["L"] / 12.0,
                        0.0, e["q"] * e["L"] / 2.0, -e["q"] * e["L"] * e["L"] / 12.0])
        fe = fe - feq
        out.append({"name": e["name"], "a": e["a"], "b": e["b"], "L": e["L"],
                    "N_a": float(-fe[0]), "V_a": float(fe[1]), "M_a": float(fe[2]),
                    "N_b": float(fe[3]), "V_b": float(-fe[4]), "M_b": float(-fe[5]),
                    "q": e["q"], "c": e["c"], "s": e["s"]})
    return {
        "nodes": [{"name": nd["name"], "x": float(nd["x"]), "y": float(nd["y"]),
                   "u": float(d[3 * idx[nd["name"]]]),
                   "v": float(d[3 * idx[nd["name"]] + 1]),
                   "rz": float(d[3 * idx[nd["name"]] + 2])} for nd in nodes],
        "members": out,
        "reactions": reactions,
        "determinacy": {"m": len(members), "r": len(fixed), "j": n,
                        "static": 3 * n - len(fixed),
                        "degree": 3 * len(members) + len(fixed) - 3 * n},
    }
