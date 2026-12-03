#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — LabeledIR → circuitikz/TikZ 出版渲染器。

职责边界（contract §4）：

    label.solve(...) -> LabeledIR
    render.tikz.build_tikz(labeled) -> FinalIR（TikZ 源 + 页面信息）
    render.tikz.render(labeled, out) -> 调 publish 落盘 PDF/PNG/SVG

实现要点：

* **符号真源**：SymbolSpec.body 的 7 种图元 ``line / polyline / polygon /
  rect / circle / arc / text`` 全部按 Spec 发射，渲染器不内置任何符号几何。
  位姿变换复用 ``schc.symbols.transform.transform_spec``（mirror → 旋转 →
  平移），与布局/布线/标注共用同一套约定。
* **坐标轴**：LabeledIR 的页面轴可以是 ``up``（数学坐标，place/route 的原生
  约定）或 ``down``（行序，SVG 原生约定），由 ``page_y_axis`` / 配置显式
  指定，缺省 ``up``。换算只在渲染边界做一次：统一变成 y-up 的绘图坐标。
* **页面**：页面尺寸 = 内容 bbox + margin（LabeledIR.page 优先）。用
  ``\\path[use as bounding box]`` 把页面锁死，publish 再按 ``cell_cm`` 定尺。
* **确定性**：所有遍历按 ref / 网名 / 坐标排序，数字统一 4 位小数；同一
  LabeledIR 两次构建得到逐字节相同的 TikZ 源。

