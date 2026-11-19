#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.9.0 D1：数字门级图判据的 SVG 墨迹解析共享层。

判据口径（任务书 §5/§7.5）：吃最终 SVG 墨迹，不吃计划坐标。本模块从
渲染产物（.png 旁的 .svg 与 .geom.json sidecar）提取：
  * 轴对齐闭合矩形（D1/D2/D4 的门体）；
  * <use data-text> 字形簇（D3 居中 / E1 运算符字符身份——dvisvgm 带
    data-text 属性，字符身份直接来自墨迹元数据，无需猜字形）；
  * 导线段连通分量（E3/E4 的"从画出的图重建连接"——段端点并查集，
    十字交叉不共端点故不合并）；
  * 结点黑点 / 反相泡 / 端口圆（按半径与位置区分）。

坐标系：SVG pt；sidecar.affine.k = pt/格。所有"格"判定都经 k 折算。
"""

import json
import math
import os
import xml.etree.ElementTree as ET

SVG_NS = "{http://www.w3.org/2000/svg}"
PT_PER_CM = 28.34645669


def sidecar_path_for(out_png):
    return out_png[:-4] + ".geom.json"


def svg_path_for(out_png):
    return out_png[:-4] + ".svg"


def _matrix_parts(transform):
    """matrix(a,b,c,d,e,f) → 六元组；无 transform → 单位阵。"""
    if not transform:
        return (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    body = transform.split("(")[1].split(")")[0]
    vals = [float(v) for v in body.replace(",", " ").split()]
    return tuple(vals)


def _apply(m, x, y):
    a, b, c, d, e, f = m
    return (a * x + c * y + e, b * x + d * y + f)


def parse_glyphs(svg_path):
    """全部 <use data-text> 字形：{text, pos(基线插入点), size(pt), matrix}。"""
    root = ET.parse(svg_path).getroot()
    out = []
    for u in root.iter(SVG_NS + "use"):
        text = u.get("data-text")
        if text is None:
            continue
        m = _matrix_parts(u.get("transform"))
        out.append({"text": text, "m": m,
                    "pos": (m[4], m[5]), "size": abs(m[0])})
    return out


def parse_rects(svg_path):
    """轴对齐闭合路径矩形：[(x0, y0, x1, y1)]（SVG pt，y 向下）。"""
    root = ET.parse(svg_path).getroot()
    rects = []
    for p in root.iter(SVG_NS + "path"):
        d = p.get("d") or ""
        if p.get("fill", "none") not in ("none", None):
            continue                    # 字形/填充不是边框
        if p.get("stroke", "#000") in ("none", None):
            continue
        m = _matrix_parts(p.get("transform"))
        tokens = []
        for tok in __import__("re").findall(
                r"[A-Za-z]|[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", d):
            tokens.append(tok)
        pts = []
        u = None             # 用户空间当前点（H/V 相对基准）
        ustart = None
        i = 0
        ok = True
        while i < len(tokens):
            t = tokens[i]
            if t.isalpha():
                cmd = t.upper()
                if cmd in ("M", "L"):
                    x, y = float(tokens[i + 1]), float(tokens[i + 2])
                    u = (x, y)
                    if cmd == "M":
                        ustart = u
                        pts = [_apply(m, *u)]
                    else:
                        pts.append(_apply(m, *u))
                    i += 3
                    continue
                if cmd == "H":
                    x = float(tokens[i + 1])
                    u = (x, u[1])
                    pts.append(_apply(m, *u))
                    i += 2
                    continue
                if cmd == "V":
                    y = float(tokens[i + 1])
                    u = (u[0], y)
                    pts.append(_apply(m, *u))
                    i += 2
                    continue
                if cmd == "Z":
                    if ustart is not None:
                        pts.append(_apply(m, *ustart))
                    u = ustart
                    i += 1
                    continue
                ok = False          # 有曲线：不是矩形
                break
            i += 1
        if ok and len(pts) == 5 and ustart is not None:
            xs = sorted(set(round(p[0], 2) for p in pts))
            ys = sorted(set(round(p[1], 2) for p in pts))
            if len(xs) == 2 and len(ys) == 2:
                rects.append((xs[0], ys[0], xs[1], ys[1]))
    return rects


def parse_sidecar(out_png):
    path = sidecar_path_for(out_png)
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def gate_borders(sidecar, svg_rects=None):
    """门体矩形：{gate_name: (x0,y0,x1,y1)}（SVG pt）。

    主路径：sidecar.block_borders（v1.9.0 起带 name；rect 是 [x,y,w,h]）。
    回退（v1.8.8 基线产物，block_borders 无 name）：按序取 SVG 轴对齐
    矩形 ↔ sidecar.block_types 中的门类型顺序配对（基线 HA：2 矩形 ↔
    [XOR, AND]）。仅用于 B1 基线复验。
    """
    out = {}
    for entry in sidecar.get("block_borders") or []:
        t = str(entry.get("type") or "").upper()
        if t not in ("AND", "NAND", "OR", "NOR", "XOR", "XNOR", "NOT", "BUFFER"):
            continue
        r = entry["rect"]
        name = str(entry.get("name") or "")
        if not name:
            continue
        out[name] = (r[0], r[1], r[0] + r[2], r[1] + r[3])
    if out:
        return out
    if not svg_rects:
        return out
    # 门名顺序从 pins 表恢复（sidecar pins 按块序排列；基线产物无 name）。
    gate_names = []
    for p in sidecar.get("pins") or []:
        nm = str(p.get("name") or "")
        pn = str(p.get("pin") or "")
        if nm and pn in ("in1", "in2", "in", "out") and nm not in gate_names:
            gate_names.append(nm)
    for i, r in enumerate(svg_rects):
        if i < len(gate_names):
            out[gate_names[i]] = r
    return out


def rects_match(a, b, tol):
    return all(abs(a[i] - b[i]) <= tol for i in range(4))


def glyphs_in_rect(glyphs, rect, min_size=None):
    """矩形内（含边界 0.5pt 缓冲）的字形，按 x 排序。"""
    x0, y0, x1, y1 = rect
    hit = []
    for g in glyphs:
        px, py = g["pos"]
        if x0 - 0.5 <= px <= x1 + 0.5 and y0 - 0.5 <= py <= y1 + 0.5:
            if min_size is not None and g["size"] < min_size:
                continue
            hit.append(g)
    return sorted(hit, key=lambda g: g["pos"][0])


def glyph_cluster_box(glyphs_in):
    """字形簇的近似墨迹盒（基线插入点 + 0.72em 字面高）。"""
    xs0 = [g["pos"][0] for g in glyphs_in]
    xs1 = [g["pos"][0] + 0.75 * g["size"] for g in glyphs_in]
    ys0 = [g["pos"][1] - 0.75 * g["size"] for g in glyphs_in]
    ys1 = [g["pos"][1] + 0.05 * g["size"] for g in glyphs_in]
    return (min(xs0), min(ys0), max(xs1), max(ys1))


class InkComponents(object):
    """导线段端点并查集：共享端点（容差 tol pt）合并为同一连接分量。

    十字交叉的两根线不共端点 → 不合并（这正是"交叉不是连接"的墨迹
    口径）；T 分叉处干道拆段 + 支线端点共点 → 合并 ✓。
    端点重数单独计数（end_count）——结点分叉 = 某坐标处 ≥3 个段端点，
    坐标合并不能吞掉重数。
    """

    def __init__(self, svg_data, tol=0.6):
        self.tol = tol
        self.parent = {}
        self.end_count = {}

        def find(a):
            while self.parent[a] != a:
                self.parent[a] = self.parent[self.parent[a]]
                a = self.parent[a]
            return a

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                self.parent[ra] = rb

        for seg in svg_data.get("segments") or []:
            p1 = tuple(round(v, 2) for v in seg["p1"])
            p2 = tuple(round(v, 2) for v in seg["p2"])
            for p in (p1, p2):
                if p not in self.parent:
                    self.parent[p] = p
                self.end_count[p] = self.end_count.get(p, 0) + 1
            union(p1, p2)
        self._find = find

    def component_at(self, pt, radius=None):
        """最近分量 id；radius 默认 tol。找不到返回 None。"""
        radius = self.tol if radius is None else radius
        best, bd = None, radius
        for p in self.parent:
            d = math.hypot(p[0] - pt[0], p[1] - pt[1])
            if d <= bd:
                best, bd = self._find(p), d
        return best

    def points_of(self, comp):
        return [p for p in self.parent if self._find(p) == comp]

    def fork_point(self, comp, min_endpoints=3):
        """分量内端点重数 ≥min_endpoints 的坐标（结点分叉）；无则 None。"""
        for p in self.points_of(comp):
            if self.end_count.get(p, 0) >= min_endpoints:
                return p
        return None

    def fork_points(self, comp, min_endpoints=3):
        out = []
        for p in self.points_of(comp):
            if self.end_count.get(p, 0) >= min_endpoints:
                out.append(p)
        return sorted(out)


def load_figure(out_png):
    """渲染产物 → 判据输入包。"""
    import schematic_oracle
    svg_p = svg_path_for(out_png)
    rects = parse_rects(svg_p)
    side = parse_sidecar(out_png)
    return {
        "out": out_png,
        "svg": svg_p,
        "svg_data": schematic_oracle.parse_svg(svg_p),
        "rects": rects,
        "glyphs": parse_glyphs(svg_p),
        "sidecar": side,
        "gates": gate_borders(side, rects),
    }


def ink_span_cells(fig):
    """全图墨迹 x 跨度（格）。"""
    xs = []
    for seg in fig["svg_data"].get("segments") or []:
        xs.extend((seg["p1"][0], seg["p2"][0]))
    for r in fig["rects"]:
        xs.extend((r[0], r[2]))
    for c in fig["svg_data"].get("circles") or []:
        xs.append(c["c"][0])
    if not xs:
        return 0.0
    k = fig["sidecar"]["affine"]["k"]
    return (max(xs) - min(xs)) / k
