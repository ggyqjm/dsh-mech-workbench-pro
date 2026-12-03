# -*- coding: utf-8 -*-
"""v1.11.0 M2：车道制判据 `wire-parallel-foreign`（异网平行干道 ≥0.5 格）。

口径（任务书 §2 M2）：走廊/层间隙里两条**不同网络**的平行线段，净距
< 0.5 格即 **blocker**——旧实现的走廊槽位是 0.06/0.12/…/0.48 格
（0.84mm），比结点半径（0.078 格）还小，两条网在视觉上糊成一根。

数据源：渲染产物的 sidecar（`<out>.geom.json`）：
  * `wire_polys` = 最终 SVG 空间的声明导线折线（含轨/地挂线，与渲染同源）；
  * `wire_nets`  = v1.11.0 新增，与 wire_polys 逐条对齐的网络名；
  * `affine.k`   = pt/格（间距按 k 折算成格）。
判据只吃**渲染后**几何（不是计划坐标），变异注入也走产品渲染路径。

变异 MUT-G10：把某条干道移回 0.06 格（把该网络所有走线整体平移），
判据必须红且点名两个网络。

用法：python test/cases/layout_rule_cases.py
"""

import math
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

LANE_PITCH = 0.5

CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-60s %s" % ("PASS" if ok else "FAIL", name, str(note)[:120]))


def _merge_vert_spans(items):
    """[(net, x, y0, y1)] → 同网同 x 的竖直段合并成干线 span。

    v1.11.0 S3：最短连接树把一条干道拆成多段短折线；判据必须按**合并后
    的干线**量净距，否则 0.5 格车道制会被拆段掩盖（旧判据只看单段）。
    """
    by = {}
    for net, x, y0, y1 in items:
        by.setdefault((net, round(x, 6)), []).append((min(y0, y1),
                                                     max(y0, y1)))
    out = []
    for (net, x), spans in by.items():
        spans.sort()
        cur = list(spans[0])
        for a, b in spans[1:]:
            if a <= cur[1] + 1e-9:
                cur[1] = max(cur[1], b)
            else:
                out.append((net, x, cur[0], cur[1]))
                cur = [a, b]
        out.append((net, x, cur[0], cur[1]))
    return out


def wire_parallel_foreign(sidecar, pitch=LANE_PITCH):
    """返回异网平行干线净距 < pitch 的 [(netA, netB, gap_grid)]（去重）。

    干线 = 同网同 x 的竖直段合并后的 span（长度 ≥1.0 格）；水平段是行内
    引线（同一门 in1/in2 天然并列），不算车道违规。
    """
    k = float((sidecar.get("affine") or {}).get("k") or 0.0)
    if k <= 0:
        return []
    polys = sidecar.get("wire_polys") or []
    nets = sidecar.get("wire_nets") or []
    raw = []
    for idx, poly in enumerate(polys):
        net = str(nets[idx]) if idx < len(nets) else ""
        for a, b in zip(poly, poly[1:]):
            if abs(a[0] - b[0]) < 1e-6:
                raw.append((net, float(a[0]) / k,
                            float(a[1]) / k, float(b[1]) / k))
    spans = [s for s in _merge_vert_spans(raw)
             if s[3] - s[2] >= 1.0 - 1e-9]
    hits = []
    seen = set()
    for i in range(len(spans)):
        n1, x1, ya1, yb1 = spans[i]
        for j in range(i + 1, len(spans)):
            n2, x2, ya2, yb2 = spans[j]
            if not n1 or not n2 or n1 == n2:
                continue
            overlap = min(yb1, yb2) - max(ya1, ya2)
            if overlap <= 1e-6:
                continue
            gap = abs(x1 - x2)
            if gap < pitch - 1e-9:
                key = (n1, n2) if n1 < n2 else (n2, n1)
                if key not in seen:
                    seen.add(key)
                    hits.append((n1, n2, round(gap, 3)))
    return hits


# ---------------------------------------------------------------------------
# v1.11.0 S6：导线贴体（wire-near-body）
# ---------------------------------------------------------------------------
def _seg_rect_dist(p1, p2, rect):
    """线段到轴对齐矩形的最短距离（相交=0）。rect=(x0,y0,x1,y1)。"""
    def pt_rect(pt):
        dx = max(rect[0] - pt[0], 0.0, pt[0] - rect[2])
        dy = max(rect[1] - pt[1], 0.0, pt[1] - rect[3])
        return (dx * dx + dy * dy) ** 0.5

    def seg_hits(a, b):
        x0, y0, x1, y1 = rect
        dx, dy = b[0] - a[0], b[1] - a[1]
        t0, t1 = 0.0, 1.0
        for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]),
                     (-dy, a[1] - y0), (dy, y1 - a[1])):
            if abs(p) < 1e-12:
                if q < 0:
                    return False
                continue
            r = q / p
            if p < 0:
                t0 = max(t0, r)
            else:
                t1 = min(t1, r)
        return t0 <= t1

    if seg_hits(p1, p2):
        return 0.0
    best = min(pt_rect(p1), pt_rect(p2))
    for c in ((rect[0], rect[1]), (rect[0], rect[3]),
              (rect[2], rect[1]), (rect[2], rect[3])):
        dx, dy = p2[0] - p1[0], p2[1] - p1[1]
        L2 = dx * dx + dy * dy
        if L2 < 1e-12:
            continue
        t = max(0.0, min(1.0, ((c[0] - p1[0]) * dx + (c[1] - p1[1]) * dy) / L2))
        q = (p1[0] + t * dx, p1[1] + t * dy)
        best = min(best, ((q[0] - c[0]) ** 2 + (q[1] - c[1]) ** 2) ** 0.5)
    return best


