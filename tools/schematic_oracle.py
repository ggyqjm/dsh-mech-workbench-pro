#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B1：电路图电气预言机（读最终 SVG，不读内部模型）。

用法：
    python tools/schematic_oracle.py --svg out.svg --spec spec.json [--geometry out.geom.json]
                                     [--json report.json]

返回（stdout 单个 JSON）：
  {"ok": bool,
   "netlist": {"nodes": [...], "edges": [[name, n1, n2], ...], "ground": "0"},
   "drawn": {"nodes": [...], "edges": [...], "dots": [...]},
   "mismatch": [{"kind": "open|short|floating|pole-mismatch", "detail": "...", "where": [x,y]}],
   "stats": {"segments": N, "dots": N, "labels": N, "crossings": N}}

核心判据（§6.3）：
  两条线只有「共享端点」或「交点上画了实心圆」才连通；
  中间十字相交且交点无圆 → 不连通。写错这条等于没写。

几何来源：
  - v2 渲染会落盘 ``<out>.geom.json``：{pins:[{name,pin,node,x,y}], bboxes:[...], dots:[...],
    cell_cm, width, height}，x/y 是最终 SVG 坐标（px）。有它时按引脚精确比对（容差 1e-6）。
  - 没有 sidecar（旧 v1 图）时退化为结构统计：给出线段/圆点/连通分量，不声明 ok=true。
"""
import json
import math
import os
import re
import sys
import xml.etree.ElementTree as ET

TOL = 1.0  # pt：SVG 坐标精度 ~0.01pt + pin/线端点匹配需覆盖半个线宽
MIN_SEG_PT = 0.2  # v1.14.0 S5.2b：短于此的段是退化段，不得参与连通证据


# ---------------------------------------------------------------------------
# SVG 解析（含 transform 展平）
# ---------------------------------------------------------------------------
def _parse_transform(text):
    """transform 字符串 → 3x3 仿射矩阵（a,b,c,d,e,f）。"""
    matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

    def mul(m1, m2):
        a1, b1, c1, d1, e1, f1 = m1
        a2, b2, c2, d2, e2, f2 = m2
        return (a1 * a2 + c1 * b2, b1 * a2 + d1 * b2,
                a1 * c2 + c1 * d2, b1 * c2 + d1 * d2,
                a1 * e2 + c1 * f2 + e1, b1 * e2 + d1 * f2 + f1)

    for name, args in re.findall(r"(\w+)\s*\(([^)]*)\)", text or ""):
        nums = [float(v) for v in re.split(r"[,\s]+", args.strip()) if v]
        if name == "matrix" and len(nums) == 6:
            matrix = mul(matrix, tuple(nums))
        elif name == "translate" and nums:
            matrix = mul(matrix, (1, 0, 0, 1, nums[0], nums[1] if len(nums) > 1 else 0))
        elif name == "scale" and nums:
            matrix = mul(matrix, (nums[0], 0, 0, nums[1] if len(nums) > 1 else nums[0], 0, 0))
        elif name == "rotate" and nums:
            ang = math.radians(nums[0])
            cx, cy = (nums[1], nums[2]) if len(nums) >= 3 else (0.0, 0.0)
            rad = mul(matrix, (1, 0, 0, 1, cx, cy))
            rad = mul(rad, (math.cos(ang), math.sin(ang), -math.sin(ang), math.cos(ang), 0, 0))
            rad = mul(rad, (1, 0, 0, 1, -cx, -cy))
            matrix = rad
    return matrix


def _apply(matrix, x, y):
    a, b, c, d, e, f = matrix
    return (a * x + c * y + e, b * x + d * y + f)


def _stroke_width(node):
    for key in ("stroke-width", "stroke-width".replace("-", "_")):
        if node.get(key):
            try:
                return float(node.get(key))
            except ValueError:
                return None
    style = node.get("style") or ""
    matched = re.search(r"stroke-width\s*:\s*([0-9.]+)", style)
    return float(matched.group(1)) if matched else None


def _is_black(node):
    """深色（亮度 < 0.25）视为墨线；matplotlib 常用 #111111 而非纯黑。"""
    color = node.get("stroke") or ""
    style = node.get("style") or ""
    matched = re.search(r"stroke\s*:\s*([^;]+)", style)
    if matched:
        color = matched.group(1).strip()
    if not color or color in ("none", "transparent"):
        return bool(node.get("stroke")) is False
    color = color.lower()
    if color in ("black", "#000", "#000000"):
        return True
    if color.startswith("#") and len(color) in (4, 7):
        text = color[1:]
        if len(text) == 3:
            text = "".join(ch * 2 for ch in text)
        try:
            r, g, b = (int(text[idx:idx + 2], 16) / 255.0 for idx in (0, 2, 4))
            return (0.299 * r + 0.587 * g + 0.114 * b) < 0.25
        except ValueError:
            return False
    matched = re.match(r"rgb\s*\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", color)
    if matched:
        r, g, b = (int(v) / 255.0 for v in matched.groups())
        return (0.299 * r + 0.587 * g + 0.114 * b) < 0.25
    return False


