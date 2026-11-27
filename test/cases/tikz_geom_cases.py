# -*- coding: utf-8 -*-
r"""B21-5：几何可读性门（A4）——把"34/34 oracle 绿"变成可信数字。

五条机判（容差写死，进单测；不许放宽）：
  1. diagonal-wire  : 导线段斜率既非 0 也非无穷 → 红（IC 斜线正是它抓的）。
  2. label-on-border: 标签盒与任一矩形本体边线相交 → 红。
  3. wire-through-body: 导线段穿过本体矩形内部（非端点触碰）→ 红。
  4. label-label-overlap: 任意两标签盒真叠字（横纵交叠均 ≥2px）→ 红。
  5. block-text-overlap : 第 4 条发生在矩形块内（型号与脚名挤成一团）→ 红。

导线段一律来自最终 SVG 墨迹（不再解析 tex 的 \draw 数字坐标），否则锚点式
导线（\draw (x,y) -- (M1.B)）会漏检。器件字形（电阻框、二极管三角、BJT 弧）
落在本体 bbox 内的笔画按 oracle 口径剔除——它们是符号笔画不是走线。

出口：34 张 × 5 条全 0，且四条变异（数字斜线 / 框上标签 / 锚点式斜线 /
块内叠字）必红。
"""
import json
import math
import os
import re
import sys

if sys.stdout is not None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import schematic_specs as specs  # noqa: E402
import schematic_oracle as oracle  # noqa: E402
import schematic_symbols as syms  # noqa: E402  (v1.13.0 S1：字形引脚真源)
import tikz_cases as tc  # noqa: E402
import tikz_emit  # noqa: E402  (v1.7.8 A1/A4：parse_labels 读 B20L 计划标签)
import schematic_ink_audit as _ink  # noqa: E402  (S9：运放极性判据)

PT_PER_CM = tc.PT_PER_CM

# 容差（写死，进单测；不许放宽）
SLOPE_TOL = 1e-6
BORDER_BAND = 0.4          # px：标签盒与本体描边重叠才算压线（≈ 半线宽；
                           # circuitikz 自动摆放的 l=/a= 标签距边 ≥0.5px，不抓）
INTERIOR_EPS = 0.6         # px：线段内部点落入本体（含边带）算穿体

ALL_IDS = ["G%d" % i for i in range(1, 27)] + \
          ["L%d" % i for i in range(1, 7)] + \
          ["F%d" % i for i in range(1, 4)] + \
          ["S%d" % i for i in range(1, 5)] + \
          ["C%d" % i for i in range(1, 4)]


def _body_rects(sidecar):
    """sidecar 的本体矩形集合（SVG px，[x,y,w,h]）。"""
    rects = []
    for b in sidecar.get("bodies") or []:
        r = b["rect"] if isinstance(b, dict) else b
        rects.append(r)
    rects.extend(sidecar.get("block_rects") or [])
    return rects


def _seg_inside_rect(seg, rect, pad=0.0):
    x0, y0, w, h = rect
    x0 -= pad; y0 -= pad; w += 2 * pad; h += 2 * pad
    p1, p2 = seg["p1"], seg["p2"]
    return (x0 <= p1[0] <= x0 + w and y0 <= p1[1] <= y0 + h and
            x0 <= p2[0] <= x0 + w and y0 <= p2[1] <= y0 + h)


def _device_glyph_rects(sidecar):
    """二端/多端器件的符号区（引脚 bbox 外扩 0.5 格）。

    engine 给的 body_rect 对二极管只是个薄核（宽 0.35cm），盖不住
    circuitikz 画的三角填充（斜边）；受控源菱形同理。按"两脚 bbox 外扩
    0.5 格"框住整个符号，供斜线判据排除符号笔画。真实走线跨多格，不会
    整段落进这个区，故不影响抓病态斜线。
    """
    cell = sidecar.get("scale_x") or 1.0
    margin = 0.5 * cell
    groups = {}
    for p in sidecar.get("pins") or []:
        key = p.get("name")
        groups.setdefault(key, []).append((p["x"], p["y"]))
    out = []
    for pts in groups.values():
        if len(pts) < 2:
            continue
        xs = [q[0] for q in pts]
        ys = [q[1] for q in pts]
        out.append([min(xs) - margin, min(ys) - margin,
                    max(xs) - min(xs) + 2 * margin,
                    max(ys) - min(ys) + 2 * margin])
    return out


def _pt_on_poly(pt, poly, tol):
    """点到折线的最短距离 ≤ tol（build_sidecar._on_poly 同口径）。"""
    for a, b in zip(poly, poly[1:]):
        ax, ay = a
        bx, by = b
        dx, dy = bx - ax, by - ay
        seg_len = math.hypot(dx, dy)
        if seg_len < 1e-9:
            dist = math.hypot(pt[0] - ax, pt[1] - ay)
        else:
            t = ((pt[0] - ax) * dx + (pt[1] - ay) * dy) / (seg_len * seg_len)
            t = max(0.0, min(1.0, t))
            dist = math.hypot(pt[0] - (ax + t * dx), pt[1] - (ay + t * dy))
        if dist <= tol:
            return True
    return False


def _seg_on_declared_wire(seg, sidecar):
    """段两端都落在声明导线/轨折线上 → 真导线墨迹（v1.7.4）。

    sidecar.wire_polys（tools/tikz_sidecar.build_sidecar 下发）= 声明导线
    + 轨 + 地挂线的 SVG px 折线。符号笔画（R 锯齿/BJT 弧/opamp 三角边）
    不落在任何声明折线上，不会被误救。仿射残差 ±0.5~0.9px 内视为重合。
    """
    polys = sidecar.get("wire_polys") or []
    if not polys:
        return False
    tol = max(0.5, 0.02 * (sidecar.get("scale_x") or 1.0))
    for poly in polys:
        if (_pt_on_poly(seg["p1"], poly, tol)
                and _pt_on_poly(seg["p2"], poly, tol)):
            return True
    return False


def _wire_segments(svg_data, sidecar, mode="diag"):
    r"""B21-5 修补：斜线判据改吃最终 SVG 墨迹。

    旧口径只解析 tex 的数字坐标 \draw，锚点式导线（\draw (x,y) -- (M1.B)）
    一条都进不来（G2 两条长斜线因此假绿）。现直接用 SVG 墨迹段：
      - 排除完全落在器件本体/块字形矩形内的段（电阻锯齿、BJT 圆弧是符号笔画）；
      - 排除完全落在二端器件符号区（引脚 bbox 外扩 0.5 格）的段
        （二极管三角、受控源菱形的斜边是符号笔画，不是走线）；
      - 排除长度 < 0.3 格（cell = scale_x px）的短段（接地符号等小笔画）。
    与 tex 怎么写无关，锚点式斜线照样被抓。

    v1.7.1 A 拆双模式（退回单③）：
      mode="diag"（默认，喂 check_diagonal / wire-through-body）——原版
        口径原样保留（上轮 34/34 已验收）；
      mode="ink"（喂 label-on-wire）——符号笔画排除加段长上限 0.6 格：
        符号笔画天然短（R 锯齿斜段/BJT 圆弧离散段 <0.6 格），而"节点→
        引脚"延伸走线跨格（G1 基极线 2 格）——旧口径"整段落矩形即排除"
        无长度上限，基极走线被 BJT 字形区吞掉，Q₁ 压线假绿。
    """
    rects = _body_rects(sidecar) + _device_glyph_rects(sidecar)
    cell = sidecar.get("scale_x") or 1.0
    pad = 0.03 * cell
    min_len = 0.3 * cell
    out = []
    for seg in svg_data["segments"]:
        dx = seg["p2"][0] - seg["p1"][0]
        dy = seg["p2"][1] - seg["p1"][1]
        seg_len = math.hypot(dx, dy)
        if seg_len < min_len:
            continue
        # ink 模式再排除斜墨迹：引擎网格只出轴向走线（菱形桥臂斜线由
        # mode="diag" 口径管），SVG 里的斜段只能是符号笔画——open 端子
        # 斜杠、运放三角斜边（G8/G9/G19/G20/G24/G26 的 '−' 骑斜杠假红）。
        if mode == "ink" and abs(dx) > 1e-3 and abs(dy) > 1e-3:
            continue
        inside = any(_seg_inside_rect(seg, r, pad=pad) for r in rects)
        # v1.7.4：声明导线救援取代"段长上限"例外——两端都落在声明导线/
        # 轨折线上的段是真导线墨迹（G20 的 10kΩ 压字引线 len=0.5 格正落
        # 在旧剔除窗里）；glyph 盒内的其余段一律按符号笔画剔除——
        # 旧口径"len ≥ 0.6 格即保留"会漏放长符号笔画（运放三角左边缘
        # 1.4 格、块矩形边框 ~1 格，G19/F3 实测泄漏）。轨口径与渲染端
        # rail_runs 同源，符号笔画不落在任何声明折线上、不会误救。
        on_wire = _seg_on_declared_wire(seg, sidecar)
        if inside and not on_wire:
            continue
        out.append(seg)
    return out


def check_diagonal(segments):
    """返回非正交导线段（seg dict 列表）。"""
    bad = []
    for seg in segments:
        dx = abs(seg["p2"][0] - seg["p1"][0])
        dy = abs(seg["p2"][1] - seg["p1"][1])
        if dx > SLOPE_TOL and dy > SLOPE_TOL:
            bad.append(seg)
    return bad


# ---------------------------------------------------------------------------
# v1.13.0 S1：能力 A —— 端子 = 字形引脚（两条机判；容差 1e-6 格，不许放宽）
# ---------------------------------------------------------------------------
LEAD_EPS = 1e-6
# 走"字形引脚"契约的块类型（S1 范围：三端管）。
# 运放/门/IC 的端子在矩形槽位上，不在本期改（运放属 U 族能力）。
GLYPH_TERMINAL_TYPES = ("Q", "M", "J")


def _glyph_pin_map(blk):
    """块 → {引脚名: 引擎坐标}；非字形块返回 None。

    字形引脚一律现查 `schematic_symbols.glyph_pins(kind)`（注册表 + M/J
    实测锚点是唯一真源），再按块的字形中心 + flip 落到引擎坐标——与渲染器
    的落墨位置同口径（中心取布局记录 glyph_center，缺省退回块框中心）。
    """
    if blk.get("type") not in GLYPH_TERMINAL_TYPES \
            and blk.get("kind") not in syms.GLYPH_BLOCK_KINDS:
        return None
    rect = blk["rect"]
    cx, cy = blk.get("glyph_center") or ((rect[0] + rect[2]) / 2.0,
                                         (rect[1] + rect[3]) / 2.0)
    flip = bool(blk.get("flip"))
    out = {}
    for name, dx, dy in syms.glyph_pins(blk["kind"], blk.get("params")):
        out[name] = (cx + dx, cy + dy if flip else cy - dy)
    return out


def check_terminal_pin_coincident(drawing):
    """端子名必须能对上同名字形引脚，且坐标完全相等（误差 ≤ 1e-6 格）。"""
    bad = []
    for blk in drawing.get("blocks") or []:
        gpm = _glyph_pin_map(blk)
        if gpm is None:
            continue
        for tname, tpos in (blk.get("terminals") or {}).items():
            g = gpm.get(tname)
            if g is None:
                bad.append({"designator": blk["name"], "pin": tname,
                            "term": [tpos[0], tpos[1]], "glyph": None,
                            "detail": "字形无同名引脚（端子名与 SymbolSpec.pins 不一致）"})
                continue
            if (abs(tpos[0] - g[0]) > LEAD_EPS
                    or abs(tpos[1] - g[1]) > LEAD_EPS):
                bad.append({"designator": blk["name"], "pin": tname,
                            "term": [tpos[0], tpos[1]], "glyph": [g[0], g[1]],
                            "detail": "端子坐标 != 同名字形引脚坐标（差 %.3f, %.3f 格）"
                                      % (tpos[0] - g[0], tpos[1] - g[1])})
    return bad


def check_lead_orthogonal(drawing):
    """端子→字形引脚连接段必须轴向（dx==0 或 dy==0）；45° 即红并点名位号。"""
    bad = []
    for blk in drawing.get("blocks") or []:
        gpm = _glyph_pin_map(blk)
        if gpm is None:
            continue
        for tname, tpos in (blk.get("terminals") or {}).items():
            g = gpm.get(tname)
            if g is None:
                continue
            dx = tpos[0] - g[0]
            dy = tpos[1] - g[1]
            if abs(dx) > LEAD_EPS and abs(dy) > LEAD_EPS:
                bad.append({"designator": blk["name"], "pin": tname,
                            "from": [tpos[0], tpos[1]], "to": [g[0], g[1]],
                            "detail": "端子→引脚段斜穿（Δ=(%.3f, %.3f) 格）" % (dx, dy)})
    return bad


# ---------------------------------------------------------------------------
# v1.13.0 S1+（能力 A 返工）：glyph-ink-lead —— 量**最终墨迹**，不量计划坐标。
# 旧两条机判（lead-orthogonal / terminal-pin-coincident）只看"端子↔计划引脚"，
# 渲染器在 tikz_emit 里另发数值停点时两者都看不见（G2/G6/G16 的斜引线
# 不是声明导线，也不在 symbols.pins 口径里）。本判据直接吃 SVG 墨迹：
#   1) 字形外圈（半径 0.5 格）之外的引线笔迹必须轴对齐；
#   2) 引线不得与字形自带笔画交叉，也不得穿入字形内部；
# 阈值写死，不许放宽；MUT-A3（锚点表 D 取负）必须让此判据红。
# ---------------------------------------------------------------------------
GLYPH_INK_TYPES = GLYPH_TERMINAL_TYPES
GLYPH_INK_PAD = 0.3      # 字形包络（r=0.5）外扩（格）
GLYPH_INK_R = 0.5        # 国标外圆半径（格）


def _proper_cross(s1, s2, eps=1e-6):
    """两线段真交叉（交点严格落在两条段内部；共用端点/相切不算）。"""
    def cr(o, a, b):
        return ((a[0] - o[0]) * (b[1] - o[1])
                - (a[1] - o[1]) * (b[0] - o[0]))
    p1, p2 = s1["p1"], s1["p2"]
    q1, q2 = s2["p1"], s2["p2"]
    d1, d2 = cr(q1, q2, p1), cr(q1, q2, p2)
    d3, d4 = cr(p1, p2, q1), cr(p1, p2, q2)
    return ((d1 > eps and d2 < -eps) or (d1 < -eps and d2 > eps)) and \
           ((d3 > eps and d4 < -eps) or (d3 < -eps and d4 > eps))