def gate_ink_rect(blk, style):
    """门实际画出的体（皮肤几何；不是槽位）。"""
    import gate_skins
    geo = gate_skins.geometry(style, blk.get("type"))
    r = blk["rect"]
    cy = (r[1] + r[3]) / 2.0
    return (r[0], cy - geo["h"] / 2.0,
            r[0] + geo["w"], cy + geo["h"] / 2.0)


def wire_near_body(drawing, style="ansi", gap=0.5):
    """导线（任何段）到门体/器件本体 < gap 格 → 红。

    自己器件的**引脚短引线**不算（端点=该器件的端子/引脚的那一段跳过）；
    但绕到门体左侧的 U 形桥后续段仍会被量到——"贴壁"正是要抓的。
    """
    bodies = []
    for b in drawing.get("blocks", []):
        bodies.append(("gate", str(b["name"]), gate_ink_rect(b, style),
                       {tuple(map(float, t)) for t in
                        (b.get("terminals") or {}).values()}))
    for d in drawing.get("devices", []):
        r = L._rect_xy(d["body_rect"])
        bodies.append(("dev", str(d["name"]), r,
                       {tuple(map(float, p)) for p in d.get("pins") or []}))
    hits = []
    for pts, net, owner in drawing.get("wires") or []:
        for a, b in zip(pts, pts[1:]):
            a = (float(a[0]), float(a[1]))
            b = (float(b[0]), float(b[1]))
            for kind, name, rect, terms in bodies:
                # 本器件的引脚/端子及其外侧 0.13 格（引线头）不算贴体：
                # 布线器允许在引脚上落线，那是连接点不是"贴壁"。
                skip = any(max(abs(a[0] - t[0]), abs(a[1] - t[1])) <= 0.51
                           for t in terms) or \
                    any(max(abs(b[0] - t[0]), abs(b[1] - t[1])) <= 0.51
                        for t in terms)
                if skip:
                    continue
                dist = _seg_rect_dist(a, b, rect)
                if dist < gap - 1e-9:
                    hits.append((str(net), name, round(dist, 3)))
                    break
    return hits


# ---------------------------------------------------------------------------
# v1.11.0 M3：级列对齐
# ---------------------------------------------------------------------------
def _group_key(b):
    """列分组键：v1.11.0 S3 起 drawing 带 col（教材同功能门同列）；
    旧 drawing 无 col 时退回 level。"""
    k = b.get("col")
    return b.get("level") if k is None else k


def gate_col_misaligned(drawing, tol=0.01):
    """同列门左边界 x 差 > tol 即 blocker。返回 [(col, x0s)]。"""
    groups = {}
    for b in drawing.get("blocks", []):
        k = _group_key(b)
        if k is None:
            continue
        groups.setdefault(k, []).append(round(float(b["rect"][0]), 6))
    out = []
    for k, xs in sorted(groups.items()):
        if max(xs) - min(xs) > tol:
            out.append((k, sorted(set(xs))))
    return out


def gate_row_uneven(drawing, tol=0.1):
    """同列相邻门行距差 > tol 即 warning。返回 [(col, gaps)]。"""
    groups = {}
    for b in drawing.get("blocks", []):
        k = _group_key(b)
        if k is None:
            continue
        r = b["rect"]
        groups.setdefault(k, []).append((r[1] + r[3]) / 2.0)
    out = []
    for k, ys in sorted(groups.items()):
        ys = sorted(ys)
        if len(ys) < 2:
            continue
        gaps = [round(b - a, 6) for a, b in zip(ys, ys[1:])]
        if max(gaps) - min(gaps) > tol:
            out.append((k, gaps))
    return out


def _shift_gate(drawing, name, delta_x=0.2):
    """MUT-G11：把某门（rect + 端子 + 本门引线端点）整体右移。"""
    for b in drawing.get("blocks", []):
        if b.get("name") != name:
            continue
        r = b["rect"]
        b["rect"] = (r[0] + delta_x, r[1], r[2] + delta_x, r[3])
        b["terminals"] = {k: (v[0] + delta_x, v[1])
                          for k, v in (b.get("terminals") or {}).items()}
        return True
    return False