def parse_svg(path):
    """返回 {"segments": [{p1,p2,width}], "circles": [{c,r}], "texts": N}。"""
    root = ET.parse(path).getroot()
    segments = []
    circles = []
    texts = 0

    def walk(node, matrix):
        nonlocal texts
        tag = node.tag.split("}")[-1]
        if tag == "defs":
            # B21-4：<defs> 里的字形/标记路径不是画面墨迹（Cairo SVG 会把
            # 字体轮廓放在 defs 且无 transform），若计入会凭空多出连通分量，
            # 把"分量数 < 节点数"的短接判据稀释成永久绿。
            return
        local = _parse_transform(node.get("transform"))
        a1, b1, c1, d1, e1, f1 = matrix
        a2, b2, c2, d2, e2, f2 = local
        combined = (a1 * a2 + c1 * b2, b1 * a2 + d1 * b2,
                    a1 * c2 + c1 * d2, b1 * c2 + d1 * d2,
                    a1 * e2 + c1 * f2 + e1, b1 * e2 + d1 * f2 + f1)
        if tag == "line" and _is_black(node):
            width = _stroke_width(node)
            if width is None or 0.2 <= width <= 2.0:
                try:
                    p1 = _apply(combined, float(node.get("x1", 0)), float(node.get("y1", 0)))
                    p2 = _apply(combined, float(node.get("x2", 0)), float(node.get("y2", 0)))
                    segments.append({"p1": p1, "p2": p2, "width": width or 1.0})
                except ValueError:
                    pass
        elif tag == "path" and _is_black(node):
            width = _stroke_width(node)
            if width is None or 0.2 <= width <= 2.0:
                data = node.get("d", "")
                tokens = re.findall(r"[A-Za-z]|[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", data)
                cur = None       # 变换后（设备空间）当前点
                cur_raw = None   # 用户空间当前点（H/V/相对命令的基准）
                cmd = "L"
                idx = 0
                while idx < len(tokens):
                    tok = tokens[idx]
                    if tok.isalpha():
                        cmd = tok
                        if tok in "Zz":
                            cur = cur_raw = None
                        idx += 1
                        continue
                    base = cmd.upper()
                    if base in ("M", "L") and idx + 1 < len(tokens):
                        try:
                            nx = float(tokens[idx])
                            ny = float(tokens[idx + 1])
                        except ValueError:
                            idx += 1
                            continue
                        if cmd.islower() and cur_raw is not None:
                            nx += cur_raw[0]
                            ny += cur_raw[1]
                        point = _apply(combined, nx, ny)
                        if base == "M":
                            cur, cur_raw = point, (nx, ny)
                            cmd = "L" if cmd == "M" else "l"
                        else:
                            if cur is not None:
                                segments.append({"p1": cur, "p2": point,
                                                 "width": width or 1.0})
                            cur, cur_raw = point, (nx, ny)
                        idx += 2
                        continue
                    if base in ("C", "c"):
                        idx += 6
                        continue
                    if base in ("Q", "q"):
                        idx += 4
                        continue
                    if base in ("A", "a"):
                        idx += 7
                        continue
                    if base in ("H", "h"):
                        # 水平 lineto（pymupdf SVG 对轴对齐线用 H/V 简写）
                        while idx < len(tokens) and not tokens[idx].isalpha():
                            try:
                                nx = float(tokens[idx])
                            except ValueError:
                                idx += 1
                                continue
                            idx += 1
                            if cmd.islower() and cur_raw is not None:
                                nx += cur_raw[0]
                            if cur_raw is not None:
                                point = _apply(combined, nx, cur_raw[1])
                                segments.append({"p1": cur, "p2": point,
                                                 "width": width or 1.0})
                                cur, cur_raw = point, (nx, cur_raw[1])
                        continue
                    if base in ("V", "v"):
                        # 垂直 lineto
                        while idx < len(tokens) and not tokens[idx].isalpha():
                            try:
                                ny = float(tokens[idx])
                            except ValueError:
                                idx += 1
                                continue
                            idx += 1
                            if cmd.islower() and cur_raw is not None:
                                ny += cur_raw[1]
                            if cur_raw is not None:
                                point = _apply(combined, cur_raw[0], ny)
                                segments.append({"p1": cur, "p2": point,
                                                 "width": width or 1.0})
                                cur, cur_raw = point, (cur_raw[0], ny)
                        continue
                    idx += 1
                # 小圆点：matplotlib 把 marker 'o' 写成曲线路径，这里按控制点包围盒还原
                if any(ch in data for ch in "CcQq"):
                    raw = [float(v) for v in re.findall(
                        r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", data)]
                    xs, ys = raw[0::2], raw[1::2]
                    if xs and ys and len(xs) >= 6:
                        w = max(xs) - min(xs)
                        h = max(ys) - min(ys)
                        # v1.14.0 S3/I13：近圆路径不再只认小圆点（w<=8pt）。
                        # 三极管圆体的 SVG 路径是 C 段、直径约 14pt，旧过滤把
                        # 它整个丢掉 → bodies 只剩直线 0.84 格。上限 20pt 防
                        # 箭头/波形等大曲线被误当圆。
                        if w <= 20.0 and abs(w - h) <= 0.15 * max(w, h, 1e-9):
                            center = _apply(combined, (min(xs) + max(xs)) / 2.0,
                                            (min(ys) + max(ys)) / 2.0)
                            sx = math.hypot(combined[0], combined[1])
                            sy = math.hypot(combined[2], combined[3])
                            circles.append({"c": center, "r": (w + h) / 4.0 * (sx + sy) / 2.0,
                                            "fill": "black"})
        elif tag == "circle":
            try:
                c = _apply(combined, float(node.get("cx", 0)), float(node.get("cy", 0)))
                # 半径按缩放取平均
                sx = math.hypot(combined[0], combined[1])
                sy = math.hypot(combined[2], combined[3])
                r = float(node.get("r", 0)) * (sx + sy) / 2.0
                circles.append({"c": c, "r": r, "fill": node.get("fill")})
            except ValueError:
                pass
        elif tag == "text":
            texts += 1
        for child in list(node):
            walk(child, combined)

    walk(root, (1, 0, 0, 1, 0, 0))
    return {"segments": segments, "circles": circles, "texts": texts}


# ---------------------------------------------------------------------------
# 连通性（§6.3）
# ---------------------------------------------------------------------------
class DSU:
    def __init__(self):
        self.parent = {}

    def find(self, x):
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra
        return ra


def _quant(point):
    return (round(point[0], 3), round(point[1], 3))


def _orientation(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _seg_intersection(s1, s2):
    """返回交点；共线/平行返回 None。"""
    p1, p2 = s1["p1"], s1["p2"]
    p3, p4 = s2["p1"], s2["p2"]
    d1 = _orientation(p3, p4, p1)
    d2 = _orientation(p3, p4, p2)
    d3 = _orientation(p1, p2, p3)
    d4 = _orientation(p1, p2, p4)
    if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)):
        t = d3 / (d3 - d4) if (d3 - d4) != 0 else 0
        return (p3[0] + t * (p4[0] - p3[0]), p3[1] + t * (p4[1] - p3[1]))
    if abs(d1) < 1e-12 and abs(d2) < 1e-12:
        return None  # 共线：交给共享端点规则
    # 端点落在对方线段上（T 形）
    for point, seg in ((p1, s2), (p2, s2), (p3, s1), (p4, s1)):
        if _point_on_segment(point, seg):
            return point
    return None


def _point_on_segment(point, seg):
    a, b = seg["p1"], seg["p2"]
    # v1.14.0 S5.2b（lead）：退化段（<0.2pt）不得作为"点在段上"的证据——
    # 零长段的方向是噪声，1pt 容差会把任意共线远端点算成"在段上"。
    if math.hypot(b[0] - a[0], b[1] - a[1]) < MIN_SEG_PT:
        return False
    cross = abs((b[0] - a[0]) * (point[1] - a[1]) - (b[1] - a[1]) * (point[0] - a[0]))
    if cross > 1e-6:
        return False
    dot = (point[0] - a[0]) * (b[0] - a[0]) + (point[1] - a[1]) * (b[1] - a[1])
    length_sq = (b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2
    return -TOL <= dot <= length_sq + TOL


def _seg_len(seg):
    return math.hypot(seg["p2"][0] - seg["p1"][0],
                      seg["p2"][1] - seg["p1"][1])


def _orth_dist(px, py, a, b):
    """点 (px,py) 到线段 a→b 的正交距离与投影参数 t（0..1 外为延长线）。"""
    ax, ay = a[0], a[1]
    bx, by = b[0], b[1]
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 <= 1e-12:
        return math.hypot(px - ax, py - ay), 0.0
    t = ((px - ax) * dx + (py - ay) * dy) / l2
    tc = max(0.0, min(1.0, t))
    return math.hypot(px - (ax + tc * dx), py - (ay + tc * dy)), t


def build_connectivity(segments, dots):
    """返回 (DSU, 交点列表)。连通规则：共享端点，或交点处有实心圆。

    v1.14.0 S5.2b：退化段（<0.2pt）整体剔除——它没有方向，任何容差
    匹配都是噪声，会把无关网络并成一个分量。

    v1.14.0 S5.3b（lead）：端点先按 0.02pt 容差归一（canonical）。SVG 回读
    会把同一交点写成 (91.7193,121.5230) 与 (91.7195,121.5232)，3 位量化
    后落成两个键 → 同一节点被拆成两个分量（G8/G26 的假"断网"）。
    """
    segments = [s for s in segments if _seg_len(s) >= MIN_SEG_PT]
    # 端点归一：0.02pt 内视为同一点（远小于 1pt 引脚容差，不会并错网）
    _buckets = {}
    _snap_tol = 0.02

    def _canon(p):
        bx = int(math.floor(p[0] / 0.05))
        by = int(math.floor(p[1] / 0.05))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for q in _buckets.get((bx + dx, by + dy), ()):
                    if (abs(p[0] - q[0]) <= _snap_tol
                            and abs(p[1] - q[1]) <= _snap_tol):
                        return q
        _buckets.setdefault((bx, by), []).append(p)
        return p

    for seg in segments:
        seg["p1"] = _canon(seg["p1"])
        seg["p2"] = _canon(seg["p2"])
    dsu = DSU()
    for seg in segments:
        dsu.union(_quant(seg["p1"]), _quant(seg["p2"]))
    dot_points = [_quant(d["c"]) for d in dots]
    intersections = []
    for i in range(len(segments)):
        for j in range(i + 1, len(segments)):
            point = _seg_intersection(segments[i], segments[j])
            if point is None:
                # 共线重叠/端点落在共线线段中间：只有交点画圆才算连通
                for seg_a, seg_b in ((segments[i], segments[j]), (segments[j], segments[i])):
                    for endpoint in (seg_a["p1"], seg_a["p2"]):
                        if _point_on_segment(endpoint, seg_b):
                            shared = any(math.hypot(endpoint[0] - q[0], endpoint[1] - q[1]) < TOL
                                         for q in (seg_b["p1"], seg_b["p2"]))
                            if shared:
                                # 共线且共享端点：直接连通
                                for q in (seg_b["p1"], seg_b["p2"]):
                                    if math.hypot(endpoint[0] - q[0],
                                                  endpoint[1] - q[1]) < TOL:
                                        dsu.union(_quant(endpoint), _quant(q))
                            elif any(
                                    math.hypot(endpoint[0] - dp[0], endpoint[1] - dp[1]) < TOL
                                    for dp in dot_points):
                                dsu.union(_quant(endpoint), _quant(seg_b["p1"]))
                                dsu.union(_quant(endpoint), _quant(seg_b["p2"]))
                continue
            same_endpoint = (math.hypot(segments[i]["p1"][0] - point[0],
                                        segments[i]["p1"][1] - point[1]) < TOL or
                             math.hypot(segments[i]["p2"][0] - point[0],
                                        segments[i]["p2"][1] - point[1]) < TOL) and \
                            (math.hypot(segments[j]["p1"][0] - point[0],
                                        segments[j]["p1"][1] - point[1]) < TOL or
                             math.hypot(segments[j]["p2"][0] - point[0],
                                        segments[j]["p2"][1] - point[1]) < TOL)
            has_dot = any(math.hypot(point[0] - dp[0], point[1] - dp[1]) < TOL
                          for dp in dot_points)
            intersections.append({"point": point, "dot": has_dot,
                                  "same_endpoint": same_endpoint})
            if same_endpoint:
                # 共享端点即连通（L/T 角），无需圆点
                for qa in (segments[i]["p1"], segments[i]["p2"]):
                    if math.hypot(qa[0] - point[0], qa[1] - point[1]) < TOL:
                        for qb in (segments[j]["p1"], segments[j]["p2"]):
                            if math.hypot(qb[0] - point[0], qb[1] - point[1]) < TOL:
                                dsu.union(_quant(qa), _quant(qb))
            if has_dot and not same_endpoint:
                key = _quant(point)
                for seg in (segments[i], segments[j]):
                    dsu.union(key, _quant(seg["p1"]))
                    dsu.union(key, _quant(seg["p2"]))
    return dsu, intersections


# ---------------------------------------------------------------------------
# 与网表比对
# ---------------------------------------------------------------------------
def expected_netlist(spec):
    nodes = []
    edges = []
    pin_refs = {}
    for item in spec.get("netlist") or []:
        name = str(item.get("name"))
        item_nodes = []
        if item.get("nodes"):
            item_nodes = [str(v) for v in item["nodes"]]
        elif item.get("pins"):
            # 输出端优先：out / y / q / c / d，再 input
            pins = item["pins"]
            for key in ("out", "y", "c", "d", "p"):
                if key in pins:
                    item_nodes.append(str(pins[key]))
                    break
            for key in sorted(pins.keys()):
                if key not in ("out", "y", "c", "d", "p"):
                    item_nodes.append(str(pins[key]))
        for node in item_nodes:
            if node not in nodes:
                nodes.append(node)
        if item_nodes:
            edges.append([name, item_nodes[0], item_nodes[-1]])
        # B21-4：逐引脚登记，用于"需要导线连接的节点"计数。端口也是一个引脚
        # （PORT 元件只有 nodes，没有 pins），否则端口网会被误算成开路端。
        pin_map = item.get("pins")
        if isinstance(pin_map, dict):
            for pname, pnode in pin_map.items():
                pin_refs.setdefault(str(pnode), set()).add(
                    "%s:%s" % (name, pname))
        if str(item.get("type", "")).lower() == "port" and item_nodes:
            # B21-4 修正：spec 里 PORT 的 type 是 "Port"（schematic_specs.PORT），
            # 原来比对 "PORT" 永远不匹配 → 端口网从未进 pin_refs，wire_nodes
            # 把"端口+1 个器件引脚"的网当成开路端漏计。
            pin_refs.setdefault(item_nodes[0], set()).add("PORT:%s" % name)
    ground = spec.get("ground")
    if ground not in nodes:
        for node in nodes:
            if str(node).lower() in ("0", "gnd", "ground", "地"):
                ground = node
                break
    # 只有 ≥2 个引脚的节点才必须画成一条走线分量；度 1 节点是合法开路端
    # （open_ports 语义，oracle 的引脚级规则也把单引脚节点当 self 分量）。
    wire_nodes = len([n for n, refs in pin_refs.items() if len(refs) >= 2])
    return {"nodes": nodes, "edges": edges, "ground": ground,
            "pin_refs": {n: sorted(r) for n, r in pin_refs.items()},
            "wire_nodes": wire_nodes}


def compare(spec, svg_data, geometry):
    expected = expected_netlist(spec)
    pin_points = [(p["x"], p["y"]) for p in (geometry.get("pins") or [])]
    node_points = [(n["x"], n["y"]) for n in (geometry.get("nodes") or [])]

    cell_pt = float(geometry.get("scale_x") or 1.0)

    # B16 口径：有 bodies 时用"本体轮廓 + 块字形矩形"外扩 0.03 格作剔除集；
    # glyph 笔画（电阻框、二极管三角、BJT 圆弧）必须整体剔除，
    # 否则它们与引线的交叉会被 build_connectivity 当成连通（假短路）。
    if geometry.get("bodies"):
        pad = 0.03 * cell_pt
        drop_rects = []
        raw_rects = []
        for b in geometry.get("bodies") or []:
            if isinstance(b, dict) and str(b.get("kind")) == "port":
                continue      # B1：port 条目只进 port_glyph_boxes
            r = b["rect"] if isinstance(b, dict) else b
            raw_rects.append([r[0], r[1], r[2], r[3]])
            drop_rects.append([r[0] - pad, r[1] - pad, r[2] + 2 * pad,
                               r[3] + 2 * pad])
        for r in geometry.get("block_rects") or []:
            raw_rects.append([r[0], r[1], r[2], r[3]])
            drop_rects.append([r[0] - pad, r[1] - pad, r[2] + 2 * pad,
                               r[3] + 2 * pad])
        drop_inset = 0.0
    else:
        drop_rects = geometry["bboxes"]
        drop_inset = 0.12 * cell_pt  # 旧口径：1×1 符号盒

    def _drop(seg):
        """符号体内笔画不是导线；端点落在引脚/节点上的引线必须保留（粗盒口径）。"""
        if not _fully_inside(seg, drop_rects, inset=drop_inset):
            return False
        # v1.7.2 T2：有精确 bodies 盒时，盒内线段一律是符号笔画——包括两端件
        # 的"贯穿线"（circuitikz to[] 路径在符号白底下从引脚 A 直通引脚 B；
        # 视觉被符号遮盖，几何上却把该器件的两个网在线网空间焊死）。贯穿线的
        # 端点恰是器件自己的引脚，旧"端点在引脚上→保留"的豁免会把它放行：
        # 每个两端件都变成跨网短路，v1.7.1 的分量数判据被字形碎片稀释成
        # 永久假绿。器件的电气连接由"器件存在 + 引脚落在对应节点走线上"表达，
        # 不需要盒内墨迹参与连通性。引脚的外部连接由盒外引线段承担（盒外
        # 线段不受本条影响，照常保留）。
        if geometry.get("bodies"):
            # v1.8.6：盒内线段默认是符号笔画，但有三种例外要分清：
            #   引脚引线（恰一端在引脚、另一端在盒外/盒边上）→ 保留；
            #   circuitikz 贯穿线（两端都在引脚）→ 剔除；
            #   字形内部笔画（一端在引脚、另一端严格在盒内，如运放三角
            #   斜边从输入脚到顶点）→ 剔除（否则两个输入经顶点假短路）。
            pin_ends = 0
            other = None
            end_nodes = []
            for endpoint in (seg["p1"], seg["p2"]):
                hit_nodes = [str(pp.get("node")) for pp in (geometry.get("pins") or [])
                             if math.hypot(endpoint[0] - pp["x"],
                                           endpoint[1] - pp["y"]) < TOL]
                if hit_nodes:
                    pin_ends += 1
                    end_nodes.extend(hit_nodes)
                else:
                    other = endpoint
            if pin_ends == 2:
                # 同网两引脚之间的真实连线（节点名唯一）→ 保留；
                # 跨网贯穿线（器件内部直通）→ 剔除。
                return len(set(end_nodes)) != 1
            if pin_ends != 1:
                return True
            if other is not None:
                for r in raw_rects:
                    eps = 0.05
                    if (r[0] + eps < other[0] < r[0] + r[2] - eps
                            and r[1] + eps < other[1] < r[1] + r[3] - eps):
                        return True
            return False
        for endpoint in (seg["p1"], seg["p2"]):
            for px, py in pin_points:
                if math.hypot(endpoint[0] - px, endpoint[1] - py) < TOL:
                    return False
            for nx, ny in node_points:
                if math.hypot(endpoint[0] - nx, endpoint[1] - ny) < TOL:
                    return False
        # 长走线即便压在符号盒内也是导线（布局必须避免，但不能判成符号笔画）
        length = math.hypot(seg["p1"][0] - seg["p2"][0], seg["p1"][1] - seg["p2"][1])
        return length < 0.55 * cell_pt

    segments = [s for s in svg_data["segments"]
                if not _drop(s) and _seg_len(s) >= MIN_SEG_PT]
    dots = [{"c": d["c"], "r": d["r"]} for d in svg_data["circles"]
            if d["r"] <= geometry.get("dot_max_r", 0.3)]
    dsu, intersections = build_connectivity(segments, dots)
    if os.environ.get("ORACLE_DEBUG") == "3":
        for idx, seg in enumerate(segments):
            sys.stderr.write("K%d (%.2f,%.2f)->(%.2f,%.2f)\n"
                             % (idx, seg["p1"][0], seg["p1"][1],
                                seg["p2"][0], seg["p2"][1]))

    pins = geometry.get("pins") or []
    # v1.14.0 S4：电源端口化后，同一电源/地网的各引脚不再由一条全局轨
    # 连成单块墨迹，而是各挂一个同名电源符号（VCC 上箭头 / GND 三横线）。
    # 画法语义 = "同名电源符号全局等电位"（KiCad 同款）：这些节点不做
    # 墨迹连通性检查，改由"每个 P/G 引脚都有 1 格引线 + 端口"保证。
    power_nodes = {str(p["node"]) for p in pins
                   if str(p.get("name")) in ("PWR", "gnd", "GND", "VCC")}
    # S8（lead ②）：折行同名网标（name == "NET"）= 同名等电位，与电源符号
    # 同口径：不要求两架墨迹同块（跨架连接由网标名字保证）。
    # v1.14.1 S9（lead C）：同名网标必须与网**双射**——同名不得指多网、
    # 同网不得有两个名字；否则"标错也连得通"（G17/G19/L3 的折行前提）。
    mismatch = []
    _net_text_to_nodes = {}
    _node_to_texts = {}
    for p in pins:
        if str(p.get("name")) != "NET":
            continue
        _txt, _nd = str(p.get("pin")), str(p.get("node"))
        _net_text_to_nodes.setdefault(_txt, set()).add(_nd)
        _node_to_texts.setdefault(_nd, set()).add(_txt)
    for _t, _ns in _net_text_to_nodes.items():
        if len(_ns) > 1:
            mismatch.append({"kind": "net_label_conflict",
                             "detail": "同名网标指向多网：%s -> %s"
                                       % (_t, sorted(_ns)), "where": None})
    for _nd, _ts in _node_to_texts.items():
        if len(_ts) > 1:
            mismatch.append({"kind": "net_label_duplicate",
                             "detail": "同网出现多个网标名：%s -> %s"
                                       % (_nd, sorted(_ts)), "where": None})
    power_nodes |= {str(p["node"]) for p in pins
                    if str(p.get("name")) == "NET"}
    if not pins:
        return {
            "ok": False,
            "netlist": expected,
            "drawn": {"nodes": [], "edges": [], "dots": [d["c"] for d in dots]},
            "mismatch": [{"kind": "open", "detail": "没有 geometry sidecar，无法做引脚级比对",
                          "where": None}],
            "stats": {"segments": len(segments), "dots": len(dots),
                      "labels": svg_data["texts"], "crossings": len(intersections)},
        }

    # v1.14.0 S5.3（lead 新立 I16）：异网导线**穿过**他人引脚（正交距离
    # ≤0.02 格）→ 红。口径与"两网并分量"不同：即使那条线没有把两网的
    # 引脚都接上，压在别人脚上也是电学错（G7/G17 的 Q2.E/Q3.E 就是 0.00 格）。
    if geometry.get("wire_polys") and geometry.get("wire_nets"):
        # S5.3b：段→声明网按**端点距离**匹配，不用 3 位量化键。
        # 渲染端 SVG 端点与侧车折线端点会差 ~0.001pt（量化/回读），
        # 旧口径 `(quant(p1),quant(p2))` 因此整段匹配不到 → I16 对
        # G13 的"网2 竖干压在 gnd 脚上"完全失明（lead 实测实短）。
        _seg_index = {}
        _bucket = 0.5
        for _poly, _net in zip(geometry["wire_polys"], geometry["wire_nets"]):
            for _a, _b in zip(_poly, _poly[1:]):
                for _key in ((_quant(_a), _quant(_b)), (_quant(_b), _quant(_a))):
                    _bk = (int(math.floor(_key[0][0] / _bucket)),
                           int(math.floor(_key[0][1] / _bucket)))
                    _seg_index.setdefault(_bk, []).append((_key, str(_net)))

        def _seg_net_of(seg):
            p1, p2 = _quant(seg["p1"]), _quant(seg["p2"])
            bk = (int(math.floor(p1[0] / _bucket)),
                  int(math.floor(p1[1] / _bucket)))
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for (ka, kb), net in _seg_index.get(
                            (bk[0] + dx, bk[1] + dy), ()):
                        if (math.hypot(p1[0] - ka[0], p1[1] - ka[1]) <= 0.05
                                and math.hypot(p2[0] - kb[0],
                                               p2[1] - kb[1]) <= 0.05):
                            return net
            return None

        _i16 = 0.02 * cell_pt
        _seen = set()
        for seg in segments:
            net = _seg_net_of(seg)
            if net is None:
                continue
            for pin in pins:
                if str(pin.get("node")) == net:
                    continue
                d, t = _orth_dist(pin["x"], pin["y"], seg["p1"], seg["p2"])
                if d > _i16:
                    continue
                key = (net, str(pin.get("node")), str(pin.get("name")),
                       str(pin.get("pin")))
                if key in _seen:
                    continue
                _seen.add(key)
                mismatch.append({
                    "id": "I16",
                    "kind": "short",
                    "detail": "异网导线穿过引脚：net %s 的段压在 %s.%s"
                              "(node %s) 上，正交距离 %.4f 格"
                              % (net, pin.get("name"), pin.get("pin"),
                                 pin.get("node"), d / cell_pt),
                    "where": [pin["x"], pin["y"]]})
    # 每个引脚找最近的导线端点/交点（容差 1e-3）；
    # 规则补充：同一坐标上的共节点引脚属于“贴合”，不画线也算连通（§4.3）
    comp_of_node = {}
    orphans = []
    point_comp = {}
    point_pins = {}
    for pin in pins:
        key = _quant((pin["x"], pin["y"]))
        point_pins.setdefault(key, []).append(pin)
        # S5.3b（lead）：引脚先**吸附到最近段端点**再查分量键。
        # 渲染回读的端点与侧车引脚坐标可差 0.001pt（(91.718,121.524) vs
        # (91.719,121.523)），按 3 位键查会得到两个 root → 假"断成两分量"
        # （G8/G26/G9）。端点距离 ≤ TOL 即视为同一节点。
        nearest, best = None, 1e9
        for seg in segments:
            for endpoint in (seg["p1"], seg["p2"]):
                dist = math.hypot(endpoint[0] - pin["x"], endpoint[1] - pin["y"])
                if dist < best:
                    nearest, best = endpoint, dist
        if nearest is not None and best <= TOL:
            point_comp.setdefault(key, dsu.find(_quant(nearest)))
            continue
        if key in dsu.parent:
            point_comp.setdefault(key, dsu.find(key))
    for key, group in point_pins.items():
        if key in point_comp:
            continue
        if len(group) >= 2 and len({str(p["node"]) for p in group}) == 1:
            point_comp[key] = ("pin", key)
    # B21-4 零长连接禁令（与 schematic_grid._verify 的端口外推不变量同语义）：
    # PORT 引脚必须经真实导线与其他引脚相连，端口引脚与任何其他引脚同点
    # （含"贴合"情形）都是零长连接病态 → short。没有这条，端口挪回块端子的
    # MUT-W21-b 变异在引脚级完全不可见（贴合规则给了伪分量）。
    port_names = {str(it.get("name"))
                  for it in (spec.get("netlist") or [])
                  if str(it.get("type", "")).lower() == "port"}
    for key, group in point_pins.items():
        if len(group) < 2:
            continue
        hit = [p for p in group if str(p["name"]) in port_names]
        if hit:
            others = [p for p in group if str(p["name"]) not in port_names]
            other = others[0] if others else group[1]
            mismatch.append({"kind": "short",
                             "detail": "端口 %s 与 %s 的引脚 %s 同点零长连接"
                                       "（端口必须经真实导线连接）"
                                       % (hit[0]["name"], other["name"],
                                          other["pin"]),
                             "where": [hit[0]["x"], hit[0]["y"]]})
    # v1.14.0 S5.2b（lead）：不同网络的引脚/端子间距 < 0.02 格 → 红。
    # 端子移到锚点后，两网端点可能重合，oracle 会把它并成一个分量；
    # 这条在并分量之前先点名，防止"假连通"被当正常。
    _near = 0.02 * cell_pt
    for _i in range(len(pins)):
        _pi = pins[_i]
        for _j in range(_i + 1, len(pins)):
            _pj = pins[_j]
            if str(_pi.get("node")) == str(_pj.get("node")):
                continue
            _d = math.hypot(_pi["x"] - _pj["x"], _pi["y"] - _pj["y"])
            if _d < _near:
                mismatch.append({
                    "kind": "short",
                    "detail": "不同网络的引脚间距 %.4f 格 < 0.02：%s.%s(node %s) / "
                              "%s.%s(node %s)"
                              % (_d / cell_pt, _pi["name"], _pi["pin"],
                                 _pi["node"], _pj["name"], _pj["pin"],
                                 _pj["node"]),
                    "where": [_pi["x"], _pi["y"]]})
    for pin in pins:
        comp = point_comp.get(_quant((pin["x"], pin["y"])))
        if comp is None:
            # 度 1 节点的孤立引脚：本身就是该节点（合法开路端，如 DFF 的 qn）
            node = str(pin["node"])
            peers = [p for p in pins if str(p["node"]) == node]
            if len(peers) == 1:
                point_comp[_quant((pin["x"], pin["y"]))] = ("self", _quant((pin["x"], pin["y"])))
                comp = point_comp[_quant((pin["x"], pin["y"]))]
            else:
                orphans.append(pin)
                continue
        comp_of_node.setdefault(str(pin["node"]), set()).add(comp)

    for pin in orphans:
        if os.environ.get("ORACLE_DEBUG"):
            nearest, best = None, 1e9
            for seg in segments:
                for endpoint in (seg["p1"], seg["p2"]):
                    dist = math.hypot(endpoint[0] - pin["x"], endpoint[1] - pin["y"])
                    if dist < best:
                        nearest, best = endpoint, dist
            sys.stderr.write(
                "DBG orphan %s.%s node=%s pin=(%.3f,%.3f) nearest=%s best=%.3f nseg=%d\n"
                % (pin["name"], pin["pin"], pin["node"], pin["x"], pin["y"],
                   None if nearest is None else "(%.3f,%.3f)" % nearest,
                   best, len(segments)))
            if os.environ.get("ORACLE_DEBUG") == "2":
                for idx, seg in enumerate(segments):
                    if (math.hypot(seg["p1"][0] - pin["x"], seg["p1"][1] - pin["y"]) < 30
                            or math.hypot(seg["p2"][0] - pin["x"],
                                          seg["p2"][1] - pin["y"]) < 30):
                        sys.stderr.write("  DBG kept#%d (%.3f,%.3f)->(%.3f,%.3f)\n"
                                         % (idx, seg["p1"][0], seg["p1"][1],
                                            seg["p2"][0], seg["p2"][1]))
                sys.stderr.write("  DBG bodies=%s\n"
                                 % ([b["rect"] if isinstance(b, dict) else b
                                     for b in geometry.get("bodies") or []]))
                for idx, seg in enumerate(svg_data["segments"]):
                    if (math.hypot(seg["p1"][0] - pin["x"], seg["p1"][1] - pin["y"]) < 30
                            or math.hypot(seg["p2"][0] - pin["x"],
                                          seg["p2"][1] - pin["y"]) < 30):
                        fi = _fully_inside(seg, drop_rects, inset=drop_inset)
                        sys.stderr.write(
                            "  DBG raw#%d (%.3f,%.3f)->(%.3f,%.3f) inside=%s\n"
                            % (idx, seg["p1"][0], seg["p1"][1],
                               seg["p2"][0], seg["p2"][1], fi))
        mismatch.append({"kind": "floating",
                         "detail": "%s 的引脚 %s 悬空（最近导线端点 > %.3g px）"
                                   % (pin["name"], pin["pin"], TOL),
                         "where": [pin["x"], pin["y"]]})
    for node, comps in comp_of_node.items():
        if str(node) in power_nodes:
            continue          # S4：电源符号全局等电位，不要求墨迹同块
        if len(comps) > 1:
            mismatch.append({"kind": "open",
                             "detail": "节点 %s 的引脚分布在 %d 个互不连通的走线分量里"
                                       % (node, len(comps)),
                             "where": None})
    # v1.7.2 T2（MUT-O2 配套）：同一走线分量上出现 ≥2 个不同网表节点 = 短接，
    # 且点名短接的两节点。旧"分量数 < 需连线节点数"只报数量不点名；
    # 本判据更严（不放过任何跨网连通），对正确图（一分量一网）无影响。
    comp_nodes = {}
    for node, comps in comp_of_node.items():
        for comp in comps:
            comp_nodes.setdefault(comp, set()).add(str(node))
    # v1.10.0 T5（D8）：单器件图（如 02_single 只有一只 R）里，两端节点的唯一
    # 墨迹路径就是**器件符号本体**——那不是导线短接。多器件图不受影响（else）。
    notes = []
    single_device = None
    _edges = expected.get("edges") or []
    if len(_edges) == 1 and len(expected.get("nodes") or []) == 2:
        _e = _edges[0]
        if set(str(v) for v in _e[1:]) == set(str(n) for n in expected["nodes"]):
            single_device = str(_e[0])
    for _comp, nodes in sorted(comp_nodes.items(), key=lambda kv: str(kv[0])):
        if len(nodes) > 1:
            named = sorted(nodes)
            if single_device:
                notes.append("单器件图：%s 的符号本体连接两端节点，不计短接"
                             % single_device)
                continue
            mismatch.append({"kind": "short",
                             "detail": "节点 %s 与节点 %s 被导线短接（同一走线分量）"
                                       % (named[0], named[1]),
                             "where": None})
    all_comps = {comp for comps in comp_of_node.values() for comp in comps}
    # B21-4：分母改为"必须画成走线的节点数"（≥2 引脚），度 1 开路端不计。
    # 否则 L4 这类 4 个开路输出的图会被"分量 2 < 节点 6"误判成短接。
    _refs = expected.get("pin_refs") or {}
    expected_components = len([n for n, r in _refs.items()
                               if len(r) >= 2 and str(n) not in power_nodes])
    drawn_components = len({dsu.find(_quant(s["p1"])) for s in segments})
    if drawn_components < expected_components and not mismatch:
        mismatch.append({"kind": "short",
                         "detail": "走线连通分量 %d < 需连线节点数 %d（疑似短接）"
                                   % (drawn_components, expected_components),
                         "where": None})
    if expected["ground"] is not None and str(expected["ground"]) not in power_nodes:
        ground_comps = comp_of_node.get(str(expected["ground"]), set())
        if len(ground_comps) > 1:
            mismatch.append({"kind": "open", "detail": "地节点不唯一/不连通", "where": None})

    return {
        "ok": not mismatch,
        "netlist": expected,
        "drawn": {"nodes": sorted(comp_of_node.keys()),
                  "edges": [[pin["name"], pin["node"]] for pin in pins],
                  "dots": [d["c"] for d in dots]},
        "mismatch": mismatch,
        "notes": notes,
        "stats": {"segments": len(segments), "dots": len(dots),
                  "labels": svg_data["texts"], "crossings": len(intersections)},
    }


def trunk_overlaps(geometry, min_cells=0.05):
    """S5.3d/I21：异网干道同列/同行重叠（两网并成一条线）→ 逐条返回。

    G7/G17 的 net3 竖干与 net2 引脚列重合，重叠 12.76/8.97px。判据只看
    **几何重叠**，不看是否画了点：两条异网段压在同一像素带上就是短路。
    """
    K = float(geometry.get("scale_x") or 1.0)
    segs = []
    for poly, net in zip(geometry.get("wire_polys") or [],
                         geometry.get("wire_nets") or []):
        for a, b in zip(poly, poly[1:]):
            if abs(a[0] - b[0]) < 1e-9 and abs(a[1] - b[1]) > 1e-9:
                segs.append(("v", round(a[0], 3),
                             min(a[1], b[1]), max(a[1], b[1]), str(net)))
            elif abs(a[1] - b[1]) < 1e-9 and abs(a[0] - b[0]) > 1e-9:
                segs.append(("h", round(a[1], 3),
                             min(a[0], b[0]), max(a[0], b[0]), str(net)))
    out = []
    for i in range(len(segs)):
        for j in range(i + 1, len(segs)):
            a, b = segs[i], segs[j]
            if a[0] != b[0] or a[1] != b[1] or a[4] == b[4]:
                continue
            lo, hi = max(a[2], b[2]), min(a[3], b[3])
            overlap = (hi - lo) / K
            if overlap > min_cells:
                out.append({
                    "orient": a[0], "coord": a[1], "overlap": round(overlap, 4),
                    "nets": [a[4], b[4]],
                    "span": (round(lo / K, 3), round(hi / K, 3))})
    return out


def over_cover(geometry, min_cells=0.5):
    """S5.3f/I22：同网同行/列"原始覆盖总长 − 合并覆盖长" > min_cells 即重复描线。"""
    K = float(geometry.get("scale_x") or 1.0)
    groups = {}
    for poly, net in zip(geometry.get("wire_polys") or [],
                         geometry.get("wire_nets") or []):
        for a, b in zip(poly, poly[1:]):
            if abs(a[0] - b[0]) < 1e-9 and abs(a[1] - b[1]) > 1e-9:
                key = (str(net), "v", round(a[0], 3))
                lo, hi = sorted((a[1], b[1]))
            elif abs(a[1] - b[1]) < 1e-9 and abs(a[0] - b[0]) > 1e-9:
                key = (str(net), "h", round(a[1], 3))
                lo, hi = sorted((a[0], b[0]))
            else:
                continue
            groups.setdefault(key, []).append((lo, hi))
    out = []
    for (net, orient, coord), iv in groups.items():
        iv.sort()
        total = sum(hi - lo for lo, hi in iv)
        merged = []
        for lo, hi in iv:
            if merged and lo <= merged[-1][1] + 1e-6:
                merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
            else:
                merged.append((lo, hi))
        covered = sum(hi - lo for lo, hi in merged)
        extra = (total - covered) / K
        if extra > min_cells:
            out.append({"net": net, "orient": orient, "coord": coord,
                        "extra": round(extra, 4),
                        "segments": len(iv)})
    return out


def _mid(seg):
    return ((seg["p1"][0] + seg["p2"][0]) / 2.0, (seg["p1"][1] + seg["p2"][1]) / 2.0)

def _inside_bbox(point, bboxes):
    for box in bboxes or []:
        if (box[0] <= point[0] <= box[0] + box[2]
                and box[1] <= point[1] <= box[1] + box[3]):
            return True
    return False


def _fully_inside(seg, bboxes, inset=0.0):
    """两端点都落在同一个器件包围盒内（且离边界有 inset）→ 器件本体笔画，不参与网表。"""
    for box in bboxes or []:
        x0, y0, w, h = box
        x0, y0, w, h = x0 + inset, y0 + inset, w - 2 * inset, h - 2 * inset
        if w <= 0 or h <= 0:
            continue
        if (x0 <= seg["p1"][0] <= x0 + w and y0 <= seg["p1"][1] <= y0 + h
                and x0 <= seg["p2"][0] <= x0 + w and y0 <= seg["p2"][1] <= y0 + h):
            return True
    return False


def main(argv):
    svg_path = spec_path = geometry_path = json_path = None
    i = 0
    while i < len(argv):
        token = argv[i]
        if token == "--svg" and i + 1 < len(argv):
            svg_path = argv[i + 1]
            i += 2
        elif token == "--spec" and i + 1 < len(argv):
            spec_path = argv[i + 1]
            i += 2
        elif token == "--geometry" and i + 1 < len(argv):
            geometry_path = argv[i + 1]
            i += 2
        elif token == "--json" and i + 1 < len(argv):
            json_path = argv[i + 1]
            i += 2
        else:
            i += 1
    if not svg_path or not spec_path:
        raise SystemExit("用法：--svg out.svg --spec spec.json [--geometry out.geom.json]")
    with open(spec_path, "r", encoding="utf-8") as handle:
        spec = json.load(handle)
    if geometry_path is None:
        guess = os.path.splitext(svg_path)[0] + ".geom.json"
        geometry_path = guess if os.path.isfile(guess) else None
    geometry = None
    if geometry_path and os.path.isfile(geometry_path):
        with open(geometry_path, "r", encoding="utf-8") as handle:
            geometry = json.load(handle)
    geometry = geometry or {"pins": [], "bboxes": [], "dot_max_r": 0.3}
    svg_data = parse_svg(svg_path)
    report = compare(spec, svg_data, geometry)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if json_path:
        with open(json_path, "w", encoding="utf-8") as handle:
            handle.write(text)
    sys.stdout.write(text)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

