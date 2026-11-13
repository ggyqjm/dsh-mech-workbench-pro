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
import tikz_cases as tc  # noqa: E402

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
    不是可见边框线，标签在其体内属正常摆放，不抓。"""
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
      - 同一基线（|dy| < 0.6*fs）；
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
            if abs(a["y"] - b["y"]) > 0.6 * fs:
                continue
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
            out.append("%s|%s" % (ta, tb))
    return out


def check_label_overlap(labels, sidecar):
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
        for pair in pairs:
            (bt if inside else ll).append(pair)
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


def check_label_on_wire(labels, wires, shrink=0.15):
    """high：导线段穿过文本 bbox 内缩 shrink 的内部矩形（穿入才算）。

    shrink=0.15：四边各缩 bbox 宽/高的 15%，这样"线贴字边、字压线但线没
    穿过字心"不会被抓——内部矩形才是真正的文字墨迹核心区。
    """
    bad = []
    for lb in labels:
        box = lb["box"]
        bw = box[2] - box[0]
        bh = box[3] - box[1]
        if bw <= 0 or bh <= 0:
            continue
        sw = bw * shrink
        sh = bh * shrink
        inner = (box[0] + sw, box[1] + sh, bw - 2 * sw, bh - 2 * sh)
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


def scan_tex(drawing, spec, tex, tag="gscan"):
    """对给定 drawing+tex 做几何扫描（供变异测试注入篡改后的 tex）。

    B21-5 修补：导线段来自最终 SVG 墨迹（_wire_segments），不再来自 tex 的
    数字坐标解析——锚点式导线（(M1.B) 等）也能被抓。
    v1.7.1 A：新增三条标签 lint（label-on-dot / label-on-wire / label-detached）。
    """
    target = float(spec.get("size_cm") or 9.0)
    info = tc.compile_tikz(tex, tag, target)
    svg_data = oracle.parse_svg(tc._resolve_out(info["svg"]))
    with open(tc._resolve_out(info["tex"]), encoding="utf-8") as fh:
        td = tc.parse_tex(fh.read())
    sidecar, note = tc.build_sidecar(drawing, td, svg_data, info["scale"])
    if sidecar is None:
        return {"ok": False, "error": note,
                "diagonal": [], "label_border": [], "wire_body": 0}
    wires = _wire_segments(svg_data, sidecar, mode="diag")
    wires_ink = _wire_segments(svg_data, sidecar, mode="ink")
    labels = tc.extract_text_labels(tc._resolve_out(info["text_svg"]))
    diag = check_diagonal(wires)
    wbody = check_wire_through_body(wires, sidecar)
    lborder = check_label_on_border(labels, sidecar)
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
    pdf_labels = _pdf_labels(tc._resolve_out(info["pdf"]))
    ldot = check_label_on_dot(pdf_labels, svg_data, sidecar)
    lwire = check_label_on_wire(pdf_labels, wires_ink)
    ldetach = check_label_detached(pdf_labels, sidecar)
    return {"ok": not (diag or wbody or lborder or ll_over or bt_over
                       or ldot or lwire or ldetach),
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
    r = scan_tex(drawing, spec, tex, "gscan_" + item_id)
    r["id"] = item_id
    return r


def _scan_safe(cid):
    """单项扫描：异常收敛成行数据（并行池用，不许把异常吞成静默通过）。"""
    try:
        return scan_one(cid)
    except Exception as exc:  # noqa: BLE001
        return {"id": cid, "ok": False, "error": str(exc)}


def scan_all(out_path=None):
    # v1.7.3 T3：34 张串行编译约 16 分钟，是 run_all 的最大单点。各 case 的
    # 输出目录互不相同（gscan_<id>），tectonic 缓存目录只读共享，故按 6
    # 并发预渲染（与 sch_render_golden --gate 同一先例）；打印与 JSON 仍按
    # ALL_IDS 原序输出，结果与串行逐字节一致。
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(_scan_safe, ALL_IDS))
    rows = {}
    for cid, row in zip(ALL_IDS, results):
        rows[cid] = row
        if rows[cid].get("na"):
            print("%-4s N/A  %s" % (cid, rows[cid].get("note", "")))
        else:
            print("%-4s %s  diag=%d wbody=%s lborder=%d lover=%d btov=%d  "
                  "dot=%d wire=%d detach=%d" %
                  (cid, "OK" if rows[cid].get("ok") else "XX",
                   len(rows[cid].get("diagonal", [])),
                   rows[cid].get("wire_body", "?"),
                   len(rows[cid].get("label_border", [])),
                   len(rows[cid].get("label_overlap", [])),
                   len(rows[cid].get("block_text_overlap", [])),
                   len(rows[cid].get("label_on_dot", [])),
                   len(rows[cid].get("label_on_wire", [])),
                   len(rows[cid].get("label_detached", []))))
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
    四条都必须红，否则门是放水的。"""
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
    # G25 块中心 tex (4.5,-4)，上边框 y=-3.0；把标签钉在边框线上。
    # 必须插在 \end{tikzpicture} 之前。
    inj = "\n  \\node[font=\\small] at (4.5000, -3.0000) {BORDERLABEL};\n"
    mutated = tex.replace("\\end{circuitikz}", inj + "\\end{circuitikz}")
    r = scan_tex(drawing, spec, mutated, "mut_lborder")
    res["MUT-GEOM-b"] = {"ok": len(r.get("label_border", [])) > 0,
                         "label_border": r.get("label_border")}
    # ---- v1.7.1 A：三条新 lint 变异（合成式注入，不依赖 drawing 坐标）----
    # 变异注入的额外 \draw/\node 不在引擎 drawing 里，scan_tex 已改用引擎坐标，
    # 所以这里直接走**完整 SVG 检查**（compile → parse → check），绕过 scan_tex。
    # MUT-L1：label 压 junction 圆心 → label_on_dot 必须红
    spec, _el, drawing = tc.build_drawing("G1", pitch=2.0, bridge_style=None)
    tex = tc.emit_tikz(drawing, spec)
    inj_l1 = ("\n  \\draw[fill] (6.0000, -6.0000) circle (0.05);\n"
              "  \\node[font=\\tiny] at (6.0000, -6.0000) {D};\n")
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
    if "--mutations" in _sys.argv:
        res = run_mutations()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        ok = all(v["ok"] for v in res.values())
        print("== MUTATIONS:", "PASS" if ok else "FAIL", "==")
        _sys.exit(0 if ok else 1)
    scan_all(os.path.join(ROOT, "test", "out", "b21", "geom-scan.json"))