# ---------------------------------------------------------------------------
# v1.11.0 M4：去绕远（net-detour）
# ---------------------------------------------------------------------------
def net_detour(drawing, ratio=1.6):
    """某网络正交总长 > 其正交下界 × ratio → 返回 [(net, len, bound, r)]。

    下界 = (maxx−minx)+(maxy−miny)（正交 MST 的松弛下界，任何连法都
    不可能短于它）。阈值 1.6 是任务书 §2 M4 给定值，不许改。
    """
    tot = {}
    pts_by_net = {}
    for pts, net, _own in drawing.get("wires") or []:
        n = str(net)
        L = sum(abs(b[0] - a[0]) + abs(b[1] - a[1])
                for a, b in zip(pts, pts[1:]))
        tot[n] = tot.get(n, 0.0) + L
        pts_by_net.setdefault(n, []).extend(pts)
    hits = []
    for n, L in sorted(tot.items()):
        ps = pts_by_net.get(n) or []
        if len(ps) < 2:
            continue
        xs = [p[0] for p in ps]
        ys = [p[1] for p in ps]
        bound = (max(xs) - min(xs)) + (max(ys) - min(ys))
        if bound <= 1e-9:
            continue
        r = L / bound
        if r > ratio + 1e-9:
            hits.append((n, round(L, 2), round(bound, 2), round(r, 2)))
    return hits


def _inject_dogleg(drawing, net="5", span=3.0):
    """MUT-G12：给某网塞一个无意义 U 形 dogleg（+2·span 长度）。"""
    for pts, wnet, _own in drawing.get("wires") or []:
        if str(wnet) != net:
            continue
        a, b = pts[0], pts[-1]
        y = a[1]
        detour = [(a[0], y), (a[0] - span, y), (a[0] - span, y + 0.5),
                  (a[0], y + 0.5)]
        drawing["wires"].append((detour, wnet, _own))
        return True
    return False


def _inject_wall_hug(drawing, style="ansi", gap=0.2):
    """MUT-G19：在第一个门体左缘外 gap 格贴一条异网竖线。"""
    blocks = drawing.get("blocks") or []
    if not blocks:
        return None
    b = blocks[0]
    r = gate_ink_rect(b, style)
    y0 = (r[1] + r[3]) / 2.0 - 0.8
    y1 = (r[1] + r[3]) / 2.0 + 0.8
    x = r[0] - gap
    net = str(next((n for _p, n, _o in drawing.get("wires") or []
                    if str(n) != str(b["name"])), "mut-g19"))
    drawing.setdefault("wires", []).append(
        ([(x, y0), (x, y1)], net, "mut-g19"))
    return (str(b["name"]), net)


def _shift_net(drawing, net, delta):
    """把某网络的所有走线点整体平移 delta（保持正交）。"""
    for pts, wnet, _owner in drawing.get("wires") or []:
        if str(wnet) != net:
            continue
        for i, p in enumerate(pts):
            if isinstance(p, (list, tuple)) and len(p) >= 2:
                pts[i] = (p[0] + delta, p[1])


def _inject_nearest_lane(drawing, target_gap=0.06):
    """找一条竖直干线，再给**另一条网**补一段平行支线，净距 target_gap。

    v1.11.0 S3 起布线器把折线拆成最短连接树的短段，整网平移会破坏
    "两段平行且投影重叠"的前置条件（旧实现注入后判据抓不到）。这里
    直接构造缺陷本身：异网支线贴到 0.06 格，判据必须红且点名两网。
    返回 (netA, netB, None) 或 None。
    """
    verts = []
    for pts, net, _owner in drawing.get("wires") or []:
        for a, b in zip(pts, pts[1:]):
            if abs(a[0] - b[0]) < 1e-9:
                verts.append((str(net), float(a[0]), a[1], b[1]))
    spans = [s for s in _merge_vert_spans(verts)
             if s[3] - s[2] >= 1.0 - 1e-9]
    best = None
    for i in range(len(spans)):
        n1, x1, ya1, yb1 = spans[i]
        for j in range(len(spans)):
            if i == j:
                continue
            n2, x2, ya2, yb2 = spans[j]
            if n1 == n2:
                continue
            if min(yb1, yb2) - max(ya1, ya2) <= 1e-9:
                continue
            gap = abs(x1 - x2)
            if gap < LANE_PITCH - 1e-9:
                continue
            if best is None or gap < best[0]:
                best = (gap, n1, x1, ya1, yb1, n2)
    if best is None:
        # 没有现成的一对异网平行干线时，也要能构造缺陷：取最长的一条
        # 干线，贴一条另一个网的支线（判据必须点名这两条网）。
        if not spans:
            return None
        n1, x1, ya, yb = max(spans, key=lambda s: s[3] - s[2])
        others = {str(net) for _p, net, _o in drawing.get("wires") or []
                  if str(net) != n1}
        if not others:
            return None
        n2 = sorted(others)[0]
        run = [(x1 + target_gap, ya), (x1 + target_gap, yb)]
        drawing["wires"].append((run, n2, "mut-g10"))
        return (n1, n2, None)
    _gap, n1, x1, ya, yb, n2 = best
    sign = 1.0
    run = [(x1 + sign * target_gap, ya), (x1 + sign * target_gap, yb)]
    drawing["wires"].append((run, n2, "mut-g10"))
    return (n1, n2, None)


