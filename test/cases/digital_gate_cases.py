#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.9.0 D1：数字门级图几何判据（D1–D8，吃最终 SVG 墨迹）+ 变异 4 条。

任务书 §5：8 条判据全 0 + 变异 4/4 真红且各自红在对应判据；
§6：四张主图（半加器/全加器/三人表决器/NAND 半加器）出图、8 条全 0、
PNG ≥900px；§9 B1：判据在 v1.8.8 基线产物上 D1/D2/D4 必红（基线产物
目录由环境变量 MECH_DIGITAL_BASELINE_DIR 提供，缺省跳过并在报告记录）。

渲染走产品路径（scripts.schematic_tikz.render）进程内执行——与 CLI
同一渲染函数；变异通过 monkey-patch（绘图产物后处理 / 常量替换）注入，
不进产品代码。

D4 口径注：输出脚端点 = 门体右边界；反相门（有墨迹泡时）的端点在泡外缘
= 右边界 + 0.12 格（泡与体相切、泡与引线相切，链式连接；任务书 §3
"泡在输出脚与门体之间"+ 引线总长 0.5 格的必然结果）。
"""

import json
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(os.path.dirname(HERE))
for _p in (os.path.join(PLUGIN, "scripts"), os.path.join(PLUGIN, "tools"), HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

OUT_DIR = os.path.join(HERE, "..", "out", "digital")
MUT_DIR = os.path.join(OUT_DIR, "mut")
GATE_SET = ("AND", "NAND", "OR", "NOR", "XOR", "XNOR", "NOT", "BUFFER")
BUBBLE_TYPES = ("NAND", "NOR", "XNOR", "NOT")
TOL_EDGE = 0.01      # 格：端点贴边界容差（任务书 D4）
TOL_RECT_PT = 2.0    # pt：SVG 矩形 ↔ sidecar 边框匹配容差

CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-58s %s" % ("PASS" if ok else "FAIL", name, str(note)[:120]))


# ---------------------------------------------------------------------------
# 四张主图 spec（几何判据用；真值表在 digital_logic_cases.py）
# ---------------------------------------------------------------------------
def GATE(etype, name, **pins):
    return {"type": etype, "name": name, "pins": {k: str(v) for k, v in pins.items()}}


def PORT(name, node):
    return {"type": "Port", "name": name, "nodes": [str(node)]}


FIGURES = {
    "HA": {"size_cm": 9, "netlist": [
        GATE("XOR", "G1", in1=1, in2=2, out=3),
        GATE("AND", "G2", in1=1, in2=2, out=4),
        PORT("A", 1), PORT("B", 2), PORT("S", 3), PORT("C", 4),
    ]},
    "FA": {"size_cm": 9, "netlist": [
        GATE("XOR", "X1", in1=1, in2=2, out=5),
        GATE("XOR", "X2", in1=5, in2=3, out=6),
        GATE("AND", "A1", in1=1, in2=2, out=7),
        GATE("AND", "A2", in1=5, in2=3, out=8),
        GATE("OR", "O1", in1=7, in2=8, out=4),
        PORT("A", 1), PORT("B", 2), PORT("CIN", 3),
        PORT("S", 6), PORT("COUT", 4),
    ]},
    "VOTER": {"size_cm": 9, "netlist": [
        GATE("AND", "A1", in1=1, in2=2, out=5),
        GATE("AND", "A2", in1=2, in2=3, out=6),
        GATE("AND", "A3", in1=1, in2=3, out=7),
        GATE("OR", "O1", in1=5, in2=6, out=8),
        GATE("OR", "O2", in1=8, in2=7, out=4),
        PORT("A", 1), PORT("B", 2), PORT("C", 3), PORT("Y", 4),
    ]},
    "NAND_HA": {"size_cm": 9, "netlist": [
        GATE("NAND", "G1", in1=1, in2=2, out=5),
        GATE("NAND", "G2", in1=1, in2=5, out=6),
        GATE("NAND", "G3", in1=2, in2=5, out=7),
        GATE("NAND", "G4", in1=6, in2=7, out=3),
        PORT("A", 1), PORT("B", 2), PORT("S", 3),
    ]},
}


# ---------------------------------------------------------------------------
# 进程内渲染（产品路径 + 变异注入）
# ---------------------------------------------------------------------------
def render_figure(fig_name, mutators=(), out_dir=None, spec_overrides=None):
    """spec → schematic_tikz.render（进程内）。mutators = [(apply, undo)]。

    out_dir：变异必须写进 MUT_DIR，否则会把交付给人工复核的规范图覆盖成
    变异图（FA.png 曾被 MUT-E1 改成 "≥1"，肉眼复核会误判整棒不合格）。
    """
    import schematic_tikz
    spec = dict(spec_overrides if spec_overrides is not None else FIGURES[fig_name])
    base = out_dir or OUT_DIR
    spec["out"] = os.path.join(base, fig_name + ".png")
    os.makedirs(base, exist_ok=True)
    applied = []
    for apply_fn, undo_fn in mutators:
        apply_fn()
        applied.append(undo_fn)
    try:
        res = schematic_tikz.render(spec)
    finally:
        for undo_fn in reversed(applied):
            undo_fn()
    return res, spec["out"]


# ---------------------------------------------------------------------------
# D1–D8 判据（吃 SVG 墨迹 + sidecar 标定；不吃计划坐标）
# ---------------------------------------------------------------------------
def _k(fig):
    return fig["sidecar"]["affine"]["k"]


def _seg_pts(seg):
    return (seg["p1"], seg["p2"])


def d1_wire_ring_around_gate(fig):
    """D1 子句 C：门体四周被近乎等距的墨迹环包住（"回"字走线框）→ 红。

    基线缺陷的真实墨迹形态：外框是导线绕行环（不是第二个矩形），
    环到门体四边的距离一致（布局走廊 0.5 格）。判据：某门四侧
    （左/右/上/下）都存在完全落在 [0.05, 0.75] 格偏移带内、且与门体
    投影有交叠的墨迹段 → 判为环绕框。
    """
    findings = []
    k = _k(fig)
    for name, r in sorted(fig["gates"].items()):
        sides = {"L": False, "R": False, "T": False, "B": False}
        for seg in fig["svg_data"].get("segments") or []:
            p1, p2 = _seg_pts(seg)
            xs = (p1[0], p2[0])
            ys = (p1[1], p2[1])
            # 完全在带内才算该侧的环构件（跨进门体的段不算）
            if (all(r[0] - 0.75 * k <= x <= r[0] - 0.05 * k for x in xs)
                    and min(ys) < r[3] and max(ys) > r[1]):
                sides["L"] = True
            if (all(r[2] + 0.05 * k <= x <= r[2] + 0.75 * k for x in xs)
                    and min(ys) < r[3] and max(ys) > r[1]):
                sides["R"] = True
            if (all(r[1] - 0.75 * k <= y <= r[1] - 0.05 * k for y in ys)
                    and min(xs) < r[2] and max(xs) > r[0]):
                sides["T"] = True
            if (all(r[3] + 0.05 * k <= y <= r[3] + 0.75 * k for y in ys)
                    and min(xs) < r[2] and max(xs) > r[0]):
                sides["B"] = True
        if all(sides.values()):
            findings.append({"id": "D1", "level": "blocker", "gate": name,
                             "note": "门 %s 四侧均有等距墨迹环（走线绕行成"
                                     "'回'字框）" % name})
    return findings


def d1_single_rect_no_nesting(fig):
    """D1 blocker：每个门恰 1 个矩形；无矩形嵌套；无绕行环框。"""
    findings = []
    rects = fig["rects"]
    for name, gr in sorted(fig["gates"].items()):
        matched = [r for r in rects
                   if all(abs(r[i] - gr[i]) <= TOL_RECT_PT for i in range(4))]
        if len(matched) != 1:
            findings.append({"id": "D1", "level": "blocker", "gate": name,
                             "note": "门 %s 的矩形墨迹数=%d（应恰 1）"
                                     % (name, len(matched))})
    for i, a in enumerate(rects):
        for j, b in enumerate(rects):
            if i == j:
                continue
            if (a[0] < b[0] - TOL_RECT_PT and a[1] < b[1] - TOL_RECT_PT
                    and a[2] > b[2] + TOL_RECT_PT and a[3] > b[3] + TOL_RECT_PT):
                findings.append({"id": "D1", "level": "blocker", "gate": "-",
                                 "note": "矩形嵌套（外 %.0f,%.0f-%.0f,%.0f ⊃ 内 %.0f,%.0f-%.0f,%.0f）——两层框"
                                         % (a[0], a[1], a[2], a[3], b[0], b[1], b[2], b[3])})
    findings += d1_wire_ring_around_gate(fig)
    return findings


def d2_aspect(fig):
    """D2 blocker：门体宽高比 ≥1.3（竖长条红）。"""
    findings = []
    k = _k(fig)
    for name, r in sorted(fig["gates"].items()):
        w = (r[2] - r[0]) / k
        h = (r[3] - r[1]) / k
        if h <= 1e-9 or w / h < 1.3:
            findings.append({"id": "D2", "level": "blocker", "gate": name,
                             "note": "门 %s 宽高比 %.3f < 1.3（%.2f×%.2f 格）"
                                     % (name, w / h if h else 0.0, w, h)})
    return findings


def d3_operator_centered(fig):
    """D3 blocker：运算符字形存在且中心距门体中心 ≤0.2 格。"""
    findings = []
    k = _k(fig)
    scale = k / 28.34645669
    for name, r in sorted(fig["gates"].items()):
        gl = [g for g in fig["glyphs"]
              if r[0] - 0.5 <= g["pos"][0] <= r[2] + 0.5
              and r[1] - 0.5 <= g["pos"][1] <= r[3] + 0.5
              and g["size"] >= 8.0 * scale]
        if not gl:
            findings.append({"id": "D3", "level": "blocker", "gate": name,
                             "note": "门 %s 体内无运算符字形" % name})
            continue
        xs0 = [g["pos"][0] for g in gl]
        xs1 = [g["pos"][0] + 0.75 * g["size"] for g in gl]
        ys0 = [g["pos"][1] - 0.75 * g["size"] for g in gl]
        ys1 = [g["pos"][1] + 0.05 * g["size"] for g in gl]
        cx = (min(xs0) + max(xs1)) / 2.0
        cy = (min(ys0) + max(ys1)) / 2.0
        rcx, rcy = (r[0] + r[2]) / 2.0, (r[1] + r[3]) / 2.0
        dist = ((cx - rcx) ** 2 + (cy - rcy) ** 2) ** 0.5 / k
        if dist > 0.2:
            findings.append({"id": "D3", "level": "blocker", "gate": name,
                             "note": "门 %s 运算符中心距体中心 %.2f 格 > 0.2"
                                     % (name, dist)})
    return findings


def _pin_pts(sidecar, gate):
    out = {}
    for p in sidecar.get("pins") or []:
        if str(p.get("name")) == gate and str(p.get("pin")) in ("in1", "in2", "in", "out"):
            out[str(p["pin"])] = (p["x"], p["y"])
    return out


def _ink_endpoint_near(fig, pt, radius=0.8):
    for seg in fig["svg_data"].get("segments") or []:
        for q in (seg["p1"], seg["p2"]):
            if abs(q[0] - pt[0]) <= radius and abs(q[1] - pt[1]) <= radius:
                return True
    return False


def _bubble_circles_at_edge(fig, rect, k):
    """门体右边界附近的墨迹圆（反相泡候选）。"""
    x1 = rect[2]
    cy = (rect[1] + rect[3]) / 2.0
    out = []
    for c in fig["svg_data"].get("circles") or []:
        r_cell = c["r"] / k
        if not (0.03 <= r_cell <= 0.10):
            continue
        dx = (c["c"][0] - x1) / k
        dy = (c["c"][1] - cy) / k
        if -0.02 <= dx <= 0.14 and abs(dy) <= 0.06:
            out.append(c)
    return out


def d4_pins_on_boundary(fig):
    """D4 blocker：输入脚端点 x=左边界（中线 ±0.15 格）、输出脚 x=右边界
    （有泡时为泡外缘 = 右边界 + 0.12 格）；容差 0.01 格；且墨迹段端点
    落在脚端。"""
    findings = []
    k = _k(fig)
    for name, r in sorted(fig["gates"].items()):
        t = str(fig["sidecar_blocktype"].get(name, "")).upper()
        pins = _pin_pts(fig["sidecar"], name)
        cy = (r[1] + r[3]) / 2.0
        bubbles = _bubble_circles_at_edge(fig, r, k)
        out_x_target = r[2] + (0.12 * k if bubbles else 0.0)
        in_ys = sorted({(cy - 0.15 * k), (cy + 0.15 * k)}) \
            if any(p.startswith("in") and p != "out" for p in pins) \
            else [cy]
        for pname, pt in sorted(pins.items()):
            if pname == "out":
                ok = (abs(pt[0] - out_x_target) <= TOL_EDGE * k
                      and abs(pt[1] - cy) <= TOL_EDGE * k)
                note = "输出脚 x=%.3f 格（目标 %.3f）" % (
                    (pt[0] - r[0]) / k, (out_x_target - r[0]) / k)
            else:
                ok = (abs(pt[0] - r[0]) <= TOL_EDGE * k
                      and any(abs(pt[1] - ty) <= TOL_EDGE * k for ty in in_ys))
                note = "输入脚 %s (%.3f, %.3f) 格（目标 x=%.3f, y∈%s）" % (
                    pname, (pt[0] - r[0]) / k, (pt[1] - r[1]) / k,
                    0.0, ["%.2f" % ((ty - r[1]) / k) for ty in in_ys])
            if ok:
                ok = _ink_endpoint_near(fig, pt)
                note += "；墨迹端点=%s" % ("在" if ok else "缺")
            if not ok:
                findings.append({"id": "D4", "level": "blocker", "gate": name,
                                 "note": "门 %s %s" % (name, note)})
    return findings


def d5_no_diagonal(fig):
    """D5 blocker：无斜线段（diag=0）。"""
    findings = []
    k = _k(fig)
    for idx, seg in enumerate(fig["svg_data"].get("segments") or []):
        dx = abs(seg["p2"][0] - seg["p1"][0])
        dy = abs(seg["p2"][1] - seg["p1"][1])
        if dx > 0.3 and dy > 0.3:
            findings.append({"id": "D5", "level": "blocker", "gate": "-",
                             "note": "斜线段 #%d (%.1f,%.1f)-(%.1f,%.1f) %.2f 格"
                                     % (idx, seg["p1"][0], seg["p1"][1],
                                        seg["p2"][0], seg["p2"][1],
                                        (dx ** 2 + dy ** 2) ** 0.5 / k)})
    return findings


def d6_span(fig):
    """D6 high：总跨度 ≤8 格（>8 warning，>12 blocker）。

    跨度按 2 位小数量测精度比较（仿射折算的浮点尾差 ~1e-4 格不是真跨度）。
    """
    from digital_ink import ink_span_cells
    span = round(ink_span_cells(fig), 2)
    findings = []
    if span > 12:
        findings.append({"id": "D6", "level": "blocker", "gate": "-",
                         "note": "跨度 %.2f 格 > 12" % span})
    elif span > 8:
        findings.append({"id": "D6", "level": "warning", "gate": "-",
                         "note": "跨度 %.2f 格 > 8" % span})
    return findings, span


def d7_ports_at_edges(fig):
    """D7 high：端口圆在最左/最右列（±0.5 格）。"""
    findings = []
    k = _k(fig)
    xs = []
    for seg in fig["svg_data"].get("segments") or []:
        xs.extend((seg["p1"][0], seg["p2"][0]))
    for r in fig["rects"]:
        xs.extend((r[0], r[2]))
    if not xs:
        return findings
    xmin, xmax = min(xs), max(xs)
    for p in fig["sidecar"].get("pins") or []:
        if str(p.get("pin")) != "1":
            continue
        px = p["x"]
        if min(abs(px - xmin), abs(px - xmax)) > 0.5 * k:
            findings.append({"id": "D7", "level": "high", "gate": "-",
                             "note": "端口 %s 圆 (%.2f 格) 不在最左/最右列"
                                     % (p.get("name"), px / k)})
    return findings


def d8_bubbles(fig):
    """D8 high：NAND/NOR/XNOR/NOT 必有 1 个反相泡；AND/OR/XOR 必无。"""
    findings = []
    k = _k(fig)
    for name, r in sorted(fig["gates"].items()):
        t = str(fig["sidecar_blocktype"].get(name, "")).upper()
        bubbles = _bubble_circles_at_edge(fig, r, k)
        need = t in BUBBLE_TYPES
        if need and len(bubbles) != 1:
            findings.append({"id": "D8", "level": "high", "gate": name,
                             "note": "门 %s（%s）反相泡数=%d（应有 1）"
                                     % (name, t, len(bubbles))})
        elif not need and bubbles:
            findings.append({"id": "D8", "level": "high", "gate": name,
                             "note": "门 %s（%s）不该有反相泡（实测 %d 个）"
                                     % (name, t, len(bubbles))})
    return findings


def run_all_d(fig):
    """跑 D1–D8，返回 (findings, extras)。"""
    fig["sidecar_blocktype"] = {
        str(e.get("name")): str(e.get("type") or "").upper()
        for e in fig["sidecar"].get("block_borders") or []}
    findings = []
    findings += d1_single_rect_no_nesting(fig)
    findings += d2_aspect(fig)
    findings += d3_operator_centered(fig)
    findings += d4_pins_on_boundary(fig)
    findings += d5_no_diagonal(fig)
    d6f, span = d6_span(fig)
    findings += d6f
    findings += d7_ports_at_edges(fig)
    findings += d8_bubbles(fig)
    return findings, {"span_cells": span}


def findings_of(findings, cid):
    return [f for f in findings if f["id"] == cid]


# ---------------------------------------------------------------------------
# 变异（monkey-patch；不进产品代码）
# ---------------------------------------------------------------------------
def mut_d1_extra_frame():
    """MUT-D1：给每个门外再套一层布局块框（回字）。"""
    import schematic_grid
    orig = schematic_grid.embed

    def patched(elements, spec, pitch=1.0, bridge_style="ladder"):
        d = orig(elements, spec, pitch=pitch, bridge_style=bridge_style)
        extra = []
        for blk in d["blocks"]:
            if str(blk["type"]).upper() in GATE_SET:
                r = blk["rect"]
                extra.append({
                    "name": str(blk["name"]) + "F", "kind": "Block",
                    "type": "Block",
                    "rect": (r[0] - 0.08, r[1] - 0.08, r[2] + 0.08, r[3] + 0.08),
                    "terminals": {}, "node_map": {}, "nodes": [],
                    "params": {}, "element": None, "flip": False})
        d["blocks"].extend(extra)
        return d
    schematic_grid.embed = patched

    def undo():
        schematic_grid.embed = orig
    return undo


def mut_d2_stretch():
    """MUT-D2：把第一个门拉成 0.6×2.4 竖条（端子与导线首端跟随新边界，
    保持正交——让 D2 独红）。"""
    import schematic_grid
    orig = schematic_grid.embed

    def patched(elements, spec, pitch=1.0, bridge_style="ladder"):
        d = orig(elements, spec, pitch=pitch, bridge_style=bridge_style)
        blk = d["blocks"][0]
        x0, y0, x1, y1 = blk["rect"]
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        nr = (cx - 0.3, cy - 1.2, cx + 0.3, cy + 1.2)
        bubble = str(blk["type"]).upper() in BUBBLE_TYPES
        old_t = dict(blk["terminals"])
        new_t = {}
        for tname, (px, py) in old_t.items():
            nx = nr[2] + (0.12 if (bubble and tname == "out") else 0.0) \
                if tname == "out" else nr[0]
            new_t[tname] = (nx, py)
        blk["rect"] = nr
        blk["terminals"] = new_t
        moved = {tuple(old_t[t]): new_t[t] for t in old_t
                 if tuple(old_t[t]) != tuple(new_t[t])}

        def remap(pts):
            if not pts:
                return
            if tuple(pts[0]) in moved:
                pts[0] = moved[tuple(pts[0])]
            if len(pts) > 1 and tuple(pts[-1]) in moved:
                pts[-1] = moved[tuple(pts[-1])]
        for pts, _net, _owner in d["wires"]:
            remap(pts)
        return d
    schematic_grid.embed = patched

    def undo():
        schematic_grid.embed = orig
    return undo


def mut_d4_corner_pin():
    """MUT-D4：把第一个门的 in1 挪到门体左上角（导线沿体边正交跟随）。"""
    import schematic_grid
    orig = schematic_grid.embed

    def patched(elements, spec, pitch=1.0, bridge_style="ladder"):
        d = orig(elements, spec, pitch=pitch, bridge_style=bridge_style)
        blk = d["blocks"][0]
        r = blk["rect"]
        old = blk["terminals"].get("in1")
        if old is None:
            old = blk["terminals"].get("in")
            tname = "in"
        else:
            tname = "in1"
        if old is None:
            return d
        blk["terminals"][tname] = (r[0], r[1])
        for pts, _net, _owner in d["wires"]:
            if not pts:
                continue
            for end in (0, len(pts) - 1):
                if tuple(pts[end]) == tuple(old) or pts[end] == tuple(old):
                    if end == 0:
                        pts[0] = (r[0], r[1])
                        pts.insert(1, (r[0], old[1]))
                    else:
                        pts[-1] = (r[0], r[1])
                        pts.insert(len(pts) - 1, (r[0], old[1]))
        return d
    schematic_grid.embed = patched

    def undo():
        schematic_grid.embed = orig
    return undo


def mut_d8_no_bubble():
    """MUT-D8：去掉反相泡（GATE_BUBBLE_TYPES 清空 → 端子/泡一致消失）。"""
    import schematic_grid
    orig = schematic_grid.GATE_BUBBLE_TYPES
    schematic_grid.GATE_BUBBLE_TYPES = frozenset()

    def undo():
        schematic_grid.GATE_BUBBLE_TYPES = orig
    return undo


MUTATIONS = [
    ("MUT-D1", mut_d1_extra_frame, "D1", "FA"),
    ("MUT-D2", mut_d2_stretch, "D2", "FA"),
    ("MUT-D4", mut_d4_corner_pin, "D4", "FA"),
    ("MUT-D8", mut_d8_no_bubble, "D8", "NAND_HA"),
]


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def main(argv):
    mut_only = "--mutations" in argv
    base = os.path.basename(sys.argv[0])

    print("== 四张主图：出图 + D1–D8 全 0 ==")
    fig_results = {}
    for fig_name in ("HA", "FA", "VOTER", "NAND_HA"):
        res, out = render_figure(fig_name)
        if not res.get("ok"):
            check("%s 渲染 ok" % fig_name, False,
                  json.dumps(res.get("error") or "", ensure_ascii=False)[:110])
            continue
        check("%s 渲染 ok" % fig_name, True,
              "cell_cm=%.3f %dx%dpx" % (res["cell_cm"], res["width"], res["height"]))
        fig = __import__("digital_ink").load_figure(out)
        findings, extras = run_all_d(fig)
        fig_results[fig_name] = findings
        for cid in ("D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8"):
            hit = findings_of(findings, cid)
            check("%s %s=0" % (fig_name, cid), not hit,
                  "; ".join(f["note"] for f in hit)[:110] or "0")
        check("%s PNG≥900px" % fig_name, res["width"] >= 900,
              "%dpx" % res["width"])
        if fig_name == "FA":
            check("FA cell_cm≥0.85", res["cell_cm"] >= 0.85,
                  "%.3f（跨度 %.2f 格）" % (res["cell_cm"], extras["span_cells"]))
            check("FA 跨度≤8 格", extras["span_cells"] <= 8.0,
                  "%.2f" % extras["span_cells"])

    if not mut_only:
        # ---- B1 先红后绿：基线产物上 D1/D2/D4 必红 ----
        base_dir = os.environ.get("MECH_DIGITAL_BASELINE_DIR") or ""
        if base_dir and os.path.isdir(base_dir):
            baseline_png = os.path.join(base_dir, "HA.png")
            if os.path.isfile(baseline_png):
                fig = __import__("digital_ink").load_figure(baseline_png)
                findings, _x = run_all_d(fig)
                for cid in ("D1", "D2", "D4"):
                    check("B1 基线HA %s 红" % cid, len(findings_of(findings, cid)) > 0,
                          "; ".join(f["note"] for f in findings_of(findings, cid))[:110])
            else:
                check("B1 基线产物", False, "目录缺 HA.png：%s" % base_dir)
        else:
            print("SKIP B1 基线复验（未设 MECH_DIGITAL_BASELINE_DIR；"
                  "基线数字以 REPORT 第 0 节记录为准）")

    print("== 变异 4/4：真红且红在对应判据 ==")
    for mut_name, mut_fn, target, fig_name in MUTATIONS:
        state = {}

        def apply_fn(fn=mut_fn, st=state):
            st["undo"] = fn()

        def undo_fn(st=state):
            if st.get("undo"):
                st["undo"]()
                st["undo"] = None
        res, out = render_figure(fig_name, mutators=[(apply_fn, undo_fn)])
        if not res.get("ok"):
            check("%s 渲染" % mut_name, False,
                  json.dumps(res.get("error") or "", ensure_ascii=False)[:110])
            continue
        fig = __import__("digital_ink").load_figure(out)
        findings, _x = run_all_d(fig)
        tgt_hit = findings_of(findings, target)
        others = [f for f in findings if f["id"] != target]
        check("%s 红在 %s" % (mut_name, target), len(tgt_hit) > 0,
              "; ".join(f["note"] for f in tgt_hit)[:110])
        check("%s 仅 %s 红" % (mut_name, target), not others,
              "; ".join("%s:%s" % (f["id"], f["note"]) for f in others)[:110])

    print("\n%d checks, %d failures" % (CHECKS, len(FAILURES)))
    if FAILURES:
        for f in FAILURES:
            print("  FAIL: %s" % f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