def check_glyph_ink_lead(svg_data, sidecar, drawing):
    """字形窗口内的**墨迹**引线必须轴向且不穿字形（返回违例列表）。"""
    aff = _affine_of(sidecar)
    cell = sidecar.get("scale_x") or 1.0
    tol = max(0.5, 0.01 * cell)
    half = GLYPH_INK_R + GLYPH_INK_PAD
    bad = []
    for blk in drawing.get("blocks") or []:
        if blk.get("type") not in GLYPH_INK_TYPES:
            continue
        rect = blk["rect"]
        cx, cy = blk.get("glyph_center") or ((rect[0] + rect[2]) / 2.0,
                                             (rect[1] + rect[3]) / 2.0)
        cc = _engine_pt_to_svg((cx, cy), aff)
        win = _engine_rect_to_svg((cx - half, cy - half, cx + half, cy + half), aff)
        glyph_segs, lead_segs = [], []
        for seg in svg_data.get("segments") or []:
            p1, p2 = seg.get("p1"), seg.get("p2")
            if not p1 or not p2:
                continue
            # 与字形窗口相交（端点在内或包围盒相交都算——穿体线两端在窗外）
            if (max(p1[0], p2[0]) < win[0] - 1 or min(p1[0], p2[0]) > win[2] + 1
                    or max(p1[1], p2[1]) < win[1] - 1
                    or min(p1[1], p2[1]) > win[3] + 1):
                continue
            r1 = math.hypot(p1[0] - cc[0], p1[1] - cc[1]) / cell
            r2 = math.hypot(p2[0] - cc[0], p2[1] - cc[1]) / cell
            # 字形自带笔画 = 圆/沟道/箭头/文字，以及 circuitikz 节点自带的
            # 短引脚墨迹（外端最多到锚点半径 ~0.77，G 锚点 1.02）。整段都落在
            # 这个包络（≤1.05 格）内 → 字形自有；否则才算"外部引线"来量。
            # 历史病态引线（斜穿/纵贯字形）至少一端在外（端子 r≈1.0 且停点
            # 在对面），不落此包络。
            if max(r1, r2) <= 1.05:
                glyph_segs.append((seg, r1, r2))
            else:
                lead_segs.append(seg)
        # 贯通检查：字形内部笔画不会"**中点落在中心**、长度却跨过整个
        # 引脚跨度"。锚点表/镜像开关错位时，端子→锚点的引线会从一端
        # 拉到另一端（G18 QP：C 从下 −1.0 拉到上锚点 +0.77、E 反之），
        # 中点正好在字形中心、长度 1.54 格。不设上界（旧 0.82 是手填的，
        # 大 cell 图上端子半径 0.915 格 > 0.82 会漏检）；只要求
        #   长度 ≥ 0.9 格 且 中点在中心 0.35 格内。
        for seg, r1, r2 in glyph_segs:
            lens = math.hypot(seg["p2"][0] - seg["p1"][0],
                              seg["p2"][1] - seg["p1"][1])
            mx = (seg["p1"][0] + seg["p2"][0]) / 2.0
            my = (seg["p1"][1] + seg["p2"][1]) / 2.0
            rmid = math.hypot(mx - cc[0], my - cc[1]) / cell
            if lens >= 0.9 * cell and rmid <= 0.35:
                bad.append({"designator": blk["name"], "why": "through",
                            "seg": [list(seg["p1"]), list(seg["p2"])],
                            "detail": "引线纵贯字形（两端 r=%.2f/%.2f 格，"
                                      "中点 r=%.2f，长 %.2f 格）"
                                      % (r1, r2, rmid, lens / cell)})
        for seg in lead_segs:
            dx = abs(seg["p2"][0] - seg["p1"][0])
            dy = abs(seg["p2"][1] - seg["p1"][1])
            if dx > tol and dy > tol:
                bad.append({"designator": blk["name"], "why": "diagonal",
                            "seg": [list(seg["p1"]), list(seg["p2"])],
                            "detail": "字形窗口内引线斜穿（|dx|=%.1fpt |dy|=%.1fpt）"
                                      % (dx, dy)})
                continue
            hit = None
            for gs, _g1, _g2 in glyph_segs:
                if _proper_cross(seg, gs):
                    hit = gs
                    break
            if hit is None:
                # 穿入字形内部（端点在外、内部采样点落在 r<0.5-eps 内也算）
                for t in (0.25, 0.5, 0.75):
                    px = seg["p1"][0] + (seg["p2"][0] - seg["p1"][0]) * t
                    py = seg["p1"][1] + (seg["p2"][1] - seg["p1"][1]) * t
                    if math.hypot(px - cc[0], py - cc[1]) < cell * (GLYPH_INK_R - 0.05):
                        hit = {"p1": (px, py), "p2": (px, py)}
                        break
            if hit is not None:
                bad.append({"designator": blk["name"], "why": "cross",
                            "seg": [list(seg["p1"]), list(seg["p2"])],
                            "detail": "引线穿入/交叉字形笔画（%s 附近）"
                                      % (list(hit["p1"]),)})
    return bad


def _seg_crosses_rect(seg, rect):
    """线段穿过矩形内部（两端都在矩形外、中间穿入才算；端点在边上=引脚连接，不算）。

    v1.7.4：五点采样（t=0.15/0.30/0.50/0.70/0.85）改 Liang–Barsky 真几何
    求交。跨页长轨（整页高的 VCC/地/母线）从标签中间穿过时，标签框只占
    线段长度的 3–5%，五个采样点全部落在框外 → 恒 False（G20 '1 V' 等
    8 条真实压线在 v1.7.3 全部漏检，红项清单 = test/out/b174-redlist.json）。
    阈值一字未动（shrink=0.15 / INTERIOR_EPS 原值），只把"五点采样近似"
    换成"精确求交"，语义不变：
      1. 端点必须都严格在本体（含 INTERIOR_EPS 边带）外——端点在边上
         = 引脚连接，不算；
      2. Liang–Barsky 求线段与扩边矩形（闭集）的相交参数区间 [t0, t1]；
      3. 区间长度 > 0 才算穿过（角点擦碰的零长相交不算），且区间中点
         严格落在边带内区内部（与边带共线的段不算）。
    """
    x0, y0, w, h = rect
    p1, p2 = seg["p1"], seg["p2"]

    def outside(p):
        return (p[0] < x0 - INTERIOR_EPS or p[0] > x0 + w + INTERIOR_EPS or
                p[1] < y0 - INTERIOR_EPS or p[1] > y0 + h + INTERIOR_EPS)

    # 端点在本体上/内 = 引脚连接，不是穿体
    if not (outside(p1) and outside(p2)):
        return False
    xmin = x0 - INTERIOR_EPS
    xmax = x0 + w + INTERIOR_EPS
    ymin = y0 - INTERIOR_EPS
    ymax = y0 + h + INTERIOR_EPS
    dx = p2[0] - p1[0]
    dy = p2[1] - p1[1]
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, p1[0] - xmin), (dx, xmax - p1[0]),
                 (-dy, p1[1] - ymin), (dy, ymax - p1[1])):
        if abs(p) < 1e-12:
            if q < 0.0:
                return False        # 平行且在边带外
            continue
        r = q / p
        if p < 0.0:
            if r > t1:
                return False
            if r > t0:
                t0 = r
        else:
            if r < t0:
                return False
            if r < t1:
                t1 = r
    if t1 - t0 <= 1e-9:
        return False                # 零长相交（角点擦碰）不算穿过
    xm = p1[0] + dx * (t0 + t1) * 0.5
    ym = p1[1] + dy * (t0 + t1) * 0.5
    return (xmin < xm < xmax and ymin < ym < ymax)


def check_wire_through_body_2t(segments, sidecar):
    """Z5（warning 级）：导线段穿过两终端器件符号区（引脚 bbox 外扩 0.5 格）。

    口径 = _seg_crosses_rect（两端在区外、内部穿越）——器件自己的引线有一端
    落在符号区边上，不会被误报；无连接点的穿越线（G25 的 VCC 立线穿 R2）才计。
    只计数上报（warning），不参与 ok。
    """
    out = []
    for rect in _device_glyph_rects(sidecar):
        for seg in segments:
            if _seg_crosses_rect(seg, rect):
                out.append((list(seg["p1"]), list(seg["p2"]), [round(v, 1) for v in rect]))
    return out


def check_wire_through_body(segments, sidecar):
    """只查透明矩形块本体（IC/逻辑块/系统块，\\node[rectangle,draw] 无填充）。
    晶体管/运放/求和圆的 block_rect 含引脚延伸区，不是可见本体，不查；
    电阻/电容等器件由 circuitikz 画成白底不透明，导线在其后方被遮盖，不影响
    可读性，故不查。"""
    rects = []
    btypes = sidecar.get("block_types") or []
    for i, r in enumerate(sidecar.get("block_rects") or []):
        bt = btypes[i] if i < len(btypes) else None
        if bt not in _NON_RECT_BTYPES:
            rects.append(r)
    bad = []
    for seg in segments:
        for r in rects:
            if _seg_crosses_rect(seg, r):
                bad.append((seg["p1"], seg["p2"], r))
                break
    return bad


def _box_intersects_border(box, rect):
    """标签盒是否与矩形边线相交（距边线 ≤ BORDER_BAND）。"""
    x0, y0, w, h = rect
    bx0, by0, bx1, by1 = box
    # 盒与矩形无重叠（含边带）直接跳过
    if bx1 < x0 - BORDER_BAND or bx0 > x0 + w + BORDER_BAND:
        return False
    if by1 < y0 - BORDER_BAND or by0 > y0 + h + BORDER_BAND:
        return False
    # 盒完全在矩形内部（离所有边 > BORDER_BAND）不压线
    if (bx0 > x0 + BORDER_BAND and bx1 < x0 + w - BORDER_BAND and
            by0 > y0 + BORDER_BAND and by1 < y0 + h - BORDER_BAND):
        return False
    # 盒完全在矩形外部（离所有边 > BORDER_BAND）不压线
    if (bx1 < x0 - BORDER_BAND or bx0 > x0 + w + BORDER_BAND or
            by1 < y0 - BORDER_BAND or by0 > y0 + h + BORDER_BAND):
        return False
    return True


# 非矩形块：block_rect 是含引脚的 bbox，不是可见边框线，标签在体内属正常。
# 矩形块（IC/BLOCK/门/DFF/TRI/MUX/COUNTER 等）才用 label-on-border。
_NON_RECT_BTYPES = {"Q", "M", "J", "U", "OPAMP", "SUM"}


def check_label_on_border(labels, sidecar):
    """标签压线只查矩形块本体（IC/逻辑块/系统块的可见矩形边框）。
    晶体管(Q/M/J)、运放(U)、求和圆(SUM)的 block_rect 是含引脚的 bbox，
    不是可见边框线，标签在其体内属正常摆放，不抓。

    v1.7.8：labels 数据源从 extract_text_labels（text-SVG）换 **PDF 逐行
    字形框**（_pdf_labels）——text-SVG 的邻近合并会把 "EN1" 并出一个
    1.4 格宽的幽灵盒（实测 L2：PDF 框右缘 32.4pt 距边框 3.0pt 净净，
    text-SVG 合并盒 35.2pt 骑框假红）。与 v1.7.1 对 on_dot/on_wire/
    detached 的迁移同性质：提取精度修复，阈值一字不动。"""
    rects = []
    borders = sidecar.get("block_borders") or []
    if borders:
        # v1.7.3 B3：block_rects 自 v1.7.2 T2 起恒为空（不再当 oracle 剔除
        # 盒），块边框改由 block_borders 承载——IC/逻辑块的分配区 rect 就是
        # TikZ 画出的可见矩形边线。没有它 label-on-border 是死判据，
        # MUT-GEOM-b（标签钉在 IC 上边框）永远抓不到。
        for entry in borders:
            if entry.get("type") not in _NON_RECT_BTYPES:
                rects.append(entry["rect"])
    else:
        btypes = sidecar.get("block_types") or []
        for i, r in enumerate(sidecar.get("block_rects") or []):
            bt = btypes[i] if i < len(btypes) else None
            if bt not in _NON_RECT_BTYPES:
                rects.append(r)
    bad = []
    for lb in labels:
        box = lb["box"]
        for r in rects:
            if _box_intersects_border(box, r):
                bad.append((lb.get("text"), box, r))
                break
    return bad


def _box_overlap(b1, b2, tol=0.2):
    """两标签盒是否相交（tol=0.2px 容差，避免边缘相贴误判）。"""
    return not (b1[2] < b2[0] - tol or b2[2] < b1[0] - tol or
                b1[3] < b2[1] - tol or b2[3] < b1[1] - tol)


def _label_center_in(lb, rect):
    x0, y0, w, h = rect
    cx = (lb["box"][0] + lb["box"][2]) / 2.0
    cy = (lb["box"][1] + lb["box"][3]) / 2.0
    return x0 <= cx <= x0 + w and y0 <= cy <= y0 + h


def _runs_overlap(lb):
    """同一合并标签内两条原始文本行（runs）是否叠字。

    G22 的 `IN` + `7805` + `OUT` 是三个独立 <text>，逐字形盒修复后被合并成
    一条标签（`I7ON8U0T5`），仅比较合并盒抓不到；必须看行级元数据：
      - 同一基线（|dy| < 0.20*fs；旧 0.6*fs 会把"位号/数值两行"和下标
        误判成叠字——P3 的 3kΩ 与 Vin 下标、10kΩ 与 RE 实测 0.59em）；
      - x 墨迹区间交叠超过 1/3 em（逐字形原点 + 一个字宽，单位 SVG px）。
    阈值取 1/3 em 而不是 1px：真叠字是两行字挤在同一位置（MUT-GEOM-d 的
    ZZ 压 7805 交叠 5.53px），而 `V_{in1}` 这类下标与主文本只交叠约
    1.26px——那是斜体字母的侧边距（side bearing），字本身没有重合，读得清。
    正常下标（D 与 1）字距 ≈6px，不会误报。
    旋转标签（|angle| >= 5°）不参与（x 交叠无意义）。
    """
    if abs(lb.get("angle") or 0.0) >= 5.0:
        return []
    runs = lb.get("runs") or []
    out = []
    for i in range(len(runs)):
        for j in range(i + 1, len(runs)):
            a, b = runs[i], runs[j]
            fs = max(a["fs"], b["fs"])
            if fs <= 0:
                continue
            if abs(a["y"] - b["y"]) > 0.20 * fs:
                continue      # 不同基线（下标 / 位号-数值两行）不是叠字
            # 纯标点行（小数点/逗号）之间不算叠字——它们本来就紧贴相邻字形
            if (a.get("text") or "").strip(".,-·'") == "":
                continue
            if (b.get("text") or "").strip(".,-·'") == "":
                continue
            ov = min(a["x1"], b["x1"]) - max(a["x0"], b["x0"])
            if ov <= max(1.0, 0.30 * fs):
                continue
            ta = a.get("text") or "?"
            tb = b.get("text") or "?"
            # lead 裁定：按重叠率（交叠宽 / 较窄字行宽）判，>50% 才红；
            # 其余（下标侧边距这类 1.3~3px 交叠）逐对打印为 info。
            wa = max(a["x1"] - a["x0"], 1e-6)
            wb = max(b["x1"] - b["x0"], 1e-6)
            ratio = max(0.0, min(1.0, ov / min(wa, wb)))
            out.append({"pair": "%s|%s" % (ta, tb), "ratio": round(ratio, 3)})
    return out