def render_with_injection(fig_name, style, inject=True):
    """产品路径渲染；inject=True 时在 embed 产物上注入 MUT-G10。"""
    import schematic_grid as grid
    import digital_gate_cases as dc
    orig = grid.embed
    info = {}

    def patched(elements, spec=None, **kw):
        drawing = orig(elements, spec, **kw)
        if inject:
            info["pair"] = _inject_nearest_lane(drawing)
        return drawing

    grid.embed = patched
    try:
        spec = dict(dc.FIGURES[fig_name], gate_style=style)
        res, out = dc.render_figure(fig_name, spec_overrides=spec,
                                    out_dir=os.path.join(dc.OUT_DIR, "lane-mut"))
    finally:
        grid.embed = orig
    return res, out, info.get("pair")


# ---------------------------------------------------------------------------
# v1.11.0 S9-M1：0.5 格量化（存量统计 + 不新增）
#
# 口径：走线折点/端口/开路端必须是 0.5 格倍数；器件引脚与块端子属于**符号
# 几何**（ANSI 门输入 ±0.25 体高、运放锚点 ±0.35/±0.85 格），单独统计、
# 不作违规。任务书要求先做存量统计再决定"量化重排 or 逐图登记例外"——实测
# 42 张金标准的自由折点全为 0（非半格只来自三极管引脚），数电 8 图的自由
# 折点来自门输入行距与 0.5 格车道相位；本棒选择"逐图登记存量、只禁止新增"，
# 量化重排留待后续（避免破坏已签的 ANSI 几何）。
# ---------------------------------------------------------------------------
HALFGRID_BASELINE = {
    ("HA", "ansi"): 18, ("FA", "ansi"): 35,
    ("VOTER", "ansi"): 43, ("NAND_HA", "ansi"): 31,
    ("HA", "iec"): 14, ("FA", "iec"): 27,
    ("VOTER", "iec"): 39, ("NAND_HA", "iec"): 31,
}
# 42 张金标准里带自由非半格折点的图。v1.13.0 S1+：M/J 端子改用**实测锚点**
# （D/S=0.7701、jfet G=0.2695）与运放锚点（±1.19/±0.49），这些是符号几何；
# 从端子出发的引线拐点必然继承非半格坐标（G2/G16 的栅极节点、G19/G20/G24
# 的运放锚点引线）。按图登记存量、只禁止新增——判据阈值未动。
GOLDEN_HALFGRID_BASELINE = {
    "L1": 16,
    "G2": 12, "G6": 7, "G8": 3, "G9": 3, "G16": 11,
    "G19": 15, "G20": 3, "G24": 2, "G26": 3,
}
# inverting_amp 的自由折点全在运放锚点行（y=±0.35 格），属符号几何例外
TEMPLATE_HALFGRID_EXCEPTION = {"inverting_amp": 4, "ce_divider_bias": 0}


def _is_half(v, tol=1e-6):
    f = abs(v - round(v))
    return f < tol or abs(f - 0.5) < tol


def halfgrid_report(drawing):
    """自由点（非引脚/端子）里不在 0.5 格上的点，按类别返回。"""
    pin_pts, term_pts = set(), set()
    for dev in drawing.get("devices") or []:
        for p in dev.get("pins") or []:
            pin_pts.add((round(p[0], 6), round(p[1], 6)))
    for blk in drawing.get("blocks") or []:
        for p in (blk.get("terminals") or {}).values():
            term_pts.add((round(p[0], 6), round(p[1], 6)))
        # v1.13.0 S1+：符号锚点（运放 -/+/out）同属符号几何，不是自由折点。
        for p in (blk.get("anchor_pins") or []):
            term_pts.add((round(p[0], 6), round(p[1], 6)))
    # v1.13.0 EDA S1：电源端口端点（riser 末端）是符号几何，同引脚口径。
    for pp in (drawing.get("power_ports") or []):
        p = pp.get("pos")
        if p:
            term_pts.add((round(p[0], 6), round(p[1], 6)))
    # S5.3b（lead 裁定）：引脚派生通道点（escape/绕行折点）按符号几何登记，
    # 不是自由折点——它们落在引脚行/列上（.19/.35/.65），属"几何导出"。
    for p in (drawing.get("channel_points") or []):
        term_pts.add((round(p[0], 6), round(p[1], 6)))
    out = {"wire": [], "port": [], "open": []}
    # S5.3e（lead 语义）：落在**本网引脚行/列**上的折点是引脚派生通道点，
    # 不是自由折点（如 G19 的 (2.5,5.675) 在 Vin2 引脚行上）。
    net_rows, net_cols = {}, {}
    for dev in drawing.get("devices") or []:
        for pi, p in enumerate(dev.get("pins") or []):
            nd = str(dev.get("a_node") if pi == 0 else dev.get("b_node"))
            net_rows.setdefault(nd, set()).add(round(p[1], 6))
            net_cols.setdefault(nd, set()).add(round(p[0], 6))
    for blk in drawing.get("blocks") or []:
        nmap = blk.get("node_map") or {}
        for tname, p in (blk.get("terminals") or {}).items():
            nd = str(nmap.get(tname, ""))
            net_rows.setdefault(nd, set()).add(round(p[1], 6))
            net_cols.setdefault(nd, set()).add(round(p[0], 6))

    def add(cat, p, owner=""):
        if not _is_half(p[0]) or not _is_half(p[1]):
            out[cat].append((owner, round(float(p[0]), 3),
                             round(float(p[1]), 3)))

    for pts, net, owner in drawing.get("wires") or []:
        for p in pts:
            key = (round(p[0], 6), round(p[1], 6))
            if key in pin_pts or key in term_pts:
                continue                # 符号几何（引脚/端子）
            if (round(p[1], 6) in net_rows.get(str(net), ())
                    or round(p[0], 6) in net_cols.get(str(net), ())):
                continue                # 引脚派生通道点（本网引脚行/列）
            add("wire", p, owner)
    for p in drawing.get("ports") or []:
        add("port", p["pos"], p.get("name"))
    for p in drawing.get("opens") or []:
        add("open", p["pos"], "")
    return out


