#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""SymbolSpec → TikZ 编译器。

一个 SymbolSpec 编译为一个 TikZ scope 片段；`compile_sheet` 把整库排成
符号表（standalone 文档，可直接 tectonic/pdflatex 编译）。

坐标单位 = 1 格；线宽单位 = pt（与规格里的 width 同值）。
"""
from __future__ import annotations

import math
from typing import Any, Iterable, Sequence

from .spec import SymbolSpec
from .transform import transform_spec

# TeX 文本替换表：符号里出现的非 ASCII 字形统一走数学模式，避免字体缺字。
_TEX_REPLACEMENTS = (
    ("−", "$-$"), ("–", "--"), ("×", "$\\times$"), ("≥", "$\\geq$"),
    ("≤", "$\\leq$"), ("▽", "$\\nabla$"), ("°", "${}^\\circ$"),
    ("Ω", "$\\Omega$"), ("μ", "$\\mu$"), ("Q̄", "$\\overline{\\mathrm{Q}}$"),
    ("Q̅", "$\\overline{\\mathrm{Q}}$"), ("±", "$\\pm$"),
)


def _n(value: float) -> str:
    """稳定数字格式：最多 4 位小数，去掉多余的 0。"""
    text = "%.4f" % float(value)
    text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _point(x: float, y: float) -> str:
    return "(%s,%s)" % (_n(x), _n(y))


def _tex_text(text: str) -> str:
    """把图元文本转成可编译的 TeX 片段（保留既有 $...$ 数学）。"""
    raw = str(text)
    for src, dst in _TEX_REPLACEMENTS:
        raw = raw.replace(src, dst)
    # 已经含 $ 的按作者写好的数学/普通混排处理，只转义普通段里的特殊字符。
    parts = raw.split("$")
    for idx in range(0, len(parts), 2):
        part = parts[idx]
        for ch, rep in (("\\", "\\textbackslash{}"), ("&", "\\&"), ("%", "\\%"),
                        ("#", "\\#"), ("_", "\\_"), ("{", "\\{"), ("}", "\\}")):
            part = part.replace(ch, rep)
        parts[idx] = part
    return "$".join(parts)


def _opts(prim: dict[str, Any], *, fill: bool = False) -> list[str]:
    opts: list[str] = []
    width = float(prim.get("width", 1.4))
    opts.append("line width=%spt" % _n(width))
    dash = prim.get("dash")
    if dash:
        vals = [float(v) for v in dash]
        if len(vals) >= 2:
            opts.append("dash pattern=on %spt off %spt" % (_n(vals[0]), _n(vals[1])))
    if fill:
        opts.append("fill=black")
    return opts


def _arc_start(prim: dict[str, Any]) -> tuple[float, float]:
    cx, cy = [float(v) for v in prim.get("c", [0, 0])]
    rx = float(prim.get("r", 0.0))
    ry = float(prim.get("ry", rx))
    a1 = math.radians(float(prim.get("start", 0.0)))
    return (cx + rx * math.cos(a1), cy + ry * math.sin(a1))


def render_primitive(prim: dict[str, Any]) -> str:
    """单个图元 → TikZ 语句（不含缩进）。"""
    op = prim.get("op")
    if op in ("line", "polyline"):
        pts = prim.get("pts", [])
        if len(pts) < 2:
            return ""
        body = " -- ".join(_point(x, y) for x, y in pts)
        return "\\draw[%s] %s;" % (",".join(_opts(prim)), body)
    if op == "polygon":
        pts = prim.get("pts", [])
        if len(pts) < 3:
            return ""
        body = " -- ".join(_point(x, y) for x, y in pts)
        opts = _opts(prim, fill=bool(prim.get("fill")))
        if prim.get("fill"):
            return "\\filldraw[%s] %s -- cycle;" % (",".join(opts), body)
        return "\\draw[%s] %s -- cycle;" % (",".join(opts), body)
    if op == "rect":
        x0, y0, x1, y1 = [float(v) for v in prim.get("rect", [0, 0, 0, 0])]
        return "\\draw[%s] %s rectangle %s;" % (
            ",".join(_opts(prim)), _point(x0, y0), _point(x1, y1))
    if op == "circle":
        cx, cy = [float(v) for v in prim.get("c", [0, 0])]
        r = float(prim.get("r", 0.0))
        opts = _opts(prim, fill=bool(prim.get("fill")))
        cmd = "\\filldraw" if prim.get("fill") else "\\draw"
        return "%s[%s] %s circle[radius=%s];" % (
            cmd, ",".join(opts), _point(cx, cy), _n(r))
    if op == "arc":
        cx, cy = [float(v) for v in prim.get("c", [0, 0])]
        rx = float(prim.get("r", 0.0))
        ry = float(prim.get("ry", rx))
        a1 = float(prim.get("start", 0.0))
        a2 = float(prim.get("end", 0.0))
        start = _arc_start(prim)
        if abs(rx - ry) < 1e-9:
            geo = "radius=%s" % _n(rx)
        else:
            geo = "x radius=%s, y radius=%s" % (_n(rx), _n(ry))
        return "\\draw[%s] %s arc[start angle=%s, end angle=%s, %s];" % (
            ",".join(_opts(prim)), _point(*start), _n(a1), _n(a2), geo)
    if op == "text":
        x, y = [float(v) for v in prim.get("at", [0, 0])]
        size = float(prim.get("size", 1.0)) * 9.0
        font = "\\fontsize{%s}{%s}\\selectfont" % (_n(size), _n(size * 1.2))
        if str(prim.get("weight", "")) == "bold":
            font = "\\bfseries " + font
        anchor = {"left": "west", "right": "east", "center": "center"}.get(
            str(prim.get("ha", "center")), "center")
        rot = float(prim.get("rotation", 0.0))
        extra = ", rotate=%s" % _n(rot) if abs(rot) > 1e-9 else ""
        return "\\node[anchor=%s, inner sep=0pt, font=%s%s] at %s {%s};" % (
            anchor, font, extra, _point(x, y), _tex_text(prim.get("text", "")))
    raise ValueError("unknown primitive op %r" % (op,))


def compile_symbol(spec: SymbolSpec, *, pose: dict[str, Any] | None = None,
                   style: dict[str, Any] | None = None) -> str:
    """编译一个符号为 TikZ 片段（可选位姿）。

    pose: {"x","y","rot","mirror"}（与 DesignIR.Pose 同形）。
    style: 目前支持 {"color": "black"}，颜色写入每个 draw 选项。
    """
    target = spec
    if pose:
        target = transform_spec(spec, rot=int(pose.get("rot", 0)),
                               mirror=int(pose.get("mirror", 0)),
                               origin=(float(pose.get("x", 0.0)),
                                       float(pose.get("y", 0.0))))
    color = str((style or {}).get("color", "black"))
    prefix = "color=%s," % color if color not in ("black", "#000", "#000000") else ""
    lines = ["%% symbol %s (%s)" % (target.kind, target.klass)]
    for prim in target.body + target.texts:
        code = render_primitive(prim)
        if not code:
            continue
        if prefix and code.startswith(("\\draw[", "\\filldraw[")):
            head, rest = code.split("[", 1)
            code = "%s[%s%s" % (head, prefix, rest)
        lines.append("  " + code)
    return "\n".join(lines)


def compile_sheet(specs: Sequence[SymbolSpec], *, columns: int = 8,
                  cell_cm: float = 2.4, label: bool = True,
                  style: dict[str, Any] | None = None) -> str:
    """整库 → standalone TikZ 符号表。"""
    items = list(specs)
    cols = max(1, int(columns))
    rows = (len(items) + cols - 1) // cols
    out = ["\\documentclass[border=6pt]{standalone}",
           "\\usepackage{tikz}",
           "\\begin{document}",
           "\\begin{tikzpicture}[x=1cm,y=1cm]"]
    for idx, spec in enumerate(items):
        row, col = divmod(idx, cols)
        ox = col * cell_cm
        oy = -row * cell_cm
        body = compile_symbol(spec, pose={"x": ox, "y": oy, "rot": 0, "mirror": 0},
                             style=style)
        out.append("  \\begin{scope}")
        out.extend("    " + ln for ln in body.splitlines() if not ln.startswith("%"))
        if label:
            out.append("    \\node[anchor=north, font=\\tiny] at (%s,%s) {%s};"
                       % (_n(ox), _n(oy - 0.95), _tex_text(spec.kind)))
        out.append("  \\end{scope}")
    out += ["\\end{tikzpicture}", "\\end{document}", ""]
    return "\n".join(out)


def compile_library(specs: Iterable[SymbolSpec]) -> str:
    """整库 → 单文件 TikZ 片段集合（每个符号一个 scope，原点不偏移）。"""
    return "\n\n".join(compile_symbol(spec) for spec in specs)


__all__ = ["render_primitive", "compile_symbol", "compile_sheet", "compile_library"]
