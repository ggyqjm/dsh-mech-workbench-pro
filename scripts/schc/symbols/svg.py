#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""SymbolSpec → SVG 编译器（纯标准库，无 matplotlib/cairo 依赖）。

坐标：SymbolSpec 为 y 向上；SVG 为 y 向下，本模块在发射时统一做 y → -y。
圆弧按 24 段折线采样（符号尺度下与真圆弧视觉等价，且不依赖 path 弧标志位）。
"""
from __future__ import annotations

import math
from typing import Any, Iterable, Sequence
from xml.sax.saxutils import escape

from .spec import SymbolSpec
from .transform import transform_spec

PT_PER_CELL = 72.27 / 2.54  # 1 格 = 1cm = 28.45pt（与 TikZ 发射口径一致）


def _pt(value: float) -> float:
    """pt → 格（SVG user unit）。规格里的 width/font 都是 pt。"""
    return float(value) / PT_PER_CELL


def _n(value: float) -> str:
    text = "%.4f" % float(value)
    text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _svg_text(text: str) -> str:
    return escape(str(text), {'"': "&quot;"})


def _svg_plain(text: str) -> str:
    """把旧画法里的 mathtext（$...$、_下标、^上标）压成纯文本。"""
    raw = str(text).replace("$", "")
    raw = raw.replace("\\mathrm{", "").replace("\\overline{", "")
    raw = raw.replace("{", "").replace("}", "")
    return _svg_text(raw)


def _points(pts: Iterable[Iterable[float]]) -> str:
    return " ".join("%s,%s" % (_n(x), _n(-float(y))) for x, y in pts)


def _arc_points(prim: dict[str, Any], samples: int = 24) -> list[tuple[float, float]]:
    cx, cy = [float(v) for v in prim.get("c", [0, 0])]
    rx = float(prim.get("r", 0.0))
    ry = float(prim.get("ry", rx))
    a1 = float(prim.get("start", 0.0))
    a2 = float(prim.get("end", 0.0))
    pts = []
    for idx in range(samples + 1):
        ang = math.radians(a1 + (a2 - a1) * idx / samples)
        pts.append((cx + rx * math.cos(ang), cy + ry * math.sin(ang)))
    return pts


def render_primitive(prim: dict[str, Any], *, color: str = "#000000") -> str:
    """单个图元 → SVG 元素字符串（无缩进）。"""
    op = prim.get("op")
    width = _n(_pt(float(prim.get("width", 1.4))))
    stroke = 'stroke="%s" stroke-width="%s" stroke-linecap="round" stroke-linejoin="round"' % (
        color, width)
    dash = prim.get("dash")
    if dash and len(dash) >= 2:
        stroke += ' stroke-dasharray="%s %s"' % (_n(_pt(float(dash[0]))),
                                                _n(_pt(float(dash[1]))))
    if op == "line" or op == "polyline":
        pts = prim.get("pts", [])
        if len(pts) < 2:
            return ""
        return '<polyline points="%s" fill="none" %s/>' % (_points(pts), stroke)
    if op == "polygon":
        pts = prim.get("pts", [])
        if len(pts) < 3:
            return ""
        fill = color if prim.get("fill") else "none"
        return '<polygon points="%s" fill="%s" %s/>' % (_points(pts), fill, stroke)
    if op == "rect":
        x0, y0, x1, y1 = [float(v) for v in prim.get("rect", [0, 0, 0, 0])]
        left, top = min(x0, x1), -max(y0, y1)
        return '<rect x="%s" y="%s" width="%s" height="%s" fill="none" %s/>' % (
            _n(left), _n(top), _n(abs(x1 - x0)), _n(abs(y1 - y0)), stroke)
    if op == "circle":
        cx, cy = [float(v) for v in prim.get("c", [0, 0])]
        fill = color if prim.get("fill") else "none"
        return '<circle cx="%s" cy="%s" r="%s" fill="%s" %s/>' % (
            _n(cx), _n(-cy), _n(float(prim.get("r", 0.0))), fill, stroke)
    if op == "arc":
        pts = _arc_points(prim)
        return '<polyline points="%s" fill="none" %s/>' % (_points(pts), stroke)
    if op == "text":
        x, y = [float(v) for v in prim.get("at", [0, 0])]
        size = _pt(float(prim.get("size", 1.0)) * 9.0)
        anchor = {"left": "start", "right": "end", "center": "middle"}.get(
            str(prim.get("ha", "center")), "middle")
        weight = ' font-weight="bold"' if str(prim.get("weight", "")) == "bold" else ""
        rot = float(prim.get("rotation", 0.0))
        transform = ''
        if abs(rot) > 1e-9:
            transform = ' transform="rotate(%s %s %s)"' % (_n(-rot), _n(x), _n(-y))
        return ('<text x="%s" y="%s" font-family="sans-serif" font-size="%s" '
                'text-anchor="%s" dominant-baseline="middle"%s%s>%s</text>'
                % (_n(x), _n(-y), _n(size), anchor, weight, transform,
                   _svg_plain(prim.get("text", ""))))
    raise ValueError("unknown primitive op %r" % (op,))


def compile_symbol(spec: SymbolSpec, *, pose: dict[str, Any] | None = None,
                   style: dict[str, Any] | None = None, margin: float = 0.15,
                   standalone: bool = True) -> str:
    """编译一个符号为 SVG（默认完整 `<svg>` 文档）。"""
    target = spec
    if pose:
        target = transform_spec(spec, rot=int(pose.get("rot", 0)),
                               mirror=int(pose.get("mirror", 0)),
                               origin=(float(pose.get("x", 0.0)),
                                       float(pose.get("y", 0.0))))
    color = str((style or {}).get("color", "#000000"))
    x0, y0, x1, y1 = [float(v) for v in target.bbox]
    vb = [x0 - margin, -(y1 + margin), (x1 - x0) + 2 * margin,
          (y1 - y0) + 2 * margin]
    body = [render_primitive(prim, color=color)
            for prim in target.body + target.texts]
    body = [item for item in body if item]
    if not standalone:
        return "\n".join(body)
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="%s %s %s %s" '
            'width="%scm" height="%scm">\n<title>%s</title>\n<g>\n%s\n</g>\n</svg>'
            % (_n(vb[0]), _n(vb[1]), _n(vb[2]), _n(vb[3]),
               _n(vb[2]), _n(vb[3]), _svg_text(target.kind),
               "\n".join("  " + item for item in body)))


def compile_sheet(specs: Sequence[SymbolSpec], *, columns: int = 8,
                  cell: float = 2.4, label: bool = True,
                  style: dict[str, Any] | None = None) -> str:
    """整库 → 单张 SVG 符号表。"""
    items = list(specs)
    cols = max(1, int(columns))
    rows = (len(items) + cols - 1) // cols
    width = cols * cell + 1.0
    height = rows * cell + 1.0
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="-1 -1 %s %s" '
             'width="%d" height="%d">' % (_n(width), _n(height),
                                           int(width * 100), int(height * 100))]
    for idx, spec in enumerate(items):
        row, col = divmod(idx, cols)
        ox = col * cell
        oy = row * cell
        parts.append('  <g transform="translate(%s,%s)">' % (_n(ox), _n(oy)))
        inner = compile_symbol(spec, standalone=False, style=style)
        parts.extend("    " + line for line in inner.splitlines() if line.strip())
        if label:
            parts.append('    <text x="0" y="%s" font-family="sans-serif" '
                         'font-size="%s" text-anchor="middle">%s</text>'
                         % (_n(cell * 0.42), _n(_pt(4.0)), _svg_text(spec.kind)))
        parts.append("  </g>")
    parts.append("</svg>")
    return "\n".join(parts)


def compile_library(specs: Iterable[SymbolSpec]) -> str:
    return "\n\n".join(compile_symbol(spec) for spec in specs)


__all__ = ["render_primitive", "compile_symbol", "compile_sheet", "compile_library"]