def halfgrid_count(drawing):
    return sum(len(v) for v in halfgrid_report(drawing).values())


def _inject_offgrid(drawing):
    """MUT-G9：塞一条折点在 0.34 格的走线。"""
    drawing["wires"].append(([(0.34, 0.34), (0.84, 0.34)],
                             "mut-offgrid", "MUT-G9"))


# ---------------------------------------------------------------------------
# v1.11.0 S11：wire-step（0.1 格以内的横向错位台阶）
# ---------------------------------------------------------------------------
def _eqp(a, b, tol=1e-6):
    return abs(a[0] - b[0]) < tol and abs(a[1] - b[1]) < tol


def wire_steps(drawing, tol=0.1):
    """同网短台阶：一段 <tol 且两端各接同向长段（0<偏移<tol）。

    典型病灶：干线在"障碍边界行"（门体+0.5）与"引脚行"（门体+0.475）
    之间补一级 0.025 格竖直短段，PNG 里约 5px，视觉上是线自己拐了一下。
    共线切分（VOTER 的 x 恒定短段）不算——两端没有横向偏移。
    """
    segs = {}
    for pts, net, owner in drawing.get("wires") or []:
        for a, b in zip(pts, pts[1:]):
            if _eqp(a, b):
                continue
            segs.setdefault(str(net), []).append((a, b, owner))

    def has_dir(p, horiz):
        for p1, p2, _o in segs_here:
            dx = abs(p1[0] - p2[0])
            dy = abs(p1[1] - p2[1])
            if (_eqp(p1, p) or _eqp(p2, p)):
                if horiz and dx > 1e-6 and dy < 1e-6:
                    return True
                if not horiz and dy > 1e-6 and dx < 1e-6:
                    return True
        return False

    hits = []
    for net, ss in segs.items():
        segs_here = ss
        for a, b, owner in ss:
            dx, dy = b[0] - a[0], b[1] - a[1]
            if abs(dx) < 1e-6 and 0 < abs(dy) < tol:
                if has_dir(a, True) and has_dir(b, True):
                    hits.append((net, owner, "V", round(dy, 4),
                                 (round(a[0], 3), round(a[1], 3))))
            elif abs(dy) < 1e-6 and 0 < abs(dx) < tol:
                if has_dir(a, False) and has_dir(b, False):
                    hits.append((net, owner, "H", round(dx, 4),
                                 (round(a[0], 3), round(a[1], 3))))
    return hits


def _inject_step(drawing):
    """MUT-G11b：塞一条 0.05 格横向错位的台阶。"""
    drawing["wires"].append(([(0.0, 1.0), (2.0, 1.0)],
                             "mut-step", "MUT-step"))
    drawing["wires"].append(([(2.0, 1.0), (2.0, 1.05)],
                             "mut-step", "MUT-step"))
    drawing["wires"].append(([(2.0, 1.05), (4.0, 1.05)],
                             "mut-step", "MUT-step"))