def check_label_overlap(labels, sidecar, info=None):
    """B21-5 新增两条判据（G22 的 IN/7805/OUT 叠字就是它抓的）：
      - label-label-overlap：任意两标签盒相交，或同一标签内两行文字叠字 → 红；
      - block-text-overlap：上述叠字发生在矩形块内 → 红
        （块内型号与脚名挤成一团，读不出型号）。
    返回 (label_label, block_text) 两个列表。
    """
    rects = []
    btypes = sidecar.get("block_types") or []
    for i, r in enumerate(sidecar.get("block_rects") or []):
        bt = btypes[i] if i < len(btypes) else None
        if bt not in _NON_RECT_BTYPES:
            rects.append(r)
    ll, bt = [], []
    for i in range(len(labels)):
        for j in range(i + 1, len(labels)):
            a, b = labels[i], labels[j]
            # 真叠字要求两个方向都有肉：下标紧贴（dx<1px）、上下两行
            # （dy<1px）都不算。G22 的 IN/7805/OUT 交叠 dx≥2.7、dy≈7。
            if not _box_overlap(a["box"], b["box"]):
                continue
            ox = min(a["box"][2], b["box"][2]) - max(a["box"][0], b["box"][0])
            oy = min(a["box"][3], b["box"][3]) - max(a["box"][1], b["box"][1])
            if ox < 2.0 or oy < 2.0:
                continue
            # 单字符标号（端口号 "1"/"2"）宽度仅 2px，贴着主标签是排版
            # 意图，不是叠字；参与判定的两边都要有正常文字宽度（≥6px）。
            wa = a["box"][2] - a["box"][0]
            wb = b["box"][2] - b["box"][0]
            ha = a["box"][3] - a["box"][1]
            hb = b["box"][3] - b["box"][1]
            if min(wa, wb) < 6.0 or min(ha, hb) < 6.0:
                continue
            pair = "%s|%s" % (a.get("text", "?"), b.get("text", "?"))
            # lead 裁定：按**重叠率**（交叠面积 / 较小标签面积）判，>50% 才
            # 红；其余逐对打印（标签对、重叠率）保持 info。名义盒比实测宽
            # 15%~30%，"任意相交"会把仅贴边判成叠字。
            small = min(wa * ha, wb * hb)
            ratio = (ox * oy / small) if small > 0 else 1.0
            if info is not None:
                info.append({"pair": pair, "ratio": round(ratio, 3)})
            if ratio <= 0.50:
                continue
            ll.append(pair)
            for r in rects:
                if _label_center_in(a, r) and _label_center_in(b, r):
                    bt.append(pair)
                    break
    # 行级叠字（同一标签内部，字体不同但同一基线且 x 交叠）
    for lb in labels:
        pairs = _runs_overlap(lb)
        if not pairs:
            continue
        inside = any(_label_center_in(lb, r) for r in rects)
        for it in pairs:
            if info is not None:
                info.append({"label": lb.get("text"), "pair": it["pair"],
                             "ratio": it["ratio"], "runs": True})
            if it["ratio"] <= 0.50:
                continue
            (bt if inside else ll).append(it["pair"])
    return ll, bt


# ---------------------------------------------------------------------------
# v1.7.1 A：三条标签新 lint（复用 B21-5 吃最终 SVG 墨迹的口径）
# ---------------------------------------------------------------------------

def _circle_rect_area(cx, cy, r, x0, y0, x1, y1):
    """圆 (cx,cy,r) 与轴对齐矩形 [x0,y0]×[x1,y1] 的相交面积（近似，够用）。"""
    # 圆心到矩形的 x/y 投影
    nx = max(x0, min(cx, x1))
    ny = max(y0, min(cy, y1))
    dx, dy = cx - nx, cy - ny
    d2 = dx * dx + dy * dy
    if d2 >= r * r:
        return 0.0  # 圆与矩形不相交
    d = math.sqrt(d2)
    if d < 1e-9:
        # 圆心在矩形内部：圆完全被矩形覆盖的面积 ≈ πr² * rect_in_circle_fraction
        # 简化：当圆心在矩形内时，相交面积 = min(πr², 矩形面积)
        rect_area = (x1 - x0) * (y1 - y0)
        return min(math.pi * r * r, rect_area)
    # 圆心在矩形外，但圆穿过矩形边界：面积 = 圆扇形 - 三角形
    # 两段弧的角度
    theta1 = math.atan2(dy, dx)  # 从圆心指向矩形内最近点的方向
    # 两个点：圆心到矩形的两个相交点
    # 简化近似：用圆心到矩形边界的最小/最大方向角
    clip_x = max(x0, min(cx + r, x1))
    clip_y = max(y0, min(cy + r, y1))
    # 相交弦的角度范围
    dx_r = clip_x - cx
    dy_r = clip_y - cy
    if dx_r != 0 or dy_r != 0:
        # 取圆心到矩形最近边的方向 + 到对角边的方向作为角度边界
        angle_low = math.atan2(max(y0 - cy, -(cy + r - cy + 1e-6)),
                               max(x0 - cx, -(cx + r - cx + 1e-6)))
        angle_high = math.atan2(min(y1 - cy, cy + r - cy - 1e-6),
                                min(x1 - cx, cx + r - cx - 1e-6))
        # 确保 angle_high > angle_low
        while angle_high <= angle_low:
            angle_high += 2 * math.pi
        theta_diff = angle_high - angle_low
    else:
        # 退化成半圆
        theta_diff = math.pi
    area_sector = 0.5 * r * r * theta_diff
    # 弦到圆心的距离 = d（就是原来的圆心到矩形最近点的距离）
    # 三角形面积 = 0.5 * 弦长 * d = 0.5 * 2 * sqrt(r² - d²) * d
    area_tri = d * max(0, math.sqrt(max(0, r * r - d2)))
    return area_sector - area_tri


def check_label_on_dot(labels, svg_data, sidecar):
    """blocker：文本 bbox 与 junction 圆（含半径）相交面积 / 文本面积 > 12%。

    junction 圆口径：SVG circle r 是 pt 单位（≈ PostScript point），
    直接用 pt 量级阈值 + fill=black 过滤，**不乘 scale_x**。
    真实 junction 圆 r 在 0.8~2.5 pt 之间，fill=black；
    元件符号里的大圆（接地、变压器等）fill 通常是 none 或不同颜色。
    """
    dots = [c for c in (svg_data.get("circles") or [])
            if 0.8 <= c["r"] <= 2.5
            and c.get("fill", "") in ("black", "#000000", "none")]
    # 精确过滤：更严格的 fill 检查（排除 stroke-only 大圆）
    dots = [c for c in dots if c.get("fill", "") in ("black", "#000000")]
    bad = []
    for lb in labels:
        box = lb["box"]  # [x0, y0, x1, y1]
        area = (box[2] - box[0]) * (box[3] - box[1])
        if area <= 0:
            continue
        for dot in dots:
            inter = _circle_rect_area(dot["c"][0], dot["c"][1], dot["r"],
                                      box[0], box[1], box[2], box[3])
            if inter / area > 0.12:
                bad.append((lb.get("text"), box,
                            [round(dot["c"][0], 1), round(dot["c"][1], 1),
                             round(dot["r"], 2), round(inter / area * 100, 1)]))
                break
    return bad


def check_label_on_wire(labels, wires, inset_pt=1.0):
    """high：导线段穿过文本 bbox 内缩 inset_pt 的内部矩形（穿入才算）。

    v1.7.8 A2：内缩从**相对 15%** 改为**绝对 1.0pt**。旧口径在 8pt 字下
    15% ≈ 1–2px，正好放过"线只擦首末字符外缘"这种最常见的压字形态
    （G15 的 −6 V 被竖轨从 V 右尾擦过恒绿——实测侵入深度 0.5pt，1.0pt
    内缩 + INTERIOR_EPS 边带恰好咬住）。1.0pt 在任务书 1.0–1.5pt 区间
    下沿：G12 冻结布局的切线接触（深度 0）不再误红，真擦边（≥0.4pt
    侵入）必红。
    """
    bad = []
    for lb in labels:
        box = lb["box"]
        bw = box[2] - box[0]
        bh = box[3] - box[1]
        if bw <= 0 or bh <= 0:
            continue
        inner = (box[0] + inset_pt, box[1] + inset_pt,
                 bw - 2 * inset_pt, bh - 2 * inset_pt)
        if inner[2] <= 0 or inner[3] <= 0:
            continue
        for seg in wires:
            if _seg_crosses_rect(seg, inner):
                bad.append((lb.get("text"), box,
                            list(seg["p1"]) + list(seg["p2"])))
                break
    return bad


def _anchor_candidates(sidecar):
    """label-detached 判定的本体锚点集合。

    三源：pins（网表节点端子）+ body_rects（两端件本体矩形）+ block_rects
    （IC/Block 矩形）——IC/BLOCK 的 label 飘远判定必须包含块中心，否则
    U/IC 这类 label 会被误判（远离 pins 但紧贴 block 其实是正常放置）。
    """
    cell = sidecar.get("scale_x") or 1.0
    pts = []
    for p in sidecar.get("pins") or []:
        pts.append((round(p["x"], 1), round(p["y"], 1)))
    for r in _body_rects(sidecar):
        pts.append((round(r[0] + r[2] / 2.0, 1),
                    round(r[1] + r[3] / 2.0, 1)))
    # IC/BLOCK 矩形中心也算锚点（修复 U/IC 等块 label 的假飘远）
    for r in sidecar.get("block_rects") or []:
        pts.append((round(r[0] + r[2] / 2.0, 1),
                    round(r[1] + r[3] / 2.0, 1)))
    return pts, cell


def check_label_detached(labels, sidecar, grid=1.5):
    """high：标签中心距最近本体锚点 > grid 格。

    grid=1.5：一个元件位的格子尺度（pitch=2 时 1 格 = 2 格 pitch 的一半，
    1.5 格约等于一个元件的尺寸）；超过这个距离就不属于"这个元件的 label"。
    """
    anchors, cell = _anchor_candidates(sidecar)
    if not anchors or cell <= 0:
        return []
    thresh = grid * cell
    bad = []
    for lb in labels:
        box = lb["box"]
        cx = (box[0] + box[2]) / 2.0
        cy = (box[1] + box[3]) / 2.0
        min_d = min(math.hypot(cx - a[0], cy - a[1]) for a in anchors)
        if min_d > thresh:
            bad.append((lb.get("text"), box,
                        round(min_d / cell, 2)))  # 报告格数
    return bad


# ---------------------------------------------------------------------------
# v1.7.8：A1 label-on-glyph（压他人符号本体）与 A4 label-pair-split（位号
# 与数值分居两侧）——两类"产品有毛病、旧八项量法看不见"的缺陷判据。
# 共同数据源：sidecar.affine（engine→svg 仿射）+ tex 的 B20L 计划标签
# （owner/kind/anchor/计划盒中心）+ 引擎 drawing 的 body_rect/块字形盒。
# ---------------------------------------------------------------------------

def _affine_of(sidecar):
    aff = sidecar.get("affine") or {}
    return (aff.get("ex", 0.0), aff.get("ey", 0.0), aff.get("sign", 1.0),
            aff.get("k", 28.35), aff.get("ox", 0.0), aff.get("oy", 0.0))


def _engine_rect_to_svg(r, aff):
    """引擎 (x0,y0,x1,y1) → SVG pt 框（仿射含 y 向翻转，逐角点变换）。"""
    ex, ey, sign, K, ox, oy = aff

    def M(x, y):
        return (ex + K * (x - ox), ey + sign * K * (oy - y))

    p1 = M(r[0], r[1])
    p2 = M(r[2], r[3])
    return [min(p1[0], p2[0]), min(p1[1], p2[1]),
            max(p1[0], p2[0]), max(p1[1], p2[1])]


def _engine_pt_to_svg(p, aff):
    ex, ey, sign, K, ox, oy = aff
    return (ex + K * (p[0] - ox), ey + sign * K * (oy - p[1]))