本模块不 import 旧 ``schematic_grid`` / ``schematic_v2`` / ``tikz_emit`` /
``schematic_tikz``，也不 import ``place/*``、``route/*``、``frontend/*``。
"""
from __future__ import annotations

import hashlib
import math
import os
from typing import Any, Iterable, Mapping, Sequence

from ..geometry import Rect
from ..symbols.spec import SymbolSpec
from ..symbols.transform import transform_spec

# ---------------------------------------------------------------------------
# 默认配置
# ---------------------------------------------------------------------------
DEFAULT_CONFIG: dict[str, Any] = {
    # 页面：None = 用 LabeledIR["page"]，再退化为内容 bbox + margin
    "page": None,
    "margin": 0.30,          # 格；仅在没有显式 page 时生效
    "page_y_axis": None,     # "up" | "down"；None = 读 LabeledIR / 默认 up
    # 图元：线宽单位为 pt（1 格 = 1cm 的 TikZ 坐标系，publish 统一缩放）
    "wire_width": 0.70,
    "junction_radius": 0.045,
    "open_radius": 0.060,
    "leader_width": 0.35,
    # 字体：None = 读 LabeledIR["label_style"] / styles
    "font_family": None,
    "font_size_pt": None,
    "cell_cm": None,
    # 正交性：True 时非正交线段直接报错（出版通道默认放行并记录）
    "strict_orthogonal": False,
}

# TeX 文本替换表（与符号编译器同口径：常见非 ASCII 字形走数学模式）。
_TEX_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("−", "$-$"), ("–", "--"), ("—", "---"), ("×", "$\\times$"),
    ("≥", "$\\geq$"), ("≤", "$\\leq$"), ("≈", "$\\approx$"),
    ("±", "$\\pm$"), ("°", "${}^{\\circ}$"), ("Ω", "$\\Omega$"),
    ("μ", "$\\mu$"), ("µ", "$\\mu$"), ("π", "$\\pi$"),
    ("θ", "$\\theta$"), ("φ", "$\\varphi$"), ("ω", "$\\omega$"),
    ("α", "$\\alpha$"), ("β", "$\\beta$"), ("γ", "$\\gamma$"),
    ("λ", "$\\lambda$"), ("Δ", "$\\Delta$"), ("Σ", "$\\Sigma$"),
    ("∞", "$\\infty$"), ("·", "$\\cdot$"),
)

_FAMILY_TEX = {
    "serif": "\\rmfamily",
    "times": "\\rmfamily",
    "times new roman": "\\rmfamily",
    "宋体": "\\rmfamily",
    "simsun": "\\rmfamily",
    "sans": "\\sffamily",
    "sans-serif": "\\sffamily",
    "arial": "\\sffamily",
    "helvetica": "\\sffamily",
    "黑体": "\\sffamily",
    "simhei": "\\sffamily",
    "mono": "\\ttfamily",
    "monospace": "\\ttfamily",
    "consolas": "\\ttfamily",
}


# ---------------------------------------------------------------------------
# 数字 / 文本 / 选项格式化
# ---------------------------------------------------------------------------
def _num(value: float) -> str:
    """稳定数字格式：4 位小数、去尾零、-0 → 0。"""
    text = "%.4f" % float(value)
    text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "", "-") else text


def _point(x: float, y: float) -> str:
    return "(%s,%s)" % (_num(x), _num(y))


_TEXT_ESCAPES = {
    "\\": "\\textbackslash{}", "&": "\\&", "%": "\\%", "#": "\\#",
    "_": "\\_", "{": "\\{", "}": "\\}", "~": "\\textasciitilde{}",
    "^": "\\textasciicircum{}", "$": "\\$",
}


def _escape_text_part(part: str) -> str:
    """逐字符转义，避免"先替换反斜杠、再转义其产物花括号"的二次转义。"""
    return "".join(_TEXT_ESCAPES.get(ch, ch) for ch in part)


def _tex_text(text: object) -> str:
    """图元/标签文本 → 可编译 TeX（保留作者写的 $...$ 数学段）。"""
    raw = str(text)
    for src, dst in _TEX_REPLACEMENTS:
        raw = raw.replace(src, dst)
    if raw.count("$") % 2 == 1:      # 不成对的 $ 按普通字符处理
        return _escape_text_part(raw)
    parts = raw.split("$")
    for idx in range(0, len(parts), 2):
        parts[idx] = _escape_text_part(parts[idx])
    return "$".join(parts)


def _family_tex(family: str | None) -> str:
    key = str(family or "serif").strip().lower()
    return _FAMILY_TEX.get(key, "\\rmfamily")


def _font_command(size_pt: float, family: str | None = None,
                  weight: str | None = None) -> str:
    size = max(float(size_pt), 0.1)
    lead = size * 1.2
    command = "\\fontsize{%s}{%s}\\selectfont" % (_num(size), _num(lead))
    if str(weight or "") == "bold":
        command = "\\bfseries " + command
    return "%s%s" % (_family_tex(family), command)


def _prim_options(prim: Mapping[str, Any], *, fill: bool = False) -> list[str]:
    opts: list[str] = ["line width=%spt" % _num(float(prim.get("width", 1.4)))]
    dash = prim.get("dash")
    if isinstance(dash, (list, tuple)) and len(dash) >= 2:
        opts.append("dash pattern=on %spt off %spt"
                    % (_num(float(dash[0])), _num(float(dash[1]))))
    if fill:
        opts.append("fill=black")
    return opts


# ---------------------------------------------------------------------------
# SymbolSpec body 图元 → TikZ 语句（7 种 op 全覆盖）
# ---------------------------------------------------------------------------
def render_primitive(prim: Mapping[str, Any], *, family: str | None = None) -> str:
    """单个 SymbolSpec 图元 → TikZ 语句（不含缩进，不含颜色）。"""
    op = str(prim.get("op", ""))
    if op in ("line", "polyline"):
        pts = prim.get("pts")
        if not pts and op == "line":           # 兼容 {"op":"line","a":[..],"b":[..]}
            pts = [prim.get("a") or [0, 0], prim.get("b") or [0, 0]]
        pts = pts or []
        if len(pts) < 2:
            return ""
        body = " -- ".join(_point(float(x), float(y)) for x, y in pts)
        return "\\draw[%s] %s;" % (",".join(_prim_options(prim)), body)
    if op == "polygon":
        pts = prim.get("pts") or []
        if len(pts) < 3:
            return ""
        body = " -- ".join(_point(float(x), float(y)) for x, y in pts)
        filled = bool(prim.get("fill"))
        opts = _prim_options(prim, fill=filled)
        command = "\\filldraw" if filled else "\\draw"
        return "%s[%s] %s -- cycle;" % (command, ",".join(opts), body)
    if op == "rect":
        raw = prim.get("rect") or [0, 0, 0, 0]
        x0, y0, x1, y1 = (float(v) for v in raw)
        return "\\draw[%s] %s rectangle %s;" % (
            ",".join(_prim_options(prim)), _point(x0, y0), _point(x1, y1))
    if op == "circle":
        c = prim.get("c") or [0, 0]
        cx, cy = float(c[0]), float(c[1])
        radius = float(prim.get("r", 0.0))
        filled = bool(prim.get("fill"))
        opts = _prim_options(prim, fill=filled)
        command = "\\filldraw" if filled else "\\draw"
        return "%s[%s] %s circle[radius=%s];" % (
            command, ",".join(opts), _point(cx, cy), _num(radius))
    if op == "arc":
        c = prim.get("c") or [0, 0]
        cx, cy = float(c[0]), float(c[1])
        rx = float(prim.get("r", 0.0))
        ry = float(prim.get("ry", rx))
        start = float(prim.get("start", 0.0))
        end = float(prim.get("end", 0.0))
        # TikZ 的 arc 从 start 逆时针画到 end；顺时针存储的弧交换端点后
        # 画出的点集相同（描边无方向）。
        if end < start:
            start, end = end, start
        a1 = math.radians(start)
        sx = cx + rx * math.cos(a1)
        sy = cy + ry * math.sin(a1)
        if abs(rx - ry) < 1e-9:
            geometry = "radius=%s" % _num(rx)
        else:
            geometry = "x radius=%s, y radius=%s" % (_num(rx), _num(ry))
        return "\\draw[%s] %s arc[start angle=%s, end angle=%s, %s];" % (
            ",".join(_prim_options(prim)), _point(sx, sy),
            _num(start), _num(end), geometry)
    if op == "text":
        at = prim.get("at") or [0, 0]
        x, y = float(at[0]), float(at[1])
        size = float(prim.get("size", 1.0)) * 9.0
        anchor = {"left": "west", "right": "east"}.get(
            str(prim.get("ha", prim.get("anchor", "center"))), "center")
        rotation = float(prim.get("rotation", 0.0))
        extra = ", rotate=%s" % _num(rotation) if abs(rotation) > 1e-9 else ""
        return "\\node[anchor=%s, inner sep=0pt, font=%s%s] at %s {%s};" % (
            anchor,
            _font_command(size, family, prim.get("weight")),
            extra, _point(x, y), _tex_text(prim.get("text", "")))
    raise ValueError("unknown SymbolSpec primitive op %r" % (op,))


# ---------------------------------------------------------------------------
# 输入归一化
# ---------------------------------------------------------------------------
def _symbol_registry(symbols: Any) -> dict[str, SymbolSpec]:
    """接受 dict[str, SymbolSpec|dict]、list 或带 .symbols 的对象。"""
    if symbols is None:
        return {}
    items: Iterable[tuple[str, Any]]
    if isinstance(symbols, Mapping):
        items = [(str(k), v) for k, v in symbols.items()]
    elif isinstance(symbols, (list, tuple)):
        items = [((v.get("kind") if isinstance(v, Mapping) else getattr(v, "kind", ""))
                  or "", v) for v in symbols]
    else:
        inner = getattr(symbols, "symbols", None)
        if isinstance(inner, Mapping):
            items = [(str(k), v) for k, v in inner.items()]
        else:
            raise TypeError("symbols must be a mapping/list of SymbolSpec, got %r"
                            % (type(symbols),))
    out: dict[str, SymbolSpec] = {}
    for kind, value in items:
        key = str(kind)
        if isinstance(value, SymbolSpec):
            out[key] = value
        elif isinstance(value, Mapping):
            data = dict(value)
            data.setdefault("kind", key)
            out[key] = SymbolSpec.from_dict(data)
        elif hasattr(value, "pins") and hasattr(value, "body"):
            out[key] = SymbolSpec.from_dict({
                "kind": getattr(value, "kind", key),
                "class": getattr(value, "klass", "passive"),
                "pins": list(getattr(value, "pins", [])),
                "body": list(getattr(value, "body", [])),
                "bbox": list(getattr(value, "bbox", [-0.5, -0.5, 0.5, 0.5])),
            })
        else:
            raise TypeError("symbol registry value for %r must be SymbolSpec/dict" % key)
    return out


def _pose_dict(value: Any) -> dict[str, float]:
    if value is None:
        return {"x": 0.0, "y": 0.0, "rot": 0, "mirror": 0}
    if isinstance(value, Mapping):
        return {"x": float(value.get("x", 0.0)), "y": float(value.get("y", 0.0)),
                "rot": int(value.get("rot", 0)), "mirror": int(value.get("mirror", 0))}
    return {"x": float(getattr(value, "x", 0.0)),
            "y": float(getattr(value, "y", 0.0)),
            "rot": int(getattr(value, "rot", 0)),
            "mirror": int(getattr(value, "mirror", 0))}


def _cfg(config: Mapping[str, Any] | None) -> dict[str, Any]:
    out = dict(DEFAULT_CONFIG)
    out.update(dict(config or {}))
    return out


def _page_axis(labeled: Mapping[str, Any], config: Mapping[str, Any],
               coordinate_space: Mapping[str, Any] | None = None) -> str:
    raw = config.get("page_y_axis")
    if raw is None and isinstance(coordinate_space, Mapping):
        raw = coordinate_space.get("y_axis")
    if raw is None:
        raw = labeled.get("page_y_axis")
    if raw is None:
        space = labeled.get("coordinate_space")
        if isinstance(space, Mapping):
            raw = space.get("y_axis")
    axis = str(raw or "up").strip().lower()
    if axis not in ("up", "down"):
        raise ValueError("page_y_axis must be 'up' or 'down', got %r" % (raw,))
    return axis


def _components_of(labeled: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = labeled.get("components")
    if raw is None:
        raise ValueError(
            "LabeledIR 缺少 components（renderer 需要 [{ref,kind,pose,params}] 才能画符号本体）")
    if not isinstance(raw, (list, tuple)):
        raise TypeError("LabeledIR['components'] must be a list, got %r" % (type(raw),))
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, Mapping):
            raise TypeError("components entries must be mappings, got %r" % (type(item),))
        ref = str(item.get("ref", ""))
        if not ref:
            raise ValueError("component entry missing ref: %r" % (dict(item),))
        if ref in seen:
            raise ValueError("duplicate component ref %r in LabeledIR" % ref)
        seen.add(ref)
        out.append({"ref": ref, "kind": str(item.get("kind", "")),
                    "pose": _pose_dict(item.get("pose")),
                    "params": dict(item.get("params") or {})})
    return sorted(out, key=lambda c: c["ref"])


def _spec_for(specs: Mapping[str, SymbolSpec], kind: str, ref: str) -> SymbolSpec:
    try:
        return specs[kind]
    except KeyError:
        raise KeyError("symbol kind %r of %r not found in LabeledIR['symbols'] "
                       "or supplied registry" % (kind, ref)) from None


def _bbox_in_input(spec: SymbolSpec, pose: Mapping[str, Any], axis: str) -> Rect:
    """SymbolSpec 在 LabeledIR 输入坐标系里的 bbox（up / down 都支持）。"""
    local = transform_spec(spec, rot=int(pose["rot"]), mirror=int(pose["mirror"]),
                           origin=(0.0, 0.0))
    x0, y0, x1, y1 = (float(v) for v in local.bbox)
    px, py = float(pose["x"]), float(pose["y"])
    if axis == "up":
        return Rect(px + x0, py + y0, px + x1, py + y1)
    # y-down：点的 y 相对位姿原点翻转，bbox 上下界交换。
    return Rect(px + x0, py - y1, px + x1, py - y0)


def _resolve_frame(labeled: Mapping[str, Any], components: list[dict[str, Any]],
                   specs: Mapping[str, SymbolSpec], config: Mapping[str, Any],
                   axis: str, page: Mapping[str, Any] | None = None,
                   cell_cm: float = 1.0) -> dict[str, Any]:
    """返回输入坐标系里的页面矩形 {x0,y0,x1,y1,w,h,margin,explicit}。"""
    raw_page = page if isinstance(page, Mapping) else None
    if raw_page is None:
        raw_page = config.get("page") or labeled.get("page")
    if raw_page is None:
        sizes = labeled.get("sheet_sizes") or {}
        if isinstance(sizes, Mapping) and sizes:
            raw_page = next(iter(sizes.values()))
    margin = float(config.get("margin", 0.30))
    if isinstance(raw_page, Mapping):
        if "w" in raw_page and "h" in raw_page:
            width = float(raw_page["w"])
            height = float(raw_page["h"])
            if str(raw_page.get("unit", "cell")) == "cm":
                width, height = width / cell_cm, height / cell_cm
        elif "w_cm" in raw_page and "h_cm" in raw_page:
            width = float(raw_page["w_cm"]) / cell_cm
            height = float(raw_page["h_cm"]) / cell_cm
        else:
            width = height = 0.0
        if width > 0 and height > 0:
            return {"x0": 0.0, "y0": 0.0, "x1": width, "y1": height,
                    "w": width, "h": height,
                    "margin": float(raw_page.get("margin", margin)),
                    "explicit": True}

    xs: list[float] = []
    ys: list[float] = []
    for wire in labeled.get("wires") or []:
        for p in wire.get("points") or []:
            xs.append(float(p[0]))
            ys.append(float(p[1]))
    for item in (labeled.get("junctions") or []) + (labeled.get("opens") or []):
        xs.append(float(item.get("x", 0.0)))
        ys.append(float(item.get("y", 0.0)))
    for group in (labeled.get("labels") or [], labeled.get("net_labels") or []):
        for item in group:
            xs.append(float(item.get("x", 0.0)))
            ys.append(float(item.get("y", 0.0)))
    for comp in components:
        spec = _spec_for(specs, comp["kind"], comp["ref"])
        box = _bbox_in_input(spec, comp["pose"], axis)
        xs.extend([box.x0, box.x1])
        ys.extend([box.y0, box.y1])
    if not xs or not ys:
        width, height = 6.0, 4.0
        return {"x0": 0.0, "y0": 0.0, "x1": width, "y1": height,
                "w": width, "h": height, "margin": margin, "explicit": False}
    x0, x1 = min(xs) - margin, max(xs) + margin
    y0, y1 = min(ys) - margin, max(ys) + margin
    return {"x0": x0, "y0": y0, "x1": x1, "y1": y1,
            "w": x1 - x0, "h": y1 - y0, "margin": margin, "explicit": False}


def _map_point(x: float, y: float, frame: Mapping[str, Any], axis: str) -> tuple[float, float]:
    """输入坐标系 → y-up 绘图坐标系（0 基）。"""
    if axis == "down":
        return (float(x) - frame["x0"], frame["y1"] - float(y))
    return (float(x) - frame["x0"], float(y) - frame["y0"])


def _pose_origin(pose: Mapping[str, Any], frame: Mapping[str, Any],
                 axis: str) -> tuple[float, float]:
    return _map_point(pose["x"], pose["y"], frame, axis)


# ---------------------------------------------------------------------------
# TikZ 文档构建
# ---------------------------------------------------------------------------
def _is_orthogonal(points: Sequence[tuple[float, float]]) -> bool:
    for i in range(len(points) - 1):
        if abs(points[i][0] - points[i + 1][0]) > 1e-9 and \
           abs(points[i][1] - points[i + 1][1]) > 1e-9:
            return False
    return True


def build_tikz(labeled: Mapping[str, Any], symbols: Any = None,
               config: Mapping[str, Any] | None = None,
               page: Mapping[str, Any] | None = None,
               coordinate_space: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """LabeledIR → FinalIR（TikZ 源 + 页面尺寸 + 统计），纯函数、确定性。

    ``page`` / ``coordinate_space`` 显式给出时优先于 LabeledIR 自带值，签名与
    ``render.svg.render(labeled, page, coordinate_space, config)`` 对齐。

    返回 dict：
        tex          : str，standalone circuitikz 源码（含 \\scalebox{1.0000} 占位符）
        page_cells   : {"w","h"}（格）
        page_y_axis  : "up" | "down"（输入 LabeledIR 的页面轴）
        coordinate_space : {"y_axis","unit","x0","y0"}
        cell_cm      : 1 格对应厘米数（来自 label_style / styles / 配置）
        font_size_pt : 标签字号（pt）
        stats        : 计数与告警
    """
    if not isinstance(labeled, Mapping):
        raise TypeError("labeled must be a mapping, got %r" % (type(labeled),))
    cfg = _cfg(config)
    axis = _page_axis(labeled, cfg, coordinate_space)
    specs = _symbol_registry(symbols if symbols is not None else labeled.get("symbols"))
    components = _components_of(labeled)

    style = dict(labeled.get("label_style") or {})
    styles = dict(labeled.get("styles") or {})
    cs = dict(coordinate_space or {})
    family = cfg.get("font_family") or style.get("family") or styles.get("font_family") or "serif"
    size_pt = cfg.get("font_size_pt") or style.get("size_pt") or styles.get("font_size_pt") or 10.0
    cell_cm = (cfg.get("cell_cm") or cs.get("cell_cm") or style.get("cell_cm")
               or styles.get("cell_cm") or 1.0)
    size_pt = float(size_pt)
    cell_cm = float(cell_cm)
    if cell_cm <= 0:
        raise ValueError("cell_cm must be positive, got %r" % (cell_cm,))
    frame = _resolve_frame(labeled, components, specs, cfg, axis,
                           page=page, cell_cm=cell_cm)
    # LabeledIR 的标签字号按 cell_cm 折算成格；TikZ 坐标 1 格 = 1cm（publish
    # 再整体 scale 到 cell_cm cm/格），所以图内字号 = size_pt / cell_cm。
    node_size = size_pt / cell_cm
    node_font = _font_command(node_size, family)

    width = float(frame["w"])
    height = float(frame["h"])
    lines: list[str] = [
        "\\documentclass[border=2mm]{standalone}",
        "\\usepackage[european]{circuitikz}",
        "\\begin{document}",
        "\\scalebox{1.0000}{%%",
        "\\begin{circuitikz}[x=1cm,y=1cm,line cap=round,line join=round]",
        "  \\path[use as bounding box] (0,0) rectangle %s;" % _point(width, height),
    ]

    stats = {"components": len(components), "wires": 0, "wire_points": 0,
             "junctions": 0, "labels": 0, "net_labels": 0, "primitives": 0,
             "non_orthogonal_wires": 0}
    warnings: list[str] = []

    # ---- 导线（正交折线）------------------------------------------------
    wires = sorted((dict(w) for w in (labeled.get("wires") or [])),
                   key=lambda w: (str(w.get("net", "")),
                                  tuple((round(float(p[0]), 6), round(float(p[1]), 6))
                                        for p in (w.get("points") or []))))
    wire_width = _num(float(cfg.get("wire_width", 0.70)))
    for wire in wires:
        raw = [(float(p[0]), float(p[1])) for p in (wire.get("points") or [])]
        if len(raw) < 2:
            continue
        pts = [_map_point(x, y, frame, axis) for x, y in raw]
        if not _is_orthogonal(raw):
            stats["non_orthogonal_wires"] += 1
            if cfg.get("strict_orthogonal"):
                raise ValueError("wire %r has a non-orthogonal segment: %r"
                                 % (wire.get("net"), raw))
            warnings.append("wire %r non-orthogonal" % wire.get("net", ""))
        body = " -- ".join(_point(x, y) for x, y in pts)
        lines.append("  \\draw[line width=%spt] %s;" % (wire_width, body))
        stats["wires"] += 1
        stats["wire_points"] += len(pts)

    # ---- 悬空端 open：小空心圆 ------------------------------------------
    opens = sorted(((float(o.get("x", 0.0)), float(o.get("y", 0.0)))
                    for o in (labeled.get("opens") or [])), key=lambda p: (p[0], p[1]))
    for x, y in opens:
        px, py = _map_point(x, y, frame, axis)
        lines.append("  \\draw[line width=0.5pt] %s circle[radius=%s];"
                     % (_point(px, py), _num(float(cfg.get("open_radius", 0.06)))))

    # ---- 元件：SymbolSpec body + texts ----------------------------------
    for comp in components:
        spec = _spec_for(specs, comp["kind"], comp["ref"])
        origin = _pose_origin(comp["pose"], frame, axis)
        target = transform_spec(spec, rot=int(comp["pose"]["rot"]),
                               mirror=int(comp["pose"]["mirror"]), origin=origin)
        lines.append("  %% %s %s" % (comp["ref"], comp["kind"]))
        emitted = 0
        for prim in list(target.body) + list(target.texts):
            code = render_primitive(prim, family=family)
            if code:
                lines.append("  " + code)
                emitted += 1
        stats["primitives"] += emitted

    # ---- junction 圆点 ---------------------------------------------------
    junctions = sorted({(round(float(j.get("x", 0.0)), 6),
                         round(float(j.get("y", 0.0)), 6))
                        for j in (labeled.get("junctions") or [])})
    for x, y in junctions:
        px, py = _map_point(x, y, frame, axis)
        lines.append("  \\fill %s circle[radius=%s];"
                     % (_point(px, py), _num(float(cfg.get("junction_radius", 0.045)))))
        stats["junctions"] += 1

    # ---- 元件标签（designator / value）---------------------------------
    labels = sorted((dict(item) for item in (labeled.get("labels") or [])),
                    key=lambda it: (str(it.get("owner", "")), str(it.get("kind", "")),
                                    str(it.get("text", "")),
                                    float(it.get("x", 0.0)), float(it.get("y", 0.0))))
    for item in labels:
        x, y = _map_point(float(item.get("x", 0.0)), float(item.get("y", 0.0)),
                          frame, axis)
        anchor = {"center": "center", "left": "west", "right": "east",
                  "west": "west", "east": "east"}.get(
                      str(item.get("anchor", "center")), "center")
        lines.append("  \\node[anchor=%s, inner sep=0pt, font=%s] at %s {%s};"
                     % (anchor, node_font, _point(x, y), _tex_text(item.get("text", ""))))
        leader = item.get("leader")
        if leader:
            pts = [_map_point(float(p[0]), float(p[1]), frame, axis) for p in leader]
            if len(pts) >= 2:
                lines.append("  \\draw[line width=%spt] %s;"
                             % (_num(float(cfg.get("leader_width", 0.35))),
                                " -- ".join(_point(px, py) for px, py in pts)))
        stats["labels"] += 1

    # ---- 网络标签 --------------------------------------------------------
    net_labels = sorted((dict(item) for item in (labeled.get("net_labels") or [])),
                        key=lambda it: (str(it.get("net", "")), str(it.get("text", "")),
                                        float(it.get("x", 0.0)), float(it.get("y", 0.0))))
    for item in net_labels:
        x, y = _map_point(float(item.get("x", 0.0)), float(item.get("y", 0.0)),
                          frame, axis)
        lines.append("  \\node[anchor=center, inner sep=0pt, font=%s] at %s {%s};"
                     % (node_font, _point(x, y), _tex_text(item.get("text", ""))))
        stats["net_labels"] += 1

    lines += ["\\end{circuitikz}", "}%", "\\end{document}", ""]
    tex = "\n".join(lines)
    stats["warnings"] = warnings
    stats["tex_bytes"] = len(tex.encode("utf-8"))
    stats["tex_sha256"] = hashlib.sha256(tex.encode("utf-8")).hexdigest()

    return {
        "tex": tex,
        "page_cells": {"w": round(width, 6), "h": round(height, 6)},
        "page_rect": [round(float(frame["x0"]), 6), round(float(frame["y0"]), 6),
                      round(float(frame["x1"]), 6), round(float(frame["y1"]), 6)],
        "page_y_axis": axis,
        "coordinate_space": {"y_axis": axis, "unit": "cell",
                             "origin": "bottom-left" if axis == "up" else "top-left",
                             "cell_cm": cell_cm,
                             "x0": round(float(frame["x0"]), 6),
                             "y0": round(float(frame["y0"]), 6)},
        "cell_cm": cell_cm,
        "font_size_pt": size_pt,
        "font_family": family,
        "stats": stats,
    }


def write_tex(final: Mapping[str, Any], path: str) -> str:
    """把 FinalIR 的 TikZ 源写到 path（UTF-8，LF 行尾）。"""
    text = str(final.get("tex", ""))
    if not text:
        raise ValueError("FinalIR has no 'tex'")
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return path


def render(labeled: Mapping[str, Any], page: Mapping[str, Any] | None = None,
           coordinate_space: Mapping[str, Any] | None = None,
           config: Mapping[str, Any] | None = None, *,
           out: str | None = None, symbols: Any = None) -> dict[str, Any]:
    """LabeledIR → FinalIR；给 ``out``（.png/.pdf/... 基名）时继续编译落盘。

    与 ``render.svg.render(labeled, page, coordinate_space, config)`` 同签名；
    返回 FinalIR（out 为空）或 publish 结果（out 非空，含 pdf/png/svg/tex）。
    兼容 ``render(labeled, "out.png")`` 的旧式调用（第二个位置参数是路径时
    视为 out）。
    """
    if isinstance(page, str) and out is None:
        out, page = page, None
    final = build_tikz(labeled, symbols=symbols, config=config,
                       page=page, coordinate_space=coordinate_space)
    if not out:
        return final
    from . import publish as publish_mod

    result = publish_mod.publish(final, out, config=config)
    result["backend"] = "tikz"
    result["stats"] = dict(final["stats"])
    result["page_cells"] = dict(final["page_cells"])
    result["final"] = final
    return result


def render_source(labeled: Mapping[str, Any],
                  page: Mapping[str, Any] | None = None,
                  coordinate_space: Mapping[str, Any] | None = None,
                  config: Mapping[str, Any] | None = None,
                  *, symbols: Any = None) -> str:
    """只返回 TikZ 源字符串（render.svg.render 返回 str 的对应物）。"""
    return str(build_tikz(labeled, symbols=symbols, config=config,
                          page=page, coordinate_space=coordinate_space)["tex"])


def write(labeled: Mapping[str, Any], path: str,
          page: Mapping[str, Any] | None = None,
          coordinate_space: Mapping[str, Any] | None = None,
          config: Mapping[str, Any] | None = None,
          *, symbols: Any = None) -> dict[str, Any]:
    """编译并落盘（render.svg.write 的对应物）：LabeledIR → PDF/PNG/SVG/TEX。"""
    return render(labeled, page, coordinate_space, config, out=path, symbols=symbols)


__all__ = ["DEFAULT_CONFIG", "render_primitive", "build_tikz", "render",
           "render_source", "write", "write_tex"]