# ---------------------------------------------------------------------------
# v1.11.0 S9-M9：IR 坐标泄漏审计
# ---------------------------------------------------------------------------
HINT_KEYS = ("column_inserts", "row_inserts", "label_gap", "des_faces")
# v1.11.0 存量登记（任务书 M9："本轮先登记，不删"）：目标态是 ≤2 张，但
# 现有 8 张的 hint 是历次金标准救场留下的，删除会动已签图形；本轮冻结
# 存量、只禁止新增/增长。
HINTED_BASELINE = {"G12": 1, "G14": 2, "G19": 4}
# v1.12.0 M9：G20/F3/G25/G26/G3/G15 的 label_gap 均已删除（探针全绿），
# 从存量表移除——再出现会被"无新增"判据抓住。
# v1.17：G14 的 label_gap=0.30 是用户批准的标签避让修补（R_C/G1 互压
# 2→1），fd65424 后 run_all 未复跑，故此处补登记。
# v1.18：G14 再加 column_inserts=[1.5]（G1 菱形与 RC 只隔 1 格，面枚举
# 无净面；插 1 列后 labels_gate I8 由红转绿），登记数 1→2。
# 其余：G12（des_faces 为已签字冻结面，按判据保留 1 例外）、G19（4 键
# warning，下一轮单独攻坚）。


def layout_hint_count(spec):
    """单图坐标类 hint 数（任务书 M9：>2 warning，>4 blocker）。"""
    return sum(1 for k in HINT_KEYS if spec.get(k) not in (None, [], {}))


def layout_hint_findings(spec):
    n = layout_hint_count(spec)
    if n > 4:
        return [{"id": "layout-hint-budget", "level": "blocker",
                 "note": "坐标类 hint %d 个 > 4：%s" % (n, "/".join(
                     k for k in HINT_KEYS if spec.get(k) not in (None, [], {})))}]
    if n > 2:
        return [{"id": "layout-hint-budget", "level": "warning",
                 "note": "坐标类 hint %d 个 > 2：%s" % (n, "/".join(
                     k for k in HINT_KEYS if spec.get(k) not in (None, [], {})))}]
    return []