def _glyph_rects_svg(drawing, aff, sidecar=None, svg_data=None):
    """各 owner 的符号本体墨迹外接框（SVG pt）——引脚引线在盒外，天然排除。

    两端件 = body_rect（本体盒）；块 = **sidecar 实测字形盒优先**
    （build_sidecar 从最终 SVG 墨迹量出的块字形 bbox——比引擎分配区
    rect 小得多：运放的分配区含 B..out 引脚跨距，画出来的三角形只有
    一半大；用分配区当 glyph 会把贴着三角形的合法标签误判成"压符号"，
    G9/G19/G24 的 25~73% overlap 里有相当部分是盒大不是字压）。
    sidecar 无实测（少见）时回退引擎估计：Q/M/J = C/E 中点 ±0.55，
    U = 中点 ±(0.45,0.55)，E/F/H = ±0.45，其余 = 块矩形。
    """
    out = []
    measured = {}
    for gb in (sidecar.get("bodies") or []):
        if isinstance(gb, dict) and gb.get("kind") == "glyph":
            r = gb.get("rect") or []
            if len(r) == 4:
                measured[str(gb.get("owner"))] = (
                    r[0], r[1], r[0] + r[2], r[1] + r[3])
    for dev in drawing.get("devices", []):
        r = dev["body_rect"]
        r = (min(r[0], r[2]), min(r[1], r[3]), max(r[0], r[2]), max(r[1], r[3]))
        out.append((str(dev["name"]), _engine_rect_to_svg(r, aff)))
    for blk in drawing.get("blocks", []):
        name = str(blk["name"])
        btype = str(blk.get("type") or "").upper()
        # v1.12.0：U 的 sidecar glyph = 3×4 分配区，不是三角形。用**块矩形**
        # 范围内斜线段的 bbox + 顶点对称重建当本体（门侧 label-on-glyph 与
        # des-anchor 同源）。搜索域必须用块矩形（[2,2]-[4,6]→整块），不能
        # 用 sidecar 实测 glyph——实测盒只量到竖边（宽 0.85 格），斜边顶点
        # 伸到盒外（G24 实测三角形 x[59,95]，实测盒 x[52,77]），会被裁掉。
        if btype == "U":
            _rr = (min(blk["rect"][0], blk["rect"][2]),
                   min(blk["rect"][1], blk["rect"][3]),
                   max(blk["rect"][0], blk["rect"][2]),
                   max(blk["rect"][1], blk["rect"][3]))
            _region = _engine_rect_to_svg(_rr, aff)
            _diags = []
            for _s in (svg_data or {}).get("segments") or []:
                _p1, _p2 = _s.get("p1"), _s.get("p2")
                if not _p1 or not _p2:
                    continue
                if not (_region[0] - 1 <= _p1[0] <= _region[2] + 1
                        and _region[1] - 1 <= _p1[1] <= _region[3] + 1
                        and _region[0] - 1 <= _p2[0] <= _region[2] + 1
                        and _region[1] - 1 <= _p2[1] <= _region[3] + 1):
                    continue
                if abs(_p1[0] - _p2[0]) > 1 and abs(_p1[1] - _p2[1]) > 1:
                    _diags.append((_p1, _p2))
            _out_t = (blk.get("terminals") or {}).get("out")
            if _diags and _out_t is not None:
                # 最长斜边 = 三角形腰；顶点=离 out 端子更近的端点，另一
                # 端点 = 底边角点。底边与腰垂直：按顶点另一轴做镜像补齐
                # 另一角点（运放三角必等腰，只信一条腰即可得到全墨迹）。
                _a, _b = max(_diags, key=lambda s: math.hypot(
                    s[0][0] - s[1][0], s[0][1] - s[1][1]))
                _o = _engine_pt_to_svg(_out_t, aff)
                if math.hypot(_a[0] - _o[0], _a[1] - _o[1]) <= \
                        math.hypot(_b[0] - _o[0], _b[1] - _o[1]):
                    _apex, _corner = _a, _b
                else:
                    _apex, _corner = _b, _a
                if abs(_corner[0] - _apex[0]) >= abs(_corner[1] - _apex[1]):
                    _y2 = 2 * _apex[1] - _corner[1]          # 底边竖直
                    _ys = [_apex[1], _corner[1], _y2]
                    _xs = [_apex[0], _corner[0]]
                else:
                    _x2 = 2 * _apex[0] - _corner[0]          # 底边水平
                    _xs = [_apex[0], _corner[0], _x2]
                    _ys = [_apex[1], _corner[1]]
                for _p1, _p2 in _diags:
                    _xs += [_p1[0], _p2[0]]
                    _ys += [_p1[1], _p2[1]]
                out.append((name, [min(_xs), min(_ys),
                                   max(_xs), max(_ys)]))
                continue
            if _diags:
                _xs = [p[0] for s in _diags for p in s]
                _ys = [p[1] for s in _diags for p in s]
                out.append((name, [min(_xs), min(_ys),
                                   max(_xs), max(_ys)]))
                continue
            _bc = ((blk["rect"][0] + blk["rect"][2]) / 2.0,
                   (blk["rect"][1] + blk["rect"][3]) / 2.0)
            out.append((name, _engine_rect_to_svg(
                (_bc[0] - 0.85, _bc[1] - 0.70,
                 _bc[0] + 0.85, _bc[1] + 0.70), aff)))
            continue
        if name in measured:
            out.append((name, list(measured[name])))
            continue
        tset = blk.get("terminals", {})
        rr = (min(blk["rect"][0], blk["rect"][2]),
              min(blk["rect"][1], blk["rect"][3]),
              max(blk["rect"][0], blk["rect"][2]),
              max(blk["rect"][1], blk["rect"][3]))
        bc = ((rr[0] + rr[2]) / 2.0, (rr[1] + rr[3]) / 2.0)
        pair = [tset.get(k) for k in ("C", "E", "D", "S") if tset.get(k)]
        if pair:
            bc = (sum(p[0] for p in pair) / len(pair),
                  sum(p[1] for p in pair) / len(pair))
        if btype in ("Q", "Q_NPN", "Q_PNP", "M", "M_NMOS", "M_PMOS",
                     "J", "J_NJFET", "J_PJFET"):
            r = (bc[0] - 0.55, bc[1] - 0.55, bc[0] + 0.55, bc[1] + 0.55)
        elif btype == "U":
            r = (bc[0] - 0.45, bc[1] - 0.55, bc[0] + 0.45, bc[1] + 0.55)
        elif btype in ("E", "F", "H", "G"):
            r = (bc[0] - 0.45, bc[1] - 0.45, bc[0] + 0.45, bc[1] + 0.45)
        else:
            r = rr
        out.append((name, _engine_rect_to_svg(r, aff)))
    return out


def _b20l_svg(tex, drawing, sidecar):
    """tex 的 B20L 计划标签 → 渲染坐标（owner/kind/anchor/中心/text）。"""
    plan = tikz_emit.parse_labels(tex, drawing)
    aff = _affine_of(sidecar)
    out = []
    for lb in plan:
        out.append({"owner": str(lb["owner"]), "kind": str(lb["kind"]),
                    "anchor": str(lb["anchor"]),
                    "c": _engine_pt_to_svg(lb["pos"], aff),
                    "text": str(lb.get("text", ""))})
    return out


