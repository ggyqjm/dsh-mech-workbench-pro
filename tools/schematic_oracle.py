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

TOL = 1e-3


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
    color = node.get("stroke") or ""
    style = node.get("style") or ""
    matched = re.search(r"stroke\s*:\s*([#a-zA-Z0-9]+)", style)
    if matched:
        color = matched.group(1)
    if not color:
        return True  # 默认黑
    color = color.lower()
    return color in ("#000", "#000000", "black", "rgb(0,0,0)")


def parse_svg(path):
    """返回 {"segments": [{p1,p2,width}], "circles": [{c,r}], "texts": N}。"""
    root = ET.parse(path).getroot()
    segments = []
    circles = []
    texts = 0

    def walk(node, matrix):
        tag = node.tag.split("}")[-1]
        local = _parse_transform(node.get("transform"))
        a1, b1, c1, d1, e1, f1 = matrix
        a2, b2, c2, d2, e2, f2 = local
        combined = (a1 * a2 + c1 * b2, b1 * a2 + d1 * b2,
                    a1 * c2 + c1 * d2, b1 * c2 + d1 * d2,
                    a1 * e2 + c1 * f2 + e1, b1 * e2 + d1 * f2 + f1)
        if tag == "line" and _is_black(node):
            width = _stroke_width(node)
            if width is None or 0.5 <= width <= 2.0:
                try:
                    p1 = _apply(combined, float(node.get("x1", 0)), float(node.get("y1", 0)))
                    p2 = _apply(combined, float(node.get("x2", 0)), float(node.get("y2", 0)))
                    segments.append({"p1": p1, "p2": p2, "width": width or 1.0})
                except ValueError:
                    pass
        elif tag == "path" and _is_black(node):
            width = _stroke_width(node)
            if width is None or 0.5 <= width <= 2.0:
                data = node.get("d", "")
                for sub in re.split(r"(?=[MmLl])", data):
                    nums = [float(v) for v in
                            re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", sub)]
                    if not nums:
                        continue
                    if sub[:1] in ("M", "m") and "L" in sub and len(nums) >= 4:
                        for idx in range(0, len(nums) - 3, 2):
                            p1 = _apply(combined, nums[idx], nums[idx + 1])
                            p2 = _apply(combined, nums[idx + 2], nums[idx + 3])
                            segments.append({"p1": p1, "p2": p2, "width": width or 1.0})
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
    cross = abs((b[0] - a[0]) * (point[1] - a[1]) - (b[1] - a[1]) * (point[0] - a[0]))
    if cross > 1e-6:
        return False
    dot = (point[0] - a[0]) * (b[0] - a[0]) + (point[1] - a[1]) * (b[1] - a[1])
    length_sq = (b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2
    return -TOL <= dot <= length_sq + TOL


def build_connectivity(segments, dots):
    """返回 (DSU, 交点列表)。连通规则：共享端点，或交点处有实心圆。"""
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
                            if not shared and any(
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
    ground = spec.get("ground")
    if ground not in nodes:
        for node in nodes:
            if str(node).lower() in ("0", "gnd", "ground", "地"):
                ground = node
                break
    return {"nodes": nodes, "edges": edges, "ground": ground}


def compare(spec, svg_data, geometry):
    expected = expected_netlist(spec)
    segments = [s for s in svg_data["segments"]
                if not _inside_bbox(_mid(s), geometry["bboxes"])]
    dots = [{"c": d["c"], "r": d["r"]} for d in svg_data["circles"]
            if d["r"] <= geometry.get("dot_max_r", 0.3)]
    dsu, intersections = build_connectivity(segments, dots)

    pins = geometry.get("pins") or []
    mismatch = []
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

    # 每个引脚找最近的导线端点/交点（容差 1e-3）
    comp_of_node = {}
    orphans = []
    for pin in pins:
        point = (pin["x"], pin["y"])
        key = _quant(point)
        if key in dsu.parent:
            comp = dsu.find(key)
        else:
            nearest, best = None, 1e9
            for seg in segments:
                for endpoint in (seg["p1"], seg["p2"]):
                    dist = math.hypot(endpoint[0] - point[0], endpoint[1] - point[1])
                    if dist < best:
                        nearest, best = endpoint, dist
            if nearest is not None and best <= TOL:
                comp = dsu.find(_quant(nearest))
            else:
                orphans.append(pin)
                continue
        comp_of_node.setdefault(str(pin["node"]), set()).add(comp)

    for pin in orphans:
        mismatch.append({"kind": "floating",
                         "detail": "%s 的引脚 %s 悬空（最近导线端点 > %.3g px）"
                                   % (pin["name"], pin["pin"], TOL),
                         "where": [pin["x"], pin["y"]]})
    for node, comps in comp_of_node.items():
        if len(comps) > 1:
            mismatch.append({"kind": "open",
                             "detail": "节点 %s 的引脚分布在 %d 个互不连通的走线分量里"
                                       % (node, len(comps)),
                             "where": None})
    all_comps = {comp for comps in comp_of_node.values() for comp in comps}
    expected_components = len(expected["nodes"])
    drawn_components = len({dsu.find(_quant(s["p1"])) for s in segments})
    if drawn_components < expected_components and not mismatch:
        mismatch.append({"kind": "short",
                         "detail": "走线连通分量 %d < 网表节点数 %d（疑似短接）"
                                   % (drawn_components, expected_components),
                         "where": None})
    if expected["ground"] is not None:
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
        "stats": {"segments": len(segments), "dots": len(dots),
                  "labels": svg_data["texts"], "crossings": len(intersections)},
    }


def _mid(seg):
    return ((seg["p1"][0] + seg["p2"][0]) / 2.0, (seg["p1"][1] + seg["p2"][1]) / 2.0)


def _inside_bbox(point, bboxes):
    for box in bboxes or []:
        if (box[0] <= point[0] <= box[0] + box[2]
                and box[1] <= point[1] <= box[1] + box[3]):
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