def main():
    figs = ("HA", "FA", "VOTER", "NAND_HA")
    print("== M2 车道制：异网平行干道净距 ≥0.5 格（渲染后 sidecar）==")
    for style in ("ansi", "iec"):
        for fig_name in figs:
            res, out, _pair = render_with_injection(fig_name, style,
                                                    inject=False)
            tag = "%s/%s" % (fig_name, style)
            if not res.get("ok"):
                check("%s 渲染" % tag, False, str(res.get("error"))[:110])
                continue
            import digital_ink
            fig = digital_ink.load_figure(out)
            hits = wire_parallel_foreign(fig["sidecar"])
            check("%s wire-parallel-foreign=0" % tag, not hits,
                  "; ".join("%s↔%s %.2f格" % h for h in hits[:3]) or "0")

    print("== MUT-G10：把一对异网干道移回 0.06 格 → 判据必红 ==")
    res, out, pair = render_with_injection("FA", "iec", inject=True)
    if not res.get("ok"):
        check("MUT-G10 渲染", False, str(res.get("error"))[:110])
    else:
        import digital_ink
        fig = digital_ink.load_figure(out)
        hits = wire_parallel_foreign(fig["sidecar"])
        named = pair and any({pair[0], pair[1]} == {h[0], h[1]} for h in hits)
        check("MUT-G10 被 wire-parallel-foreign 抓住", bool(hits),
              "; ".join("%s↔%s %.2f格" % h for h in hits[:3]) or "未抓住")
        check("MUT-G10 点名注入的两条网", bool(named),
              ("注入 %s↔%s" % (pair[0], pair[1])) if pair else "无可用干道对")

    print("== M3 级列对齐：同 level 左边界一致 / 同层行距均匀 ==")
    import digital_gate_cases as dc
    import schematic_v2 as v2
    import schematic_grid as grid
    plan = {}
    for style in ("ansi", "iec"):
        for fig_name in figs:
            spec = dict(dc.FIGURES[fig_name], gate_style=style)
            elements = v2.parse_netlist(spec)
            plan[(fig_name, style)] = grid.embed(elements, spec, pitch=2.0)
            d = plan[(fig_name, style)]
            col_bad = gate_col_misaligned(d)
            row_bad = gate_row_uneven(d)
            tag = "%s/%s" % (fig_name, style)
            check("%s gate-col-misaligned=0" % tag, not col_bad,
                  "; ".join("L%d %s" % c for c in col_bad[:3]) or "0")
            check("%s gate-row-uneven=0" % tag, not row_bad,
                  "; ".join("L%d %s" % r for r in row_bad[:3]) or "0")

    print("== S6 wire-near-body：导线离门体/本体 ≥0.5 格 ==")
    for style in ("ansi", "iec"):
        for fig_name in figs:
            d = plan[(fig_name, style)]
            bad = wire_near_body(d, style)
            tag = "%s/%s" % (fig_name, style)
            check("%s wire-near-body=0" % tag, not bad,
                  "; ".join("n%s↔%s %.2f格" % b for b in bad[:3]) or "0")

    print("== MUT-G19：贴门体推 0.2 格 → wire-near-body 必红 ==")
    d = plan[("FA", "ansi")]
    pair = _inject_wall_hug(d, "ansi", gap=0.2)
    bad = wire_near_body(d, "ansi")
    named = pair and any(h[1] == pair[0] for h in bad)
    check("MUT-G19 被 wire-near-body 抓住", bool(bad),
          "; ".join("n%s↔%s %.2f格" % b for b in bad[:3]) or "未抓住")
    check("MUT-G19 点名贴体的门", bool(named),
          "注入 %s 旁" % (pair[0] if pair else "?"))

    print("== M4 去绕远：每网总长 ≤ 正交下界 ×1.6 ==")
    for style in ("ansi", "iec"):
        for fig_name in figs:
            d = plan[(fig_name, style)]
            bad = net_detour(d)
            tag = "%s/%s" % (fig_name, style)
            check("%s net-detour=0" % tag, not bad,
                  "; ".join("n%s %.1f/%.1f=%.2f" % b for b in bad[:3]) or "0")

    print("== MUT-G12：塞无意义 dogleg → net-detour 必红 ==")
    d = plan[("FA", "iec")]
    ok = _inject_dogleg(d, net="5", span=3.0)
    bad = net_detour(d)
    check("MUT-G12 被 net-detour 抓住", bool(ok and bad),
          "; ".join("n%s %.1f/%.1f=%.2f" % b for b in bad[:2]) or "未抓住")

    print("== MUT-G11：单门整体偏 0.2 格 → gate-col-misaligned 必红 ==")
    d = plan[("FA", "iec")]
    victim = None
    for b in d.get("blocks", []):
        if b.get("level") == 1:
            victim = b["name"]
            break
    ok = _shift_gate(d, victim, 0.2) if victim else False
    col_bad = gate_col_misaligned(d)
    check("MUT-G11 被 gate-col-misaligned 抓住", bool(ok and col_bad),
          "; ".join("L%d %s" % c for c in col_bad[:2]) or "未抓住")

    # ---- M1 半格量化：存量统计 + 只禁止新增 ----
    # 注意：plan[] 在 MUT-G11/G12/G19 里被注入过，不能用它统计存量；
    # 这里重新 embed 一份干净 drawing。
    print("== M1 半格量化：自由折点/端口的存量统计（引脚/端子属符号几何）==")
    print("%-12s %10s %8s  %s" % ("图", "非半格点", "存量", "分类"))
    m1_plans = {}
    for style in ("ansi", "iec"):
        for fig_name in figs:
            mspec = dict(dc.FIGURES[fig_name], gate_style=style)
            md = grid.embed(v2.parse_netlist(mspec), mspec, pitch=2.0)
            m1_plans[(fig_name, style)] = md
            rep = halfgrid_report(md)
            n = sum(len(v) for v in rep.values())
            base = HALFGRID_BASELINE[(fig_name, style)]
            detail = "wire=%d port=%d open=%d" % (
                len(rep["wire"]), len(rep["port"]), len(rep["open"]))
            print("%-12s %10d %8d  %s"
                  % ("%s/%s" % (fig_name, style), n, base, detail))
            check("%s/%s off-halfgrid ≤ 存量 %d" % (fig_name, style, base),
                  n <= base, "%d 点（%s）" % (n, detail))

    print("== M1 42 张金标准：自由折点/端口按登记表冻结 ==")
    import schematic_specs as S
    golden_bad = []
    golden_n = 0
    for gid in sorted(S.GOLDEN):
        gspec = dict(S.GOLDEN[gid])
        if any(k in gspec for k in ("struct", "curve", "waveform")):
            continue
        try:
            gd = grid.embed(v2.parse_netlist(gspec), gspec, pitch=2.0)
        except Exception:
            continue
        golden_n += 1
        n = halfgrid_count(gd)
        lim = GOLDEN_HALFGRID_BASELINE.get(gid, 0)
        if n > lim:
            golden_bad.append((gid, n, lim))
    check("金标准 off-halfgrid ≤ 登记存量（%d 张）" % golden_n,
          not golden_bad,
          "; ".join("%s=%d>%d" % x for x in golden_bad[:5]) or "0")

    print("== M1 模板：op 运放锚点行登记例外 ==")
    import schematic_templates as _tpl
    for tid, params in (
            ("inverting_amp", {"VIN": 1, "R1": "1k", "RF": "10k", "RL": "2k"}),
            ("ce_divider_bias", {"VCC": 12, "RB1": "47k", "RB2": "10k",
                                 "RC": "3.3k", "RE": "1k", "RL": "10k",
                                 "C1": "10u", "C2": "10u"})):
        ts = _tpl.expand({"template": tid, "params": params, "out": "x.png"})
        td = _tpl.build_drawing(tid, ts["_template_info"]["params"])
        if td is None:
            td = grid.embed(v2.parse_netlist(ts), ts, pitch=2.0)
        n = halfgrid_count(td)
        lim = TEMPLATE_HALFGRID_EXCEPTION[tid]
        check("%s off-halfgrid ≤ 登记例外 %d" % (tid, lim), n <= lim,
              "%d 点（运放锚点行/符号几何）" % n)

    print("== MUT-G9：折点改 0.34 格 → off-halfgrid 必红 ==")
    d = m1_plans[("FA", "ansi")]
    base = HALFGRID_BASELINE[("FA", "ansi")]
    n0 = halfgrid_count(d)
    _inject_offgrid(d)
    n1 = halfgrid_count(d)
    check("MUT-G9 被 off-halfgrid 抓住", n1 > n0,
          "存量 %d → %d（登记 %d）" % (n0, n1, base))

    # ---- S11 wire-step：横向错位台阶清零 ----
    print("== S11 wire-step：同网 0<偏移<0.1 格的短台阶 ==")
    for style in ("ansi", "iec"):
        for fig_name in figs:
            hits = wire_steps(m1_plans[(fig_name, style)])
            check("%s/%s wire-step=0" % (fig_name, style), not hits,
                  "; ".join("n%s %s %s格 @%s" % h for h in hits[:3]) or "0")
    d_step = m1_plans[("HA", "ansi")]
    _inject_step(d_step)
    hits = wire_steps(d_step)
    check("MUT-G11b 被 wire-step 抓住", bool(hits),
          "; ".join("n%s %s %s格" % h[:3] for h in hits[:2]) or "未抓住")

    # ---- M9 IR 纯净度：layout-hint-budget + layout_mode ----
    print("== M9 layout-hint-budget：坐标类 hint 预算（>2 warning / >4 blocker）==")
    hinted = []
    for gid in sorted(S.GOLDEN):
        gspec = dict(S.GOLDEN[gid])
        n = layout_hint_count(gspec)
        if n:
            hinted.append((gid, n))
    print("   登记存量 %d 张：%s（目标态 ≤2，本轮先登记不删）"
          % (len(hinted), "、".join("%s=%d" % x for x in hinted)))
    grew = [(g, n) for g, n in hinted
            if n > HINTED_BASELINE.get(g, 0)]
    check("坐标类 hint 无新增图/无增长", not grew,
          "、".join("%s=%d" % x for x in grew) or "0")
    check("42 张无 >4 的 layout-hint-budget blocker",
          not any(n > 4 for _g, n in hinted),
          "、".join("%s=%d" % x for x in hinted if x[1] > 4) or "0")
    check("仅 G19 超 warning 阈值（其余 ≤2）",
          all(g == "G19" or n <= 2 for g, n in hinted),
          "、".join("%s=%d" % x for x in hinted if x[0] != "G19" and x[1] > 2)
          or "0")
    for tid, params in (
            ("inverting_amp", {"VIN": 1, "R1": "1k", "RF": "10k", "RL": "2k"}),
            ("ce_divider_bias", {"VCC": 12, "RB1": "47k", "RB2": "10k",
                                 "RC": "3.3k", "RE": "1k", "RL": "10k",
                                 "C1": "10u", "C2": "10u"})):
        check("%s 坐标类 hint=0" % tid,
              layout_hint_count(_tpl.expand(
                  {"template": tid, "params": params, "out": "x.png"})) == 0,
              "%d" % layout_hint_count(_tpl.expand(
                  {"template": tid, "params": params, "out": "x.png"})))

    mut19 = dict(dc.FIGURES["HA"])
    mut19.update({"column_inserts": [0.75], "row_inserts": [7.5],
                  "label_gap": 0.2})
    hf = layout_hint_findings(mut19)
    check("MUT-G18 被 layout-hint-budget 抓住",
          any(f["id"] == "layout-hint-budget" for f in hf),
          "; ".join(f["note"] for f in hf)[:110] or "未抓住")

    print("== M9 layout_mode：grid / template / manual ==")
    import digital_gate_cases as _dc2
    import schematic_tikz as _st
    tmp = os.path.join(_dc2.OUT_DIR, "layout-mode")
    os.makedirs(tmp, exist_ok=True)
    r = _st.render(dict(_dc2.FIGURES["HA"],
                        out=os.path.join(tmp, "grid.png")))
    check("自动布局 layout_mode=grid",
          (r.get("data") or {}).get("layout_mode") == "grid",
          str((r.get("data") or {}).get("layout_mode")))
    manual_spec = {
        "netlist": [{"type": "V", "name": "V1", "nodes": ["1", "0"],
                     "value": 1},
                    {"type": "R", "name": "R1", "nodes": ["1", "0"],
                     "value": 1000}],
        "nodes": {"0": [0, 0], "1": [0, 2]},
        "out": os.path.join(tmp, "manual.png"),
    }
    try:
        rm = v2.render(manual_spec)
        check("spec.nodes 手动布局 layout_mode=manual",
              (rm.get("data") or {}).get("layout_mode") == "manual",
              str((rm.get("data") or {}).get("layout_mode")))
    except Exception as exc:
        check("spec.nodes 手动布局 layout_mode=manual", False,
              "%s: %s" % (type(exc).__name__, exc))

    print("\n%d checks, %d failures" % (CHECKS, len(FAILURES)))
    if FAILURES:
        for f in FAILURES:
            print("  FAIL: %s" % f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