def _match_b20l(pdf_lb, b20l, tol_pt=10.0, cell_pt=None):
    """PDF 真实字形框 → 最近 B20L 计划标签（节点 anchor=center 发射，
    计划中心 = 渲染盒中心，残差 ~1-2pt；tol 内才算同一条）。

    v1.7.8：tol 默认 10pt 是绝对值，在稠密图（cell 20~28pt）上等于半个格，
    会把符号**内部标记**误配给附近计划标签——G19 里运放三角内的 `+`
    被配成 `R2a` 的位号，报出 overlap=100% 的假红。给了 cell_pt 就按
    0.12 格取容差（下限 2pt），内部标记落回 owner=None 被跳过。
    """
    if cell_pt:
        tol_pt = max(2.0, 0.12 * cell_pt)
    box = pdf_lb["box"]
    cx, cy = (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0
    best = None
    for b in b20l:
        d = math.hypot(cx - b["c"][0], cy - b["c"][1])
        if best is None or d < best[0]:
            best = (d, b)
    if best is None or best[0] > tol_pt:
        return None
    return best[1]


def _rects_gap(box, rect):
    """两框净距（不相交为 ≥0 的间隙；相交返回负的重叠深度最小值）。"""
    dx = max(rect[0] - box[2], box[0] - rect[2])
    dy = max(rect[1] - box[3], box[1] - rect[3])
    if dx < 0 and dy < 0:
        # 相交：重叠深度 = min(两轴重叠) 的负值
        ov_x = min(box[2], rect[2]) - max(box[0], rect[0])
        ov_y = min(box[3], rect[3]) - max(box[1], rect[1])
        return -min(ov_x, ov_y)
    return max(dx, dy) if (dx > 0 and dy > 0) else max(dx, dy, 0.0)


def check_label_on_glyph(pdf_labels, b20l, glyphs, cell_pt,
                         max_overlap=0.08, min_gap_cells=0.06):
    """v1.7.8 A1 blocker：标签压**他人器件符号本体**。

    旧八项没有这一项：label-overlap 只管标注×标注，label-on-border 只管
    IC 块边框——G14 的 3.3kΩ 印在 G₁ 菱形正中恒绿。判据：标签框（PDF
    真实字形外框）与**他人** glyph 框求交：
      - 交叠面积占标签框 >max_overlap（8%）→ 红（压在符号上）；
      - 不相交但净距 <min_gap_cells×cell → 红（贴着别人符号，肉眼已读成
        "这个数属于那个元件"）。
    gap 阈值取 **0.06 格（尺度相对）**而非固定 pt：构造侧对块边/邻居本体
    的规划余量就是 0.06 格（schematic_labels 的 on_block pad），门要求
    与构造承诺一致；写死 2pt 会在 scale 0.62 的稠密图（0.06 格=1.05pt）
    上把构造侧合法净位全部误红，G19/G20 实测 17/11 条假红即此。
    本体框 = 引擎 body_rect/块字形盒经仿射变换（引脚引线在盒外，天然
    排除）；标签自身 owner 的本体不算（des/val 贴自家符号是教材口径）。
    """
    bad = []
    gap_pt = min_gap_cells * cell_pt if cell_pt > 0 else 0.0
    for lb in pdf_labels:
        own = _match_b20l(lb, b20l, cell_pt=cell_pt)
        if own is None:
            continue    # 符号内部标记（运放 ±/IC 型号/引脚名/块内文字）：
                        # 它们本来就长在符号上，不是放置标签
        own_name = own["owner"]
        area = (lb["box"][2] - lb["box"][0]) * (lb["box"][3] - lb["box"][1])
        for owner, rect in glyphs:
            if own_name is not None and owner == own_name:
                continue
            x0 = max(lb["box"][0], rect[0])
            y0 = max(lb["box"][1], rect[1])
            x1 = min(lb["box"][2], rect[2])
            y1 = min(lb["box"][3], rect[3])
            if x1 > x0 and y1 > y0:
                ratio = ((x1 - x0) * (y1 - y0) / area) if area > 0 else 1.0
                if ratio > max_overlap:
                    bad.append((lb.get("text"), own_name, owner,
                                "overlap=%.0f%%" % (ratio * 100), rect))
            elif gap_pt > 0:
                gap = _rects_gap(lb["box"], rect)
                if 0 <= gap < gap_pt:
                    bad.append((lb.get("text"), own_name, owner,
                                "gap=%.1fpt" % gap, rect))
    return bad


def check_label_pair_split(pdf_labels, b20l, glyphs, cell_pt,
                           max_dist_pt=17.6):
    """v1.7.8 A4 high：同一 owner 的 des 与 val 必须成组出现在同一侧。

    教材口径：位号与数值永远成组（同面叠放或并排）。旧判据没有任何一条
    量配对关系（label_detached 只量单个标签到本体的距离）——G14 的 RC₁
    在右、3.3kΩ 在左、中间隔着本体，学生无法判断数属于谁。判据：同
    owner 的 des/val（B20L 计划匹配到 PDF 真实字形框）满足
      ① anchor 面一致（构造侧计划 + 渲染位都对得上）
      ② 两框中心距 ≤ max_dist_pt（**pt 物理单位**，v1.13.0 S1 起；
         旧 0.55 格会随 cell 变密而收紧——cell 0.826→0.79 时阈值从
         12.9pt 掉到 12.3pt，等于密度一升判据就变严）
      ③ 都不压本体（自家 glyph 框也不许压——贴边不算，压入才算）
    任一不满足即红。max_dist_pt 默认 17.6pt = 0.55 格 @ 1.0cm 基准格
    （15.6pt）+ 对内间距由 0.03 格改成 0.28×字号物理契约后多出的 1.95pt
    （cell 1.0 / 10pt 时 0.0688 格）。**常量 pt，不随 cell 浮动**：
    旧口径 0.55×cell_pt 在 cell 0.826→0.79 时把阈值从 12.9pt 收到 12.3pt
    ——密度一升判据就变严，等于用尺子迁就排版。
    """
    by_key = {}
    for lb in pdf_labels:
        b = _match_b20l(lb, b20l, cell_pt=cell_pt)
        if b is None:
            continue
        # 同 owner+kind 的多行碎片（−6 V 的减号是独立 PDF line）合并成
        # 一条：配对几何吃**并集盒**，碎片判距会拿半个标签量错
        if (b["owner"], b["kind"]) in by_key:
            # by_key 存的是 (lb_dict, b)；lb_dict 的盒在 ["box"] 里，不是
            # 裸列表——v1.7.8 首版按 ob[0] 取，同 owner+kind 出现碎片时
            # （G19 的多个 R1a/R2a）直接 KeyError: 0 把整张图打成 error。
            prev_lb, prev_b = by_key[(b["owner"], b["kind"])]
            pbox = prev_lb["box"]
            merged = [min(lb["box"][0], pbox[0]), min(lb["box"][1], pbox[1]),
                      max(lb["box"][2], pbox[2]), max(lb["box"][3], pbox[3])]
            by_key[(b["owner"], b["kind"])] = (
                {"box": merged, "text": prev_lb.get("text", lb.get("text")),
                 "pt": lb["pt"]}, prev_b)
        else:
            by_key[(b["owner"], b["kind"])] = (lb, b)
    glyph_of = dict(glyphs)
    bad = []
    for (owner, kind), (lb, b) in sorted(by_key.items()):
        if kind != "des":
            continue
        pair = by_key.get((owner, "val"))
        if pair is None:
            continue
        val_lb, val_b = pair
        dbox, vbox = lb["box"], val_lb["box"]
        # ① 同面
        if b["anchor"] != val_b["anchor"]:
            bad.append((owner, "anchor", b["anchor"], val_b["anchor"],
                        lb.get("text"), val_lb.get("text")))
            continue
        # ② 中心距（pt 物理单位；cell_pt 只用于把"格"回显成诊断值）
        dc = math.hypot((dbox[0] + dbox[2]) / 2.0 - (vbox[0] + vbox[2]) / 2.0,
                        (dbox[1] + dbox[3]) / 2.0 - (vbox[1] + vbox[3]) / 2.0)
        if dc > max_dist_pt:
            bad.append((owner, "dist",
                        "%.2f格/%.1fpt" % (dc / cell_pt if cell_pt > 0 else 0.0, dc),
                        lb.get("text"), val_lb.get("text")))
            continue
        # ③ 都不压自家本体（相交即红；擦自家边由 gap 判据不管——
        # label-on-glyph 只管他人）
        own_rect = glyph_of.get(owner)
        for tag, bx in (("des", dbox), ("val", vbox)):
            if own_rect is None:
                continue
            x0 = max(bx[0], own_rect[0])
            y0 = max(bx[1], own_rect[1])
            x1 = min(bx[2], own_rect[2])
            y1 = min(bx[3], own_rect[3])
            if x1 > x0 and y1 > y0:
                bad.append((owner, "on-body:" + tag, lb.get("text"),
                            val_lb.get("text"), own_rect))
    return bad


def _tex_to_svg(td, svg_data, K):
    """解 tex→SVG 仿射（复用 tikz_cases 标定），返回 M(tex_pt)->svg_pt。"""
    svg_dots = [c["c"] for c in svg_data["circles"]
                if 1.45 * (K / PT_PER_CM) <= c["r"] <= 1.75 * (K / PT_PER_CM)]
    if len(td["dots"]) >= 2 and len(svg_dots) >= len(td["dots"]):
        res, sign, ex, ey = tc._calibrate_by_dots(td["dots"], svg_dots, K)
    else:
        calib = tc._calibrate_by_ends(td, svg_data, K)
        res, sign, ex, ey = calib
    return lambda p: (ex + K * p[0], ey + sign * K * p[1])


def _pdf_labels(pdf_path):
    """PDF → 标签真实字形外框（v1.7.1 A：退回单③方案甲口径）。

    pymupdf get_text("dict") 的 line bbox 是 TeX 排出来的**实际字形外框**
    （含下标伸出、字宽差异），修正两条旧口径的盲区：
      1. extract_text_labels 的估算框（0.25fs 字宽）对宽字形（Q 的字腹）
         偏窄，Q₁ 骑线时 bbox 不相交 → 假绿；
      2. 引擎估算框根本看不见 TeX 排出的字。
    坐标系：PDF pt（y 向下），与 svg_data/svg 段同源同向。
    行级 bbox 天然合并 Q 与下标 1（同一 line）。
    """
    import pymupdf
    doc = pymupdf.open(str(pdf_path))
    raw = []
    for blk in doc[0].get_text("dict")["blocks"]:
        if blk.get("type") != 0:
            continue
        for line in blk["lines"]:
            text = "".join(s["text"] for s in line["spans"])
            if not text.strip():
                continue
            bbox = list(line["bbox"])
            ang = math.degrees(math.atan2(line["dir"][1], line["dir"][0]))
            raw.append({"box": bbox, "angle": ang, "text": text,
                        "pt": (bbox[0], bbox[3])})
    doc.close()
    return raw


def _norm_label_text(s):
    """标签文本归一（TeX → 渲染文本），供 des/val 按内容归类。

    例：``$R_{C}$``→``RC``、``$10\\,\\mathrm{\\mu F}$``→``10µF``、
    ``$VCC$``→``VCC``。PDF 侧 ``V CC``/``10 µF`` 去空白后同键。
    """
    t = str(s or "")
    t = t.replace("\\,", "").replace("\\;", "").replace("\\!", "")
    t = t.replace("\\mathrm", "").replace("\\text", "")
    t = t.replace("\\Omega", "Ω").replace("\\mu", "μ")
    t = t.replace("\\pm", "±").replace("\\sqrt", "")
    t = re.sub(r"[${}\\]", "", t)
    # Unicode 同形归并：PDF 里 Ω 可能取 U+2126(Ω)、µ 取 U+00B5，
    # plan 侧是 U+03A9/U+03BC——不归一会导致配对文本对不上而漏判。
    t = t.replace("\u2126", "\u03a9").replace("\u00b5", "\u03bc")
    return t.replace(" ", "").replace("\u00a0", "")


def check_pair_order(pdf_labels, b20l, cell_pt):
    """v1.8.4 A / v1.8.8 S1：成对标签竖向堆叠必须「位号在上、值在下」。

    只约束竖向堆叠（两盒 x 中心差 < 0.30 格）；left/right 面天然横向，
    不参与顺序判定。同图内竖向配对的顺序必须只有一种（混排也红）。

    v1.8.8 S1：数据源由 **tex 计划坐标**改为**渲染后 PDF 字形框**。旧口径
    吃 b20l 计划中心，构造侧按角色重锚后"计划对、渲染反"仍会漏。这里按
    归一化文本把 PDF 框归到 des/val（不用最近中心——翻序时最近中心会把
    上下判反，反而恒绿），再量真实 cy。
    """
    cell = float(cell_pt or 0.0)
    plan = {}
    for b in b20l or []:
        plan.setdefault(str(b.get("owner")), {})[str(b.get("kind"))] = {
            "norm": _norm_label_text(b.get("text")), "c": b.get("c")}
    pdf_boxes = {}
    for lb in pdf_labels or []:
        n = _norm_label_text(lb.get("text"))
        if not n:
            continue
        box = lb["box"]
        cx, cy = (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0
        best = None
        for owner, kinds in plan.items():
            for kind, info in kinds.items():
                if info["norm"] and info["norm"] == n and info["c"]:
                    d = math.hypot(cx - info["c"][0], cy - info["c"][1])
                    if best is None or d < best[0]:
                        best = (d, owner, kind)
        if best is None:
            continue
        # 距离护栏：允许一次行高内的渲染偏差（翻序也在此量级内）。
        lim = max(6.0, 1.2 * cell) if cell > 0 else 12.0
        if best[0] > lim:
            continue
        key = (best[1], best[2])
        if key in pdf_boxes:      # 多行碎片并集
            p = pdf_boxes[key]
            pdf_boxes[key] = [min(box[0], p[0]), min(box[1], p[1]),
                              max(box[2], p[2]), max(box[3], p[3])]
        else:
            pdf_boxes[key] = list(box)
    bad, orders = [], set()
    for owner in plan:
        dbox = pdf_boxes.get((owner, "des"))
        vbox = pdf_boxes.get((owner, "val"))
        if dbox is None or vbox is None:
            continue
        dcx = (dbox[0] + dbox[2]) / 2.0
        vcx = (vbox[0] + vbox[2]) / 2.0
        dcy = (dbox[1] + dbox[3]) / 2.0
        vcy = (vbox[1] + vbox[3]) / 2.0
        if cell and abs(dcx - vcx) >= 0.30 * cell:
            continue
        des_up = dcy < vcy        # y 向下
        orders.add(des_up)
        if not des_up:
            bad.append("%s(val_above)" % owner)
    if len(orders) > 1:
        bad.append("mixed_order")
    return bad


def check_port_tex(b20l):
    """v1.8.4 B：V+小写语义名（Vin1/Vin2/Vout…）必须带 \\mathrm 下标
    （}_{\\mathrm{）；单字母、全大写缩写（VCC/CLK/D0）与已有 raw TeX 不约束。"""
    bad = []
    for b in b20l or []:
        name = str(b.get("owner") or "")
        tex = str(b.get("text") or "")
        if b.get("kind") == "port" and re.fullmatch(r"[Vv][a-z]+\d*", name):
            if "_{\\mathrm{" not in tex:
                bad.append("%s:%s" % (name, tex))
        elif b.get("kind") == "des" and re.fullmatch(r"[Vv][a-z]+\d*", name):
            if "_{\\mathrm{" not in tex:
                bad.append("%s:%s" % (name, tex))
    return bad


def _is_designator(name):
    """位号 vs 电量/网络标签（VCC/VEE/Vbe/Vin… 不参与 des-anchor）。"""
    return not re.match(r"^[VI][A-Za-z]+$", str(name or ""))


def check_des_anchor(pdf_labels, b20l, glyphs, cell_pt, max_gap=1.2):
    """v1.12.0 M9b：位号必须贴所属符号本体（≤1.2 格），且不落入
    其它符号的 des/val 配对带。

    本体口径：glyphs = sidecar 实测/引擎本体盒；运放用三角形墨迹 bbox
    （_glyph_rects_svg 的 measured glyph），不再用 3×4 分配区。
    """
    if not cell_pt:
        return []
    body = {str(o): r for o, r in glyphs}
    matched = []
    for lb in pdf_labels or []:
        b = _match_b20l(lb, b20l, cell_pt=cell_pt)
        if b is not None:
            matched.append((b, lb))
    bands = {}
    for b, lb in matched:
        if b["kind"] not in ("des", "val"):
            continue
        o, box = b["owner"], lb["box"]
        if o in bands:
            a = bands[o]
            bands[o] = [min(a[0], box[0]), min(a[1], box[1]),
                        max(a[2], box[2]), max(a[3], box[3])]
        else:
            bands[o] = list(box)
    out = []
    for b, lb in matched:
        if b["kind"] != "des" or not _is_designator(b["owner"]):
            continue
        own = body.get(b["owner"])
        if own is None:
            continue
        gap = _rects_gap(lb["box"], own) / cell_pt
        if gap > max_gap:
            out.append("%s gap=%.2f格" % (b["owner"], gap))
        foreign = [o for o, band in bands.items()
                   if o != b["owner"] and _box_overlap(lb["box"], band)]
        if foreign:
            out.append("%s in-band=%s" % (b["owner"], ",".join(foreign)))
    return out


def scan_tex(drawing, spec, tex, tag="gscan", diagram_id=None):
    """对给定 drawing+tex 做几何扫描（供变异测试注入篡改后的 tex）。

    B21-5 修补：导线段来自最终 SVG 墨迹（_wire_segments），不再来自 tex 的
    数字坐标解析——锚点式导线（(M1.B) 等）也能被抓。
    v1.7.1 A：新增三条标签 lint（label-on-dot / label-on-wire / label-detached）。
    v1.8.8 S1：`diagram_id="G12"` 的成对顺序判据按“已签字冻结”豁免——
    其 C 的 above-right 对天然 val-above-des，而任务书明令 G12 四顶点与 7 个
    位号一个都不许动（产物逐字节不变），不得靠改图凑绿。
    """
    target = float(spec.get("size_cm") or 9.0)
    info = tc.compile_tikz(tex, tag, target)
    svg_data = oracle.parse_svg(tc._resolve_out(info["svg"]))
    with open(tc._resolve_out(info["tex"]), encoding="utf-8") as fh:
        td = tc.parse_tex(fh.read())
    sidecar, note = tc.build_sidecar(drawing, td, svg_data, info["scale"])
    if sidecar is None:
        return {"ok": False, "error": note,
                "diagonal": [], "label_border": [], "wire_body": 0,
                "lead_orthogonal": [], "terminal_pin": []}
    wires = _wire_segments(svg_data, sidecar, mode="diag")
    wires_ink = _wire_segments(svg_data, sidecar, mode="ink")
    labels = tc.extract_text_labels(tc._resolve_out(info["text_svg"]))
    # v1.7.8：label-on-border 改吃 PDF 逐行字形框（提取精度修复，见
    # check_label_on_border docstring）；text-SVG 提取仍供 label_overlap。
    pdf_labels = _pdf_labels(tc._resolve_out(info["pdf"]))
    diag = check_diagonal(wires)
    wbody = check_wire_through_body(wires, sidecar)
    lborder = check_label_on_border(pdf_labels, sidecar)
    ll_over, bt_over = check_label_overlap(labels, sidecar)
    wbody_2t = check_wire_through_body_2t(wires, sidecar)
    # v1.7.1 A：三条新 lint——口径全部回到**最终墨迹**（退回单③方案甲）：
    #   标签框 = PDF 真实字形外框（pymupdf get_text("dict")，TeX 排出来的
    #   字，含下标/字宽）；导线段/结点圆 = SVG 墨迹。v1.7.1 第一版曾把
    #   wire/detached 换成引擎坐标（_check_on_wire_eng/_check_detached_eng）
    #   来躲 11 张假红——那等于主检查看不见真实墨迹，被验收退回。
    #   label-on-wire 用 wires_ink（符号笔画排除加 0.6 格段长上限——
    #   "节点→引脚"延伸走线不再被字形区吞掉）；diagonal/wbody 保持原版
    #   段集（wires），已验收口径不动。
    ldot = check_label_on_dot(pdf_labels, svg_data, sidecar)
    lwire = check_label_on_wire(pdf_labels, wires_ink)
    ldetach = check_label_detached(pdf_labels, sidecar)
    # v1.7.8 A1/A4：压他人符号本体 + 位号/数值配对——数据源 =
    # sidecar.affine + tex B20L 计划标签 + 引擎 drawing 本体盒。
    b20l = _b20l_svg(tex, drawing, sidecar)
    glyphs = _glyph_rects_svg(drawing, _affine_of(sidecar), sidecar, svg_data)
    _cell_pt = sidecar.get("scale_x") or 0.0
    # v1.7.8 裁定 1（lead）：label-on-glyph 只判**遮挡**（overlap >8%），
    # 不判"相邻"（gap ≥ 0）。用户口径："字挨着图/线属正常，糊成一团才是
    # 错"。故 min_gap_cells 置 0 关闭 gap 分支——8% 阈值一字未动。
    lglyph = check_label_on_glyph(pdf_labels, b20l, glyphs, _cell_pt,
                                  min_gap_cells=0.0)
    lpair = check_label_pair_split(pdf_labels, b20l, glyphs, _cell_pt)
    # v1.8.4：两条新判据（先红后绿；见 MUT-L9 / MUT-L10）
    porder = ([] if diagram_id == "G12" else
              check_pair_order(pdf_labels, b20l, _cell_pt))
    ptex = check_port_tex(b20l)
    lanchor = check_des_anchor(pdf_labels, b20l, glyphs, _cell_pt)
    # v1.13.0 S1：能力 A 的两条机判——端子必须等于同名字形引脚且引线正交。
    lead_bad = check_lead_orthogonal(drawing)
    tpin_bad = check_terminal_pin_coincident(drawing)
    # v1.13.0 S1+：墨迹级判据——字形窗口内的真实笔迹必须轴向、不得穿字形。
    ink_bad = check_glyph_ink_lead(svg_data, sidecar, drawing)
    # v1.14.1 S9：运放极性——反馈输入必须画在 −（上）侧。只读侧车 pins。
    opolar = _ink.opamp_polarity(sidecar)
    return {"ok": not (diag or wbody or lborder or ll_over or bt_over
                       or ldot or lwire or ldetach
                       or lglyph or lpair or porder or ptex or lanchor
                       or lead_bad or tpin_bad or ink_bad
                       or opolar["hits"]),
            "diagonal": [list(s["p1"]) + list(s["p2"]) for s in diag],
            "wire_body": len(wbody),
            "wire_body_2t_warning": len(wbody_2t),
            "label_border": [b[0] for b in lborder],
            "label_overlap": ll_over,
            "block_text_overlap": bt_over,
            # v1.7.1 A 新字段
            "label_on_dot": [b[0] for b in ldot],
            "label_on_wire": [b[0] for b in lwire],
            "label_detached": [b[0] for b in ldetach],
            # v1.7.8 A1/A4 新字段（b20l/affine 供变异按计划位核对命中）
            "label_on_glyph": lglyph,
            "label_pair_split": lpair,
            "pair_order": porder, "port_tex": ptex,
            "des_anchor": lanchor, "cell_pt": _cell_pt,
            "lead_orthogonal": lead_bad, "terminal_pin": tpin_bad,
            "glyph_ink": ink_bad,
            "opamp_polarity": opolar["hits"],
            "b20l": b20l, "affine": sidecar.get("affine"),
            "n_wire_segs": len(wires), "n_labels": len(pdf_labels)}


def scan_one(item_id):
    try:
        # 与 tikz_cases.run_case 同口径：仅 G12 走菱形桥式，其余走 ladder
        # （菱形模板会丢弃 IC/U 多端块，G22 的 7805 因此消失）。
        bs = "diamond" if item_id == "G12" else None
        spec, _el, drawing = tc.build_drawing(item_id, pitch=2.0,
                                              bridge_style=bs)
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)
        if "netlist 为空" in msg or "netlist" in msg:
            # 非原理图（C1-C3 曲线、L6 波形、S1-S4 剖面）：无网表，
            # 任务书规定不参与 TikZ 几何门。
            return {"id": item_id, "ok": True, "na": True,
                    "note": "非原理图（曲线/波形/剖面），不参与几何门",
                    "diagonal": [], "label_border": [], "wire_body": 0}
        return {"id": item_id, "ok": False, "error": msg}
    tex = tc.emit_tikz(drawing, spec)
    r = scan_tex(drawing, spec, tex, "gscan_" + item_id, diagram_id=item_id)
    r["id"] = item_id
    return r


def _scan_safe(cid):
    """单项扫描：异常收敛成行数据（并行池用，不许把异常吞成静默通过）。"""
    try:
        return scan_one(cid)
    except Exception as exc:  # noqa: BLE001
        return {"id": cid, "ok": False, "error": str(exc)}


def scan_all(out_path=None, ids=None):
    """circuitikz 主通道的 34 张几何门（33 OK / 1 XX(G19) / 8 N/A）。

    口径边界（v1.8.1 T3）：本文件量的是 **circuitikz 主通道** 的排版
    （diag/wbody/lborder/lover/btov/dot/wire/detach/glyph/pair），阈值不变。
    `tools/sch_lint.py` 里的 **R13/R26/R27 是 mpl 兼容通道的旧排版存量**
    （标注互叠/压本体/压导线/密度），已在 lint 侧降为 info——**仅 mpl 通道**，
    不参与本门；mpl 只保证拓扑与符号正确，不保证排版（README 已知问题 1）。
    """
    # v1.7.3 T3：34 张串行编译约 16 分钟，是 run_all 的最大单点。各 case 的
    # 输出目录互不相同（gscan_<id>），tectonic 缓存目录只读共享，故按 6
    # 并发预渲染（与 sch_render_golden --gate 同一先例）；打印与 JSON 仍按
    # ALL_IDS 原序输出，结果与串行逐字节一致。
    from concurrent.futures import ThreadPoolExecutor
    ids = list(ids) if ids else ALL_IDS
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(_scan_safe, ids))
    rows = {}
    for cid, row in zip(ids, results):
        rows[cid] = row
        if rows[cid].get("na"):
            print("%-4s N/A  %s" % (cid, rows[cid].get("note", "")))
        else:
            print("%-4s %s  diag=%d wbody=%s lborder=%d lover=%d btov=%d  "
                  "dot=%d wire=%d detach=%d glyph=%d pair=%d porder=%d ptex=%d "
                  "anchor=%d lead=%d tpin=%d ink=%d" %
                  (cid, "OK" if rows[cid].get("ok") else "XX",
                   len(rows[cid].get("diagonal", [])),
                   rows[cid].get("wire_body", "?"),
                   len(rows[cid].get("label_border", [])),
                   len(rows[cid].get("label_overlap", [])),
                   len(rows[cid].get("block_text_overlap", [])),
                   len(rows[cid].get("label_on_dot", [])),
                   len(rows[cid].get("label_on_wire", [])),
                   len(rows[cid].get("label_detached", [])),
                   len(rows[cid].get("label_on_glyph", [])),
                   len(rows[cid].get("label_pair_split", [])),
                   len(rows[cid].get("pair_order", [])),
                   len(rows[cid].get("port_tex", [])),
                   len(rows[cid].get("des_anchor", [])),
                   len(rows[cid].get("lead_orthogonal", [])),
                   len(rows[cid].get("terminal_pin", [])),
                   len(rows[cid].get("glyph_ink", []))))
    if out_path:
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump(rows, fh, ensure_ascii=False, indent=2)
    return rows


def run_mutations():
    """几何门自证能红：
    MUT-GEOM-a 注入数字坐标斜线 → diagonal-wire 红；
    MUT-GEOM-b 把标签挪到块边框上 → label-on-border 红；
    MUT-GEOM-c 注入**锚点式**斜线（\\draw (x,y) -- (M1.B)）→ diagonal-wire 红
      （吃 SVG 墨迹后才抓得住——旧版只解 tex 数字坐标，这条会漏）；
    MUT-GEOM-d 块内注入小字号文字压型号 → block-text-overlap 红。
    MUT-GEOM-e 位号远离所属本体 → des-anchor 红。
    五条都必须红，否则门是放水的。"""
    res = {}
    # ---- MUT-GEOM-a：斜线 ----
    spec, _el, drawing = tc.build_drawing("G22", pitch=2.0,
                                          bridge_style="diamond")
    tex = tc.emit_tikz(drawing, spec)
    inj = "\n  \\draw (0.5000, -0.5000) -- (2.5000, -2.5000);\n"
    mutated = tex.replace("\\end{circuitikz}", inj + "\\end{circuitikz}")
    r = scan_tex(drawing, spec, mutated, "mut_diag")
    res["MUT-GEOM-a"] = {"ok": len(r.get("diagonal", [])) > 0,
                         "diagonal": len(r.get("diagonal", []))}
    # ---- MUT-ORTH：把一条真实导线的端点 y 挪 0.3 格 → 发射端必 raise ----
    # S5.3b（lead）：G26 的 net3 斜线是真实回归；布局端修复之外，发射端
    # `_assert_wire_runs_orthogonal` 必须把它当编译错误（点名 net 与坐标）。
    try:
        _ospec, _oel, _odraw = tc.build_drawing("G26", pitch=2.0,
                                                bridge_style=None)
        _ow = None
        for _i, (_pts, _net, _own) in enumerate(_odraw.get("wires") or []):
            if len(_pts) >= 2:
                _ow = (_i, _net, _own)
                break
        if _ow is None:
            res["MUT-ORTH"] = {"ok": False, "note": "G26 无导线"}
        else:
            _i, _net, _own = _ow
            _pts = [list(p) for p in _odraw["wires"][_i][0]]
            _a, _b = _pts[-2], _pts[-1]
            if abs(_a[1] - _b[1]) < 1e-6:      # 末段水平 → 挪 y
                _pts[-1][1] += 0.3
            else:                              # 末段竖直 → 挪 x
                _pts[-1][0] += 0.3
            _odraw["wires"][_i] = ([tuple(p) for p in _pts], _net, _own)
            try:
                tc.emit_tikz(_odraw, _ospec)
                res["MUT-ORTH"] = {"ok": False,
                                   "note": "非轴段未被发射端抓住（net %s）"
                                           % _net}
            except ValueError as _exc:
                res["MUT-ORTH"] = {
                    "ok": "非轴对齐" in str(_exc),
                    "detail": str(_exc)[:120]}
    except Exception as _exc:              # 变异自身出错也必须红
        res["MUT-ORTH"] = {"ok": False, "error": str(_exc)[:120]}
    # ---- MUT-GEOM-c：锚点式斜线（真实病态形态）----
    spec, _el, drawing = tc.build_drawing("G1", pitch=2.0,
                                          bridge_style=None)
    tex = tc.emit_tikz(drawing, spec)
    tname = None
    for b in drawing.get("blocks", []):
        if b.get("type") in ("Q", "M", "J"):
            tname = b["name"]
            break
    if tname is None:
        res["MUT-GEOM-c"] = {"ok": False, "note": "G1 无晶体管块"}
    else:
        inj = ("\n  \\draw (0.5000, -0.5000) -- (%s.B);\n" % tname)
        mutated = tex.replace("\\end{circuitikz}", inj + "\\end{circuitikz}")
        r = scan_tex(drawing, spec, mutated, "mut_diag_anchor")
        res["MUT-GEOM-c"] = {"ok": len(r.get("diagonal", [])) > 0,
                             "diagonal": len(r.get("diagonal", [])),
                             "anchor": tname + ".B"}
    # ---- MUT-GEOM-d：块内叠字 ----
    spec, _el, drawing = tc.build_drawing("G22", pitch=2.0,
                                          bridge_style=None)
    tex = tc.emit_tikz(drawing, spec)
    # G22 块宽自适应后中心在 tex (10.0,-2)：在型号文字正中钉一条 tiny
    # 文字 → 与 10pt 型号同基线、x 交叠 → block-text-overlap。
    inj = "\n  \\node[font=\\tiny] at (10.0000, -2.0000) {ZZ};\n"
    mutated = tex.replace("\\end{circuitikz}", inj + "\\end{circuitikz}")
    r = scan_tex(drawing, spec, mutated, "mut_btov")
    res["MUT-GEOM-d"] = {"ok": len(r.get("block_text_overlap", [])) +
                         len(r.get("label_overlap", [])) > 0,
                         "block_text_overlap": r.get("block_text_overlap"),
                         "label_overlap": r.get("label_overlap")}
    # ---- MUT-GEOM-b：框上标签 ----
    spec, _el, drawing = tc.build_drawing("G25", pitch=2.0,
                                          bridge_style="diamond")
    tex = tc.emit_tikz(drawing, spec)
    # 注入点从当前 drawing 实测算（不写死旧 frame）：取 G25 的块矩形上边框
    # 中点，落一条小字标签 → label-on-border 必红并点名。
    _blk = next((b for b in drawing.get("blocks", [])
                 if b.get("rect")), None)
    if _blk is None:
        res["MUT-GEOM-b"] = {"ok": False, "note": "G25 无块矩形"}
    else:
        _x0, _y0 = tc.labels_layer.engine_to_tikz_frame(drawing)
        _r = _blk["rect"]
        _cx = (_r[0] + _r[2]) / 2.0
        _txy = (_cx - _x0, -(_r[1] - _y0))
        inj = ("\n  \\node[font=\\small] at (%.4f, %.4f) {BORDERLABEL};\n"
               % _txy)
        mutated = tex.replace("\\end{circuitikz}", inj + "\\end{circuitikz}")
        r = scan_tex(drawing, spec, mutated, "mut_lborder")
        res["MUT-GEOM-b"] = {"ok": len(r.get("label_border", [])) > 0,
                             "label_border": r.get("label_border"),
                             "at": [round(_txy[0], 2), round(_txy[1], 2)]}
    # ---- v1.7.1 A：三条新 lint 变异（合成式注入，不依赖 drawing 坐标）----
    # 变异注入的额外 \draw/\node 不在引擎 drawing 里，scan_tex 已改用引擎坐标，
    # 所以这里直接走**完整 SVG 检查**（compile → parse → check），绕过 scan_tex。
    # MUT-L1：label 压 junction 圆心 → label_on_dot 必须红
    spec, _el, drawing = tc.build_drawing("G1", pitch=2.0, bridge_style=None)
    tex = tc.emit_tikz(drawing, spec)
    # v1.13.0 S1：注入点不再写死 (6,-6)——布局行位一变，标签就落进别家
    # "10kΩ" 文本框里被合并（实测成 "1D0kΩ"），判据看不到独立标签 → 假绿。
    # 改为钉在 drawing 自带的接地轨 junction 上（该点必有实心圆）。
    _l1_x0, _l1_y0 = tc.labels_layer.engine_to_tikz_frame(drawing)
    _l1_tap = drawing["gnd_taps"][0]
    inj_l1 = ("\n  \\node[font=\\tiny] at (%.4f, %.4f) {D};\n"
              % (_l1_tap[0] - _l1_x0, -(_l1_tap[1] - _l1_y0)))
    mutated = tex.replace("\\end{circuitikz}", inj_l1 + "\\end{circuitikz}")
    _tgt = float(spec.get("size_cm") or 9.0)
    _info = tc.compile_tikz(mutated, "mut_ldot", _tgt)
    _sd = oracle.parse_svg(tc._resolve_out(_info["svg"]))
    with open(tc._resolve_out(_info["tex"]), encoding="utf-8") as _fh:
        _td = tc.parse_tex(_fh.read())
    _sc, _ = tc.build_sidecar(drawing, _td, _sd, _info["scale"])
    _lbls = tc.extract_text_labels(tc._resolve_out(_info["text_svg"]))
    _wrs = _wire_segments(_sd, _sc)
    res["MUT-L1"] = {"ok": len(check_label_on_dot(_lbls, _sd, _sc)) > 0,
                     "label_on_dot": check_label_on_dot(_lbls, _sd, _sc)}
    # MUT-L2：label 压导线正中 → label_on_wire 必须红
    tex = tc.emit_tikz(drawing, spec)
    inj_l2 = ("\n  \\draw (6.0000, -8.0000) -- (10.0000, -8.0000);\n"
              "  \\node[font=\\small] at (8.0000, -8.0000) {WIRE};\n")
    mutated = tex.replace("\\end{circuitikz}", inj_l2 + "\\end{circuitikz}")
    _info2 = tc.compile_tikz(mutated, "mut_lwire", _tgt)
    _sd2 = oracle.parse_svg(tc._resolve_out(_info2["svg"]))
    with open(tc._resolve_out(_info2["tex"]), encoding="utf-8") as _fh2:
        _td2 = tc.parse_tex(_fh2.read())
    _sc2, _ = tc.build_sidecar(drawing, _td2, _sd2, _info2["scale"])
    _lbls2 = tc.extract_text_labels(tc._resolve_out(_info2["text_svg"]))
    _wrs2 = _wire_segments(_sd2, _sc2)
    res["MUT-L2"] = {"ok": len(check_label_on_wire(_lbls2, _wrs2)) > 0,
                     "label_on_wire": check_label_on_wire(_lbls2, _wrs2)}
    # MUT-L3：label 甩到 3 格外 → label_detached 必须红
    tex = tc.emit_tikz(drawing, spec)
    inj_l3 = "\n  \\node[font=\\small] at (20.0000, -20.0000) {FAR};\n"
    mutated = tex.replace("\\end{circuitikz}", inj_l3 + "\\end{circuitikz}")
    _info3 = tc.compile_tikz(mutated, "mut_ldetach", _tgt)
    _sd3 = oracle.parse_svg(tc._resolve_out(_info3["svg"]))
    with open(tc._resolve_out(_info3["tex"]), encoding="utf-8") as _fh3:
        _td3 = tc.parse_tex(_fh3.read())
    _sc3, _ = tc.build_sidecar(drawing, _td3, _sd3, _info3["scale"])
    _lbls3 = tc.extract_text_labels(tc._resolve_out(_info3["text_svg"]))
    res["MUT-L3"] = {"ok": len(check_label_detached(_lbls3, _sc3)) > 0,
                     "label_detached": check_label_detached(_lbls3, _sc3)}
    # ---- v1.7.4：MUT-L4 把现有位号平移到长轨正中（盲区最深点）----
    # 长轨从标签中间穿过时标签框只占线段长度 3-5%，旧五点采样（t=0.15/
    # 0.30/0.50/0.70/0.85）五个采样点全部落在框外 → 恒绿；Liang-Barsky
    # 真几何求交必红。这是 G4 反向自证的靶子：把实现换回五点采样，
    # MUT-L4 必须"变绿"（ok=False）。t 取 0.60（0.50/0.70 两个采样点
    # 之间的最深盲区）——t=0.50 恰是旧算法的采样点，放那里旧算法反而
    # 看得见，反向自证不成立。
    spec, _el, drawing = tc.build_drawing("G1", pitch=2.0, bridge_style=None)
    tex = tc.emit_tikz(drawing, spec)
    _x0, _y0 = tc.labels_layer.engine_to_tikz_frame(drawing)
    _ys = [p[1] for pts, _n, _o in tc.labels_layer.wire_segments_segments(drawing)
           for p in pts]
    _xt = min(p[0] for pts, _n, _o in
              tc.labels_layer.wire_segments_segments(drawing)
              for p in pts) - _x0 - 0.4          # 内容左缘外 0.4 格
    _y_top = 0.5                                  # tikz y 向上，内容顶 = 0
    _y_bot = -(_ys and (max(_ys) - _y0) or 6.0) - 0.5
    _ty = _y_top + (_y_bot - _y_top) * 0.60
    _inj_rail = "\n  \\draw (%.4f, %.4f) -- (%.4f, %.4f);\n" % (
        _xt, _y_top, _xt, _y_bot)
    _l4_line = None
    for _ln in tex.splitlines():
        if "% B20L owner=R2 kind=des" in _ln:
            _l4_line = _ln
            break
    if _l4_line is None:
        res["MUT-L4"] = {"ok": False, "note": "G1 无 R2 位号标签"}
    else:
        _new_line = re.sub(r"at \([-\d.]+, [-\d.]+\)",
                           "at (%.4f, %.4f)" % (_xt, _ty), _l4_line)
        _mutated = tex.replace(_l4_line, _new_line).replace(
            "\\end{circuitikz}", _inj_rail + "\\end{circuitikz}")
        _r = scan_tex(drawing, spec, _mutated, "mut_l4")
        res["MUT-L4"] = {"ok": len(_r.get("label_on_wire", [])) > 0,
                         "label_on_wire": _r.get("label_on_wire"),
                         "moved": "R2.des -> rail(%.2f, %.2f) t=0.60"
                                  % (_xt, _ty)}
    # ---- v1.7.4：MUT-L5 长线穿电阻本体正中 → wire-through-body 必须红 ----
    # 无连接点的长线横穿 R2（两端件）符号区正中：check_wire_through_body_2t
    # （线穿本体判据的器件口径）必须计数，且注入线自身出现在穿越清单里。
    spec, _el, drawing = tc.build_drawing("G1", pitch=2.0, bridge_style=None)
    tex = tc.emit_tikz(drawing, spec)
    _r2 = next((d for d in drawing.get("devices", []) if d["name"] == "R2"),
               None)
    if _r2 is None:
        res["MUT-L5"] = {"ok": False, "note": "G1 无 R2"}
    else:
        _x0, _y0 = tc.labels_layer.engine_to_tikz_frame(drawing)
        _bc = ((min(_r2["body_rect"][0], _r2["body_rect"][2])
                + max(_r2["body_rect"][0], _r2["body_rect"][2])) / 2.0,
               (min(_r2["body_rect"][1], _r2["body_rect"][3])
                + max(_r2["body_rect"][1], _r2["body_rect"][3])) / 2.0)
        _tx, _ty5 = _bc[0] - _x0, -(_bc[1] - _y0)
        _inj5 = "\n  \\draw (%.4f, %.4f) -- (%.4f, %.4f);\n" % (
            _tx - 2.0, _ty5, _tx + 2.0, _ty5)
        _mutated = tex.replace("\\end{circuitikz}",
                               _inj5 + "\\end{circuitikz}")
        _tgt5 = float(spec.get("size_cm") or 9.0)
        _info5 = tc.compile_tikz(_mutated, "mut_l5", _tgt5)
        _sd5 = oracle.parse_svg(tc._resolve_out(_info5["svg"]))
        with open(tc._resolve_out(_info5["tex"]), encoding="utf-8") as _fh5:
            _td5 = tc.parse_tex(_fh5.read())
        _sc5, _ = tc.build_sidecar(drawing, _td5, _sd5, _info5["scale"])
        _wrs5 = _wire_segments(_sd5, _sc5, mode="diag")
        _hits5 = check_wire_through_body_2t(_wrs5, _sc5)
        # 命中核对：注入线（水平、过 R2 本体中心）出现在穿越清单里，
        # 且穿的正是 R2 的符号区——红在 wire-through-body 判据上。
        _r2_pts = [(p["x"], p["y"]) for p in (_sc5.get("pins") or [])
                   if p.get("name") == "R2"]
        _r2_glyph = None
        if len(_r2_pts) >= 2:
            _cell = _sc5.get("scale_x") or 1.0
            _margin = 0.5 * _cell
            _gx = [q[0] for q in _r2_pts]
            _gy = [q[1] for q in _r2_pts]
            _r2_glyph = [min(_gx) - _margin, min(_gy) - _margin,
                         max(_gx) - min(_gx) + 2 * _margin,
                         max(_gy) - min(_gy) + 2 * _margin]
        _hit5 = False
        if _r2_glyph is not None:
            for h in _hits5:
                if abs(h[1][1] - h[0][1]) > 1e-6:
                    continue                      # 只认水平穿越段
                if all(abs(a - b) < 1.5 for a, b in zip(h[2], _r2_glyph)):
                    _hit5 = True
                    break
        res["MUT-L5"] = {"ok": len(_hits5) >= 1 and _hit5,
                         "wire_body_2t": len(_hits5),
                         "injected": [round(_tx - 2.0, 2), round(_ty5, 2),
                                      round(_tx + 2.0, 2), round(_ty5, 2)]}

    # ---- v1.7.8 A1：MUT-L6 把 G14 的 3.3kΩ 挪到 G₁ 菱形正中 ----
    # label-on-glyph 必须红（旧八项对此恒盲：G14 的 3.3kΩ 印在菱形正中
    # 是真实交付缺陷）。命中核对：红在 RC×G1 的 overlap 上。
    spec, _el, drawing = tc.build_drawing("G14", pitch=2.0, bridge_style=None)
    tex = tc.emit_tikz(drawing, spec)
    _g1 = next((d for d in drawing.get("devices", []) if d["name"] == "G1"),
               None)
    _l6_line = None
    for _ln in tex.splitlines():
        if "% B20L owner=RC kind=val" in _ln:
            _l6_line = _ln
            break
    if _g1 is None or _l6_line is None:
        res["MUT-L6"] = {"ok": False, "note": "G14 无 G1 或无 RC.val 标签"}
    else:
        _x0, _y0 = tc.labels_layer.engine_to_tikz_frame(drawing)
        _gb = _g1["body_rect"]
        _gcx = (min(_gb[0], _gb[2]) + max(_gb[0], _gb[2])) / 2.0
        _gcy = (min(_gb[1], _gb[3]) + max(_gb[1], _gb[3])) / 2.0
        _new_line = re.sub(r"at \([-\d.]+, [-\d.]+\)",
                           "at (%.4f, %.4f)" % (_gcx - _x0, -(_gcy - _y0)),
                           _l6_line)
        _mutated = tex.replace(_l6_line, _new_line)
        _r = scan_tex(drawing, spec, _mutated, "mut_l6")
        _hit6 = any(t[0] and "3.3" in str(t[0]) and t[2] == "G1"
                    for t in _r.get("label_on_glyph", []))
        res["MUT-L6"] = {"ok": len(_r.get("label_on_glyph", [])) >= 1 and _hit6,
                         "label_on_glyph": _r.get("label_on_glyph"),
                         "moved": "RC.val -> G1 body center"}

    # ---- v1.7.8 A2：MUT-L7 把 G15 的 −6V 平移贴上竖轨 ----
    # check_label_on_wire 新口径（绝对 1.0pt 内缩）必须红：旧 15% 相对内缩
    # 对"擦首末字符外缘"恒盲。命中核对：红的是 −6V（owner=VEE）的框。
    spec, _el, drawing = tc.build_drawing("G15", pitch=2.0, bridge_style=None)
    tex = tc.emit_tikz(drawing, spec)
    _l7_line = None
    for _ln in tex.splitlines():
        if "% B20L owner=VEE kind=val" in _ln:
            _l7_line = _ln
            break
    if _l7_line is None:
        res["MUT-L7"] = {"ok": False, "note": "G15 无 VEE val（−6V）标签"}
    else:
        _m7 = re.search(r"at \(([-\d.]+), ([-\d.]+)\)", _l7_line)
        _lx, _ly = float(_m7.group(1)), float(_m7.group(2))
        # 找最近的竖直长走线（引擎坐标），把标签中心移到它的 x 上
        _x0, _y0 = tc.labels_layer.engine_to_tikz_frame(drawing)
        _vsegs = []
        for pts, _n, _o in tc.labels_layer.wire_segments_segments(drawing):
            for a, b in zip(pts, pts[1:]):
                if abs(a[0] - b[0]) <= 1e-6 and abs(a[1] - b[1]) > 0.8:
                    _vsegs.append((a[0], min(a[1], b[1]), max(a[1], b[1])))
        _ex = _lx + _x0          # tikz x → engine x
        _ey = _y0 - _ly          # tikz y → engine y（y_t = -(y - y0)）
        # v1.13.0 S1：只挑**纵向覆盖标签中心**的竖走线——否则标签只是
        # 换了 x 但 y 落在走线端点之外，label_on_wire 天然看不到（假绿）。
        _cover = [s for s in _vsegs if s[1] - 0.2 <= _ey <= s[2] + 0.2]
        _cand = min(_cover, key=lambda s: abs(s[0] - _ex)) if _cover else None
        if _cand is None:
            res["MUT-L7"] = {"ok": False, "note": "G15 无竖直长走线"}
        else:
            _rail_x = _cand[0] - _x0
            _mutated = tex.replace(_l7_line, re.sub(
                r"at \([-\d.]+, [-\d.]+\)",
                "at (%.4f, %s)" % (_rail_x, _m7.group(2)), _l7_line))
            # v1.7.8：自建编译产物（MUT-L5 同模式）——label_on_wire 的
            # scan_tex 返回只含文本，命中核对需要框 + B20L 计划位
            _tgt7 = float(spec.get("size_cm") or 9.0)
            _info7 = tc.compile_tikz(_mutated, "mut_l7", _tgt7)
            _sd7svg = oracle.parse_svg(tc._resolve_out(_info7["svg"]))
            with open(tc._resolve_out(_info7["tex"]), encoding="utf-8") as fh7:
                _td7 = tc.parse_tex(fh7.read())
            _sc7, _ = tc.build_sidecar(drawing, _td7, _sd7svg, _info7["scale"])
            _lbl7 = _pdf_labels(tc._resolve_out(_info7["pdf"]))
            _wrs7 = _wire_segments(_sd7svg, _sc7, mode="ink")
            _lwire7 = check_label_on_wire(_lbl7, _wrs7)
            _b20l7 = _b20l_svg(_mutated, drawing, _sc7)
            _vee = next((b for b in _b20l7
                         if b["owner"] == "VEE" and b["kind"] == "val"), None)
            _hit7 = False
            if _vee is not None:
                for t in _lwire7:
                    bx = t[1]
                    _cx = (bx[0] + bx[2]) / 2.0
                    _cy = (bx[1] + bx[3]) / 2.0
                    if math.hypot(_cx - _vee["c"][0],
                                  _cy - _vee["c"][1]) < 25.0:
                        _hit7 = True
                        break
            res["MUT-L7"] = {"ok": len(_lwire7) >= 1 and _hit7,
                             "label_on_wire": [t[0] for t in _lwire7],
                             "moved": "val -> rail x=%.2f" % _rail_x}

    # ---- v1.7.8 A4：MUT-L8 把 G1 的 R2.val 挪开 1 格 → pair-split 红 ----
    # v1.8.4：原"中心对称到本体对面"的落点会被 standalone 裁掉（标签不出现在
    # PDF 里 → 假绿）。改成从位号位置下移 1 格：必在页面内、距本体 >0.55 格。
    spec, _el, drawing = tc.build_drawing("G1", pitch=2.0, bridge_style=None)
    tex = tc.emit_tikz(drawing, spec)
    _l8_line = None
    _l8_des = None
    for _ln in tex.splitlines():
        if "% B20L owner=R2 kind=val" in _ln:
            _l8_line = _ln
        elif "% B20L owner=R2 kind=des" in _ln:
            _l8_des = _ln
    if _l8_line is None or _l8_des is None:
        res["MUT-L8"] = {"ok": False, "note": "G1 无 R2 des/val 标签"}
    else:
        _m8 = re.search(r"at \(([-\d.]+), ([-\d.]+)\)", _l8_des)
        _tx8, _ty8 = float(_m8.group(1)), float(_m8.group(2))
        _mutated = tex.replace(_l8_line, re.sub(
            r"at \([-\d.]+, [-\d.]+\)",
            "at (%.4f, %.4f)" % (_tx8, _ty8 - 1.0), _l8_line))
        _r = scan_tex(drawing, spec, _mutated, "mut_l8")
        _hit8 = any(t[0] == "R2" for t in _r.get("label_pair_split", []))
        res["MUT-L8"] = {"ok": len(_r.get("label_pair_split", [])) >= 1
                         and _hit8,
                         "label_pair_split": _r.get("label_pair_split"),
                         "moved": "R2.val -> des 下方 1 格"}

    # ---- v1.8.4 A：MUT-L9 把 G19 的 R2b des/val 的 y 互换 → pair_order 红 ----
    spec, _el, drawing = tc.build_drawing("G19", pitch=2.0, bridge_style=None)
    tex = tc.emit_tikz(drawing, spec)
    _d9 = next((ln for ln in tex.splitlines()
                if "% B20L owner=R2b kind=des" in ln), None)
    _v9 = next((ln for ln in tex.splitlines()
                if "% B20L owner=R2b kind=val" in ln), None)
    if _d9 is None or _v9 is None:
        res["MUT-L9"] = {"ok": False, "note": "G19 无 R2b des/val"}
    else:
        _my = re.compile(r"at \(([-\d.]+), ([-\d.]+)\)")

        def _swap_y(line, y):
            return _my.sub(lambda m: "at (%s, %.4f)" % (m.group(1), y), line)

        _yd = float(_my.search(_d9).group(2))
        _yv = float(_my.search(_v9).group(2))
        _mut9 = tex.replace(_d9, _swap_y(_d9, _yv)).replace(
            _v9, _swap_y(_v9, _yd))
        _r9 = scan_tex(drawing, spec, _mut9, "mut_l9")
        res["MUT-L9"] = {"ok": any("R2b" in x for x in _r9.get("pair_order", [])),
                         "pair_order": _r9.get("pair_order")}

    # ---- v1.8.4 B：MUT-L10 把 Vin2 位号的 \mathrm 下标拆回连排 → port_tex 红 ----
    spec, _el, drawing = tc.build_drawing("G19", pitch=2.0, bridge_style=None)
    tex = tc.emit_tikz(drawing, spec)
    _flat = tex.replace("V_{\\mathrm{in2}}", "Vin_{2}")
    _r10 = scan_tex(drawing, spec, _flat, "mut_l10")
    res["MUT-L10"] = {"ok": any(x.startswith("Vin2") for x in _r10.get("port_tex", [])),
                      "port_tex": _r10.get("port_tex")}

    # ---- MUT-Z5 并入 runner（v1.7.8）：wire-through-body-2t 的合成变异
    # 此前游离在 --mutations 之外——几何门变异总数 9+L6/L7/L8=12，任务书
    # 口径 ≥13，Z5 本就是真变异，并入后 13 全红。----
    res["MUT-Z5"] = {"ok": run_mutation_2t()}
    # ---- MUT-GEOM-e：位号远离所属本体 → des-anchor 红 ----
    _gly = [("U1", [100.0, 0.0, 150.0, 20.0])]
    _near = check_des_anchor(
        [{"box": [100.0, 25.0, 110.0, 35.0], "text": "U1"}],
        [{"owner": "U1", "kind": "des", "anchor": "below",
          "c": (105.0, 30.0), "text": "$U_1$"}], _gly, 20.0)
    _far = check_des_anchor(
        [{"box": [0.0, 0.0, 10.0, 10.0], "text": "U1"}],
        [{"owner": "U1", "kind": "des", "anchor": "above",
          "c": (5.0, 5.0), "text": "$U_1$"}], _gly, 20.0)
    res["MUT-GEOM-e"] = {"ok": bool(_far) and not _near,
                         "near": _near, "far": _far}

    # ---- v1.13.0 S1：MUT-A1 把端子斜挪半格 → lead-orthogonal 必红并点名 ----
    spec, _el, drawing = tc.build_drawing("G13", pitch=2.0, bridge_style=None)
    _a1_blk = next((b for b in drawing.get("blocks", [])
                    if b.get("type") in GLYPH_TERMINAL_TYPES), None)
    if _a1_blk is None:
        res["MUT-A1"] = {"ok": False, "note": "G13 无三端管块"}
    else:
        _bad = check_lead_orthogonal(drawing)
        _pin = next(iter(_a1_blk["terminals"]))
        _tp = _a1_blk["terminals"][_pin]
        _a1_blk["terminals"][_pin] = (_tp[0] + 0.5, _tp[1] + 0.5)
        _bad_mut = check_lead_orthogonal(drawing)
        _a1_blk["terminals"][_pin] = _tp
        res["MUT-A1"] = {
            "ok": (not _bad) and any(x["designator"] == _a1_blk["name"]
                                     for x in _bad_mut),
            "clean": len(_bad),
            "mutated": [x["detail"] for x in _bad_mut]}

    # ---- v1.13.0 S1：MUT-A2 把端子平移到字形引脚之外 → tpin 必红并点名 ----
    spec, _el, drawing = tc.build_drawing("G13", pitch=2.0, bridge_style=None)
    _a2_blk = next((b for b in drawing.get("blocks", [])
                    if b.get("type") in GLYPH_TERMINAL_TYPES), None)
    if _a2_blk is None:
        res["MUT-A2"] = {"ok": False, "note": "G13 无三端管块"}
    else:
        _clean = check_terminal_pin_coincident(drawing)
        _pin2 = next(iter(_a2_blk["terminals"]))
        _tp2 = _a2_blk["terminals"][_pin2]
        _a2_blk["terminals"][_pin2] = (_tp2[0], _tp2[1] + 1.0)
        _mut2 = check_terminal_pin_coincident(drawing)
        _a2_blk["terminals"][_pin2] = _tp2
        res["MUT-A2"] = {
            "ok": (not _clean) and any(x["designator"] == _a2_blk["name"]
                                       and x["pin"] == _pin2 for x in _mut2),
            "clean": len(_clean),
            "mutated": [x["detail"] for x in _mut2]}

    # ---- v1.14.0 S5.3d：MUT-A3' 墨迹级注入（P0 后锚点表单一真源，
    # 改表会 grid/emit 一起动 → 旧变异构造上无法复现）。改为从 G2 的
    # 字形盒算出坐标，直接往 tex 注入一条穿过盒的 \draw；注入必须真的
    # 改变 tex（相同即 raise，不许死变异伪装绿）。
    _a3spec, _a3el, _a3draw = tc.build_drawing("G2", pitch=2.0,
                                               bridge_style=None)
    _a3blk = next((b for b in _a3draw.get("blocks", [])
                   if str(b.get("name", "")).startswith("M")), None)
    _a3clean = tc.emit_tikz(_a3draw, _a3spec)
    if _a3blk is None or not _a3blk.get("glyph_center"):
        res["MUT-A3"] = {"ok": False, "note": "G2 无 M 块字形"}
    else:
        _x0, _y0 = tc.labels_layer.engine_to_tikz_frame(_a3draw)
        _gc = _a3blk["glyph_center"]
        _cxy = (_gc[0] - _x0, -(_gc[1] - _y0))
        _inj3 = ("\n  \\draw (%.4f, %.4f) -- (%.4f, %.4f);\n"
                 % (_cxy[0] - 0.8, _cxy[1], _cxy[0] + 0.8, _cxy[1]))
        _a3mut = _a3clean.replace("\\end{circuitikz}",
                                  _inj3 + "\\end{circuitikz}")
        if _a3mut == _a3clean:
            raise AssertionError("MUT-A3' 注入未改变 tex（死变异）")
        _r3 = scan_tex(_a3draw, _a3spec, _a3mut, "mut_a3")
        _ink3 = _r3.get("glyph_ink") or []
        res["MUT-A3"] = {
            "ok": any(str(x.get("designator", "")).startswith("M")
                      for x in _ink3), "glyph_ink": _ink3}

    # ---- v1.14.0 S5.3d：MUT-A4' 只改发射端 mirror（不动锚点表）----
    # 表单一真源后，"改 NATIVE_C_DOWN"会 grid 一起翻，端子跟着动 → 永远绿。
    # 这里只翻 emit 的 mirror：tex 多出 yscale=-1，端子坐标一字不动。
    _c18spec, _c18el, _c18draw = tc.build_drawing("G18", pitch=2.0,
                                                 bridge_style=None)
    _clean18tex = tc.emit_tikz(_c18draw, _c18spec)
    _clean18 = scan_tex(_c18draw, _c18spec, _clean18tex, "mut_a4_clean")
    _a4mut_tex = None
    import tikz_emit as _te
    try:
        _te._MUT_MIRROR_FLIP = True
        _a4mut_tex = tc.emit_tikz(_c18draw, _c18spec)
    finally:
        _te._MUT_MIRROR_FLIP = False
    if _a4mut_tex == _clean18tex:
        raise AssertionError("MUT-A4' 注入未改变 tex（死变异）")
    _r4 = scan_tex(_c18draw, _c18spec, _a4mut_tex, "mut_a4")
    _ink4 = _r4.get("glyph_ink") or []
    import tikz_tex_flip_cases as _flip
    _x0, _y0 = tc.labels_layer.engine_to_tikz_frame(_c18draw)
    _terms = {str(b.get("name")): {
        str(k): (p[0] - _x0, -(p[1] - _y0))
        for k, p in (b.get("terminals") or {}).items()}
        for b in _c18draw.get("blocks") or []}
    _flip_hits = _flip.scan_tex_flip(_a4mut_tex, _terms)
    _flip_clean = _flip.scan_tex_flip(_clean18tex, _terms)
    res["MUT-A4"] = {
        "ok": not _flip_clean and any(h[0] == "QP" for h in _flip_hits),
        "clean": _flip_clean,
        "glyph_ink": _ink4,
        "flip": _flip_hits}
    # ---- v1.13.0 S1：MUT-L11（原编号 L9 已被 pair_order 占用）
    # PAIR_GAP_PT=0（对内间距归零）→ P3 的 des|val 渲染框必须相压转红。
    # 这条钉住"间距是物理契约"这个前提：把配额拆回去（0 格）门必须响。
    import schematic_labels as _ll
    import schematic_v2 as _v2
    import schematic_grid as _grid
    import schematic_real_problems as _rp
    _p3spec = json.loads(json.dumps(dict(_rp.build_specs())["P3_two_stage_ce"]["spec"]))
    _p3draw = _grid.embed(_v2.parse_netlist(_p3spec), _p3spec,
                          pitch=2.0, bridge_style=None)
    _old_gap_pt = _ll.PAIR_GAP_PT
    try:
        # v1.14.1（lead 裁定）：叠字判据改成"重叠率 >50% 才红"。间距归零
        # 只是贴边（重叠率 <50%，info）；要证明门有牙，必须造真叠字——
        # 把对内间距压成 -20pt，val 整行压进 des → 重叠率必 >50%。
        _ll.PAIR_GAP_PT = -20.0
        _r11 = scan_tex(_p3draw, _p3spec, tc.emit_tikz(_p3draw, _p3spec), "mut_l11")
    finally:
        _ll.PAIR_GAP_PT = _old_gap_pt
    _ov11 = _r11.get("label_overlap") or []
    res["MUT-L11"] = {"ok": len(_ov11) > 0, "label_overlap": _ov11,
                      "note": "PAIR_GAP_PT=-20pt（val 压进 des >50%）→ 必红"}
    # ---- v1.14.1 S9：MUT-A6 运放极性（死变异防护：tex 必须真的变）----
    _env_key = "SCHEMATIC_MUT_OPAMP_POLARITY"
    _old_env = os.environ.get(_env_key)
    try:
        _sp0, _el0, _d0 = tc.build_drawing("G26", pitch=2.0)
        _tex0 = tc.emit_tikz(_d0, _sp0)
        _b0 = next((b for b in _d0.get("blocks") or []
                    if b.get("name") == "U1"), {})
        os.environ[_env_key] = "keep"
        _sp1, _el1, _d1 = tc.build_drawing("G26", pitch=2.0)
        _tex1 = tc.emit_tikz(_d1, _sp1)
        _b1 = next((b for b in _d1.get("blocks") or []
                    if b.get("name") == "U1"), {})
        _r26 = scan_one("G26")
        _h26 = _r26.get("opamp_polarity") or []
        _t0 = _b0.get("terminals") or {}
        _t1 = _b1.get("terminals") or {}
        _yswapped = bool(
            _t0 and _t1
            and _t0["in1"][1] > _t0["in2"][1]
            and _t1["in1"][1] < _t1["in2"][1])
        res["MUT-A6-keep-G26"] = {
            "ok": bool(_h26) and any("U1" in str(h.get("block")) for h in _h26)
                  and (_tex1 != _tex0) and _yswapped,
            "hits": _h26, "tex_changed": _tex1 != _tex0,
            "y_swapped": _yswapped,
            "note": "keep 必须让 G26.U1 红且 tex 真变（防 MUT-A3/A4 死变异）"}
        os.environ[_env_key] = "swap"
        _r8 = scan_one("G8")
        _h8 = _r8.get("opamp_polarity") or []
        res["MUT-A6-swap-G8"] = {
            "ok": bool(_h8),
            "hits": _h8,
            "note": "强制 swap 必须让 G8（反馈在 in1）变红"}
    finally:
        if _old_env is None:
            os.environ.pop(_env_key, None)
        else:
            os.environ[_env_key] = _old_env

    return res


def run_mutation_2t():
    """MUT-Z5：合成"器件符号区 + 一条无连接点穿越线"，wire-through-body-2t 必计数。"""
    sidecar = {"pins": [{"name": "R1", "x": 100.0, "y": 100.0},
                        {"name": "R1", "x": 100.0, "y": 180.0}],
               "scale_x": 50.0}
    through = {"p1": (40.0, 140.0), "p2": (160.0, 140.0)}   # 横穿 R1 符号区中部
    hits = check_wire_through_body_2t([through], sidecar)
    own_lead = {"p1": (100.0, 60.0), "p2": (100.0, 100.0)}  # 自己的引线（端点在区上）
    hits_own = check_wire_through_body_2t([own_lead], sidecar)
    ok = len(hits) >= 1 and len(hits_own) == 0
    print("MUT-Z5 wire-through-body-2t：穿越计数=%d（≥1 必须），自身引线误报=%d（必须 0）→ %s"
          % (len(hits), len(hits_own), "PASS" if ok else "FAIL"))
    return ok



if __name__ == "__main__":
    import sys as _sys
    argv = [a for a in _sys.argv[1:] if not a.startswith("--")]
    if "--mutations" in _sys.argv:
        res = run_mutations()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        ok = all(v["ok"] for v in res.values())
        print("== MUTATIONS:", "PASS" if ok else "FAIL", "==")
        _sys.exit(0 if ok else 1)
    scan_all(os.path.join(ROOT, "test", "out", "b21", "geom-scan.json"),
             ids=argv or None)
