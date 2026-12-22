#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Backend-neutral render scene — the single geometry source for SVG + TikZ.

``build_scene(labeled, page, coordinate_space, config)`` expands a LabeledIR
(or one page of a PageIR) into a flat list of primitive elements with stable
ids.  ``render.svg`` serializes those elements to SVG and ``render.tikz``
serializes the *same* elements to TikZ, which is what "TikZ/SVG 同源" means in
the v3 contract (§0.4 / §6): neither serializer invents geometry of its own.

Scene element schema (all coordinates in cells, page y-axis as declared in
``coordinate_space.y_axis``)::

    path   {id, type, layer, points, closed, fill, stroke_width}
    circle {id, type, layer, cx, cy, r, fill, stroke_width}
    text   {id, type, layer, x, y, text, font_size, font_family, font_key,
            anchor, rotate, font_weight, role}

Layers: ``symbol | wire | junction | leader | port | frame | titleblock |
label | netlabel | annotation``.

``build_pages(labeled)`` supports the v3 PageIR contract: when ``labeled``
carries a ``pages`` list, every page gets its own scene/hash.
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Iterable, Mapping

from ..geometry import Point, Rect
from ..label import annotations as annotations_mod
from ..label.metrics import (TEXT_PAD_X_EM, TEXT_PAD_Y_EM, TextStyle,
                             family_key, resolve_text_style, text_rect,
                             text_width_em)
from . import frame as frame_mod
from . import style as style_mod
from .symbols import emit_symbol, transform_bbox, transform_point, transform_points

_NDIGITS = 6

INK_LAYERS = ("symbol", "wire", "junction", "leader", "port", "label",
              "netlabel", "annotation")


def _round(value: float) -> float:
    return round(float(value), _NDIGITS)


def _attr(obj: object, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _normalize_page(page: dict | None, labeled: dict, config: dict,
                    cell_cm: float, style: style_mod.StyleSpec) -> dict[str, Any]:
    raw = page if isinstance(page, dict) else None
    if raw is None and page is not None and not isinstance(page, (str, int, float)):
        raw = _page_to_mapping(page)
    if raw is None:
        raw = labeled.get("page") if isinstance(labeled.get("page"), dict) else None
    if raw is None:
        sizes = labeled.get("sheet_sizes") or {}
        if isinstance(sizes, dict) and sizes:
            raw = next(iter(sizes.values()))
    if not isinstance(raw, dict):
        raw = {}
    if "w" in raw and "h" in raw:
        w, h = float(raw["w"]), float(raw["h"])
        unit = str(raw.get("unit", "cell"))
    elif "w_cm" in raw and "h_cm" in raw:
        w, h = float(raw["w_cm"]) / cell_cm, float(raw["h_cm"]) / cell_cm
        unit = "cell"
    elif style.page_size_cells()[0] > 0 and config.get("use_style_page"):
        w, h = style.page_size_cells()
        unit = "cell"
    else:
        w, h = 12.0, 16.0
        unit = "cell"
    if unit == "cm":
        w, h = w / cell_cm, h / cell_cm
    margin_value = raw.get("margin")
    if margin_value is None:
        margin_value = config.get("page_margin")
    if margin_value is None:
        margin_value = style.margin
    margin = float(margin_value)
    title_block = raw.get("title_block")
    if not isinstance(title_block, dict):
        title_block = dict(style.title_block or {})
    if title_block and not any(str(value).strip() for value in title_block.values()):
        title_block = {}
    page_info = {
        "w": w, "h": h, "unit": "cell", "margin": margin,
        "w_cm": w * cell_cm, "h_cm": h * cell_cm,
        "id": str(raw.get("id") or labeled.get("page_id") or "main:p1"),
        "sheet": str(raw.get("sheet") or labeled.get("sheet_id") or "main"),
        "frame": str(raw.get("frame") or style.frame),
        "title_block": dict(title_block),
        "theme": str(raw.get("theme") or style.theme),
        "page_y_axis": str(raw.get("page_y_axis") or labeled.get("page_y_axis")
                           or config.get("page_y_axis") or "up"),
        "ports": list(raw.get("ports") or labeled.get("ports") or []),
    }
    if raw.get("index") is not None:
        page_info["index"] = raw["index"]
    elif raw.get("number") is not None:
        page_info["index"] = raw["number"]
    if raw.get("total") is not None:
        page_info["total"] = raw["total"]
    return page_info


def _normalize_coordinate_space(cs: dict | None, cell_cm: float,
                                page_y_axis: str = "up") -> dict[str, Any]:
    raw = dict(cs or {})
    y_axis = str(raw.get("y_axis", page_y_axis or "up"))
    return {"unit": "cell",
            "y_axis": y_axis,
            "origin": str(raw.get("origin", "bottom-left" if y_axis == "up" else "top-left")),
            "cell_cm": float(raw.get("cell_cm", cell_cm))}


def _styles_for(labeled: dict, config: dict) -> tuple[TextStyle, style_mod.StyleSpec]:
    """Resolve (text style, page style) from LabeledIR + render config."""
    info = labeled.get("label_style")
    cfg = dict(config or {})
    raw_styles = labeled.get("styles") or {}
    if isinstance(info, dict):
        merged = dict(cfg)
        merged.setdefault("font_family", info.get("family"))
        merged.setdefault("font_size_pt", info.get("size_pt"))
        merged.setdefault("cell_cm", info.get("cell_cm"))
        text_style = resolve_text_style(merged, raw_styles)
    else:
        text_style = resolve_text_style(cfg, raw_styles)
    spec = style_mod.resolve_style(raw_styles, cfg)
    spec = spec.replaced(font_family=text_style.family,
                         font_size_pt=text_style.size_pt,
                         cell_cm=text_style.cell_cm,
                         font_metrics=text_style.metrics)
    return text_style, spec


def _label_anchor(anchor: str) -> str:
    return {"center": "middle", "middle": "middle",
            "left": "start", "start": "start",
            "right": "end", "end": "end"}.get(str(anchor), "middle")


# Power / ground nets are part of the electrical contract: a bare ``VCC`` or
# ``0`` text sitting on a rail does not tell the reader which terminal is
# which.  These helpers draw the conventional supply bar / ground ladder glyph
# at the rail, inside the frame band, and keep the net name as the symbol label.
_POWER_NET_NAMES = {"VCC", "VDD", "VEE", "VSS", "VBUS", "VIN", "VAA", "VPP",
                    "AVDD", "DVDD", "PVDD", "VCCIO"}
_GROUND_NET_NAMES = {"0", "GND", "AGND", "DGND", "VSS", "EARTH", "CHASSIS"}


def _rail_kind(net: str, klass: str | None) -> str | None:
    kind = str(klass or "").strip().lower()
    if kind in ("power", "ground"):
        return kind
    upper = str(net).strip().upper()
    if upper in _POWER_NET_NAMES:
        return "power"
    if upper in _GROUND_NET_NAMES:
        return "ground"
    return None


def _horizontal_segments(wire_views: list[dict[str, Any]],
                         net: str) -> list[tuple[float, float, float]]:
    segments: list[tuple[float, float, float]] = []
    for wire in wire_views:
        if str(wire.get("net", "")) != net:
            continue
        points = [(float(p[0]), float(p[1])) for p in (wire.get("points") or [])]
        for a, b in zip(points, points[1:]):
            if abs(a[1] - b[1]) <= 1e-6 and abs(a[0] - b[0]) > 0.2:
                segments.append((min(a[0], b[0]), max(a[0], b[0]), a[1]))
    return segments


def _rail_anchor(segments: list[tuple[float, float, float]], kind: str,
                 preferred_x: float, avoid_x: list[float],
                 content: Rect | None,
                 avoid_rects: list[Rect] | None = None) -> tuple[float, float] | None:
    if not segments:
        return None

    def glyph_rect(cx: float, rail_y: float) -> Rect:
        if kind == "ground":
            return Rect(cx - 0.24, rail_y - 0.42, cx + 0.24, rail_y + 0.04)
        return Rect(cx - 0.22, rail_y - 0.04, cx + 0.22, rail_y + 0.24)

    def acceptable(cx: float, rail_y: float) -> bool:
        if any(abs(cx - float(ax)) < 0.40 for ax in avoid_x):
            return False
        if avoid_rects:
            glyph = glyph_rect(cx, rail_y)
            if content is not None and (
                    glyph.x0 < content.x0 + 0.04
                    or glyph.x1 > content.x1 - 0.04
                    or glyph.y0 < content.y0 + 0.04
                    or glyph.y1 > content.y1 - 0.04):
                return False
            if any(min(glyph.x1, other.x1) - max(glyph.x0, other.x0) > 1e-6
                   and min(glyph.y1, other.y1) - max(glyph.y0, other.y0) > 1e-6
                   for other in avoid_rects):
                return False
        return True

    # Prefer the conventional outer rail (lowest ground / highest power), but
    # examine every horizontal segment of the net: a tiny 0.5-cell pin jog is
    # not a viable home for the ladder glyph, while a longer rail elsewhere on
    # the same net is.
    ordered_segments = sorted(
        segments,
        key=lambda seg: (seg[2] if kind == "ground" else -seg[2],
                         -(seg[1] - seg[0]), seg[0]))
    if avoid_rects:
        for x0, x1, rail_y in ordered_segments:
            lo, hi = x0 + 0.55, x1 - 0.55
            if hi < lo:
                lo = hi = (x0 + x1) / 2.0
            if content is not None:
                if kind == "ground":
                    hi = min(hi, content.x1 - 1.05)
                else:
                    lo = max(lo, content.x0 + 0.45)
                    hi = min(hi, content.x1 - 0.45)
            if hi < lo - 1e-9:
                continue
            base = min(max(float(preferred_x), lo), hi)
            steps = max(1, int(max(0.0, hi - lo) / 0.10) + 1)
            candidates = [base]
            for step in range(steps + 1):
                candidates.append(lo + (hi - lo) * step / steps)
            candidates.sort(key=lambda cand: (abs(cand - base),
                                              abs(cand - preferred_x)))
            for cand in candidates:
                cx = round(float(cand), _NDIGITS)
                if acceptable(cx, rail_y):
                    return cx, round(rail_y, _NDIGITS)

    _, _, rail_y = (max(segments, key=lambda s: s[2]) if kind == "power"
                    else min(segments, key=lambda s: s[2]))
    x0, x1, _ = (max(segments, key=lambda s: s[2]) if kind == "power"
                 else min(segments, key=lambda s: s[2]))
    lo, hi = x0 + 0.55, x1 - 0.55
    if hi < lo:
        lo = hi = (x0 + x1) / 2.0
    x = min(max(float(preferred_x), lo), hi)
    for ax in sorted(float(v) for v in avoid_x):
        if abs(x - ax) < 0.40:
            shifted = None
            for cand in (ax + 0.55, ax - 0.55, ax + 0.85, ax - 0.85):
                if lo - 1e-9 <= cand <= hi + 1e-9:
                    shifted = cand
                    break
            if shifted is not None:
                x = shifted
            if abs(x - ax) >= 0.40:
                break
    if content is not None:
        if kind == "ground":
            x = min(x, content.x1 - 1.05)
        else:
            x = min(max(x, content.x0 + 0.45), content.x1 - 0.45)
    return round(x, _NDIGITS), round(rail_y, _NDIGITS)

def _segment_hits_rect(a: tuple[float, float], b: tuple[float, float],
                       rect: Rect) -> bool:
    """Liang-Barsky: does the segment a-b intersect the axis-aligned rect?"""
    x0, y0, x1, y1 = rect.as_tuple()
    dx, dy = b[0] - a[0], b[1] - a[1]
    p = (-dx, dx, -dy, dy)
    q = (a[0] - x0, x1 - a[0], a[1] - y0, y1 - a[1])
    u0, u1 = 0.0, 1.0
    for pi, qi in zip(p, q):
        if abs(pi) <= 1e-12:
            if qi < 0:
                return False
            continue
        t = qi / pi
        if pi < 0:
            u0 = max(u0, t)
        else:
            u1 = min(u1, t)
        if u0 > u1:
            return False
    return True


def _rect_blocked(rect: Rect, segments: list[tuple[str, tuple[float, float],
                                                    tuple[float, float]]],
                  avoid_rects: list[Rect]) -> bool:
    if any((min(rect.x1, other.x1) - max(rect.x0, other.x0) > 1e-6
            and min(rect.y1, other.y1) - max(rect.y0, other.y0) > 1e-6)
           for other in avoid_rects):
        return True
    return any(_segment_hits_rect(a, b, rect) for _net, a, b in segments)


def _rail_text_place(kind: str, x: float, rail_y: float, label: str,
                     text_style: TextStyle, content: Rect | None,
                     segments: list[tuple[str, tuple[float, float],
                                          tuple[float, float]]],
                     avoid_rects: list[Rect]) -> tuple[float, float, str] | None:
    """Find a collision-free place for the rail symbol's net name.

    The returned third value is the text anchor.  A ground name is drawn with
    a start anchor, so candidate offsets must be interpreted as the *start*
    (positive dx) or *end* (negative dx) of the text rather than blindly as
    its centre.
    """
    size = float(text_style.size_cell) * 0.82
    if kind == "power":
        candidates = [("middle", x + dx, rail_y + 0.18 + dy)
                      for dy in (0.20, 0.28, 0.36, 0.12)
                      for dx in (0.0, -0.35, 0.35, -0.70, 0.70)]
    else:
        candidates = []
        for dy in (-0.32, -0.40, -0.24, -0.48, -0.56):
            for dx in (0.28, -0.28, 0.45, -0.45, 0.62, -0.62):
                anchor = "start" if dx > 0 else ("end" if dx < 0 else "middle")
                candidates.append((anchor, x + dx, rail_y + dy))
    for anchor, cx, cy in candidates:
        rect = _rail_text_rect(cx, cy, label, anchor, size, text_style)
        if content is not None:
            if (rect.x0 < content.x0 + 0.02 or rect.x1 > content.x1 - 0.02
                    or rect.y0 < content.y0 + 0.02
                    or rect.y1 > content.y1 - 0.02):
                continue
        if _rect_blocked(rect, segments, avoid_rects):
            continue
        return round(cx, _NDIGITS), round(cy, _NDIGITS), anchor
    return None


def _rail_text_element(element_id: str, text: str, x: float, y: float,
                       anchor: str, size: float,
                       text_style: TextStyle) -> dict[str, Any]:
    return {"id": element_id, "type": "text", "layer": "netlabel",
            "x": round(x, _NDIGITS), "y": round(y, _NDIGITS), "text": text,
            "font_size": round(size, _NDIGITS),
            "cell_cm": text_style.cell_cm,
            "font_family": text_style.font_stack,
            "font_key": family_key(text_style.family),
            "font_metrics": text_style.metrics,
            "anchor": anchor, "rotate": 0.0, "role": "rail"}


def _rail_text_rect(x: float, y: float, text: str, anchor: str, size: float,
                    text_style: TextStyle) -> Rect:
    """Exact text box of a rail-symbol name (anchor-aware, scaled size).

    ``text_rect`` assumes a centred x; the ground ladder name is drawn with a
    start anchor, so a centred rect would cover the wrong half of the glyphs
    and hide real collisions from the exam gate.
    """
    width = (text_width_em(text, family=text_style.family,
                           metrics=text_style.metrics) * size
             + 2.0 * TEXT_PAD_X_EM * size)
    height = size * (1.0 + 2.0 * TEXT_PAD_Y_EM)
    if anchor == "start":
        x0 = x
    elif anchor == "end":
        x0 = x - width
    else:
        x0 = x - width / 2.0
    return Rect(x0, y - height / 2.0, x0 + width, y + height / 2.0)


def _rail_symbol_elements(net: str, text: str, kind: str, x: float, rail_y: float,
                          content: Rect | None, spec: style_mod.StyleSpec,
                          text_style: TextStyle,
                          segments: list[tuple[str, tuple[float, float],
                                               tuple[float, float]]],
                          avoid_rects: list[Rect]) -> list[dict[str, Any]]:
    """Supply bar (power) or ground ladder (ground) plus its net name."""
    stroke = spec.symbol_width_cell
    elements: list[dict[str, Any]] = []
    label = str(text or net)
    size = round(float(text_style.size_cell) * 0.82, _NDIGITS)
    if kind == "power":
        tip = rail_y + 0.18
        elements.append({"id": "rail:%s:stub" % net, "type": "path",
                         "layer": "symbol", "points": [[x, rail_y], [x, tip]],
                         "closed": False, "fill": False, "stroke_width": stroke})
        elements.append({"id": "rail:%s:bar" % net, "type": "path",
                         "layer": "symbol",
                         "points": [[x - 0.17, tip], [x + 0.17, tip]],
                         "closed": False, "fill": False, "stroke_width": stroke})
    else:
        tip = rail_y - 0.16
        elements.append({"id": "rail:%s:stub" % net, "type": "path",
                         "layer": "symbol", "points": [[x, rail_y], [x, tip]],
                         "closed": False, "fill": False, "stroke_width": stroke})
        for index, half in enumerate((0.19, 0.13, 0.07)):
            y = tip - 0.08 * index
            elements.append({"id": "rail:%s:bar%d" % (net, index), "type": "path",
                             "layer": "symbol",
                             "points": [[x - half, y], [x + half, y]],
                             "closed": False, "fill": False,
                             "stroke_width": stroke})
        if str(net).strip() in ("0", "GND", "gnd"):
            label = "GND"
    placed = _rail_text_place(kind, x, rail_y, label, text_style, content,
                              segments, avoid_rects)
    if placed is not None:
        elements.append(_rail_text_element("rail:%s:name" % net, label,
                                           placed[0], placed[1], placed[2], size,
                                           text_style))
    return elements


def _spec_ink_bbox(spec: object, pose: object, page_y_axis: str) -> Rect:
    points: list[Point] = []
    for pin in _attr(spec, "pins", []) or []:
        at = _attr(pin, "at", [0, 0]) or [0, 0]
        points.append(Point(float(at[0]), float(at[1])))
    for prim in _attr(spec, "body", []) or []:
        op = str(_attr(prim, "op", ""))
        if op in ("line", "polyline", "polygon"):
            raw = _attr(prim, "pts", []) or []
            points.extend(Point(float(p[0]), float(p[1])) for p in raw)
        elif op == "rect":
            raw = _attr(prim, "rect", [0, 0, 0, 0]) or [0, 0, 0, 0]
            x0, y0, x1, y1 = (float(v) for v in raw)
            points.extend([Point(x0, y0), Point(x1, y0), Point(x0, y1), Point(x1, y1)])
        elif op in ("circle", "arc"):
            c = _attr(prim, "c", [0, 0]) or [0, 0]
            r = float(_attr(prim, "r", 0.0) or 0.0)
            points.extend([Point(float(c[0]) - r, float(c[1]) - r),
                           Point(float(c[0]) + r, float(c[1]) + r)])
    for text in _attr(spec, "texts", []) or []:
        at = _attr(text, "at", [0, 0]) or [0, 0]
        points.append(Point(float(at[0]), float(at[1])))
    if not points:
        bbox = _attr(spec, "bbox", [-0.5, -0.5, 0.5, 0.5]) or [-0.5, -0.5, 0.5, 0.5]
        return transform_bbox(bbox, pose, page_y_axis)
    pts = transform_points(points, pose, page_y_axis)
    return Rect(min(p.x for p in pts), min(p.y for p in pts),
                max(p.x for p in pts), max(p.y for p in pts))


def _element_bbox(element: dict) -> Rect | None:
    etype = element.get("type")
    if etype == "path":
        pts = [Point(float(p[0]), float(p[1])) for p in element.get("points") or []]
        if not pts:
            return None
        return Rect(min(p.x for p in pts), min(p.y for p in pts),
                    max(p.x for p in pts), max(p.y for p in pts))
    if etype == "circle":
        cx, cy = float(element["cx"]), float(element["cy"])
        r = float(element["r"])
        return Rect(cx - r, cy - r, cx + r, cy + r)
    if etype == "text":
        size = float(element.get("font_size") or 0.0) or 0.35
        # Text extents come from the same metric table used by the solver.
        w = text_width_em(str(element.get("text", "")),
                          family=str(element.get("font_key") or element.get("font_family") or "serif"),
                          metrics=str(element.get("font_metrics") or "auto")) * size
        h = size
        x, y = float(element["x"]), float(element["y"])
        anchor = str(element.get("anchor", "middle"))
        if anchor == "start":
            x0 = x
        elif anchor == "end":
            x0 = x - w
        else:
            x0 = x - w / 2.0
        return Rect(x0, y - h / 2.0, x0 + w, y + h / 2.0)
    return None


def _pose_item(pose: object) -> dict[str, Any]:
    if isinstance(pose, Mapping):
        return {"x": float(pose.get("x", 0.0)), "y": float(pose.get("y", 0.0)),
                "rot": int(pose.get("rot", 0)), "mirror": int(pose.get("mirror", 0))}
    return {"x": float(getattr(pose, "x", 0.0)),
            "y": float(getattr(pose, "y", 0.0)),
            "rot": int(getattr(pose, "rot", 0)),
            "mirror": int(getattr(pose, "mirror", 0))}


def _component_dict(comp: object) -> dict[str, Any]:
    """Accept dict components and dataclass ``ir.Component`` objects."""
    if isinstance(comp, Mapping):
        item = dict(comp)
    else:
        item = {"ref": str(_attr(comp, "ref", "")),
                "kind": str(_attr(comp, "kind", "")),
                "pose": _attr(comp, "pose", None),
                "params": dict(_attr(comp, "params", None) or {})}
    item["ref"] = str(item.get("ref", ""))
    item["kind"] = str(item.get("kind", ""))
    return item


def _symbol_dict(symbols: Any) -> dict[str, Any]:
    """Accept a {kind: spec} mapping or a PageIR ``symbols`` list."""
    if symbols is None:
        return {}
    if isinstance(symbols, Mapping):
        out: dict[str, Any] = {}
        for kind, value in symbols.items():
            as_dict = getattr(value, "as_dict", None)
            out[str(kind)] = as_dict() if callable(as_dict) else value
        return out
    if isinstance(symbols, (list, tuple)):
        out = {}
        for item in symbols:
            if isinstance(item, Mapping):
                kind = str(item.get("kind") or "")
            else:
                kind = str(_attr(item, "kind", ""))
            as_dict = getattr(item, "as_dict", None)
            if kind:
                out[kind] = as_dict() if callable(as_dict) else item
        return out
    return {}


def build_scene(labeled: dict, page: dict | None = None,
                coordinate_space: dict | None = None,
                config: dict | None = None) -> dict[str, Any]:
    """Expand *labeled* into a deterministic, backend-neutral scene dict."""
    if (page is None and isinstance(labeled, dict)
            and isinstance(labeled.get("pages"), list)
            and len(labeled["pages"]) > 1):
        # Direct single-document callers get the first page, never a flat mix
        # of every page's labels; use build_pages() for the full set.
        page = labeled["pages"][0]
        labeled = _page_view(labeled, _page_to_mapping(page))
    cfg = dict(config or {})
    text_style, spec = _styles_for(labeled, cfg)
    cs = _normalize_coordinate_space(coordinate_space, text_style.cell_cm)
    page_info = _normalize_page(page, labeled, cfg, cs["cell_cm"], spec)
    page_y_axis = str(cfg.get("page_y_axis") or labeled.get("page_y_axis")
                      or cs.get("y_axis", "up"))
    if page_y_axis not in ("up", "down"):
        page_y_axis = "up"
    # The page normaliser may carry its own axis (PageIR per page).
    page_y_axis = str(page_info.get("page_y_axis") or page_y_axis)
    cs["y_axis"] = page_y_axis
    cs["origin"] = "bottom-left" if page_y_axis == "up" else "top-left"
    layout = annotations_mod.resolve_page_layout(page_info, text_style,
                                                 theme=spec.theme)
    elements: list[dict[str, Any]] = []
    symbols = _symbol_dict(labeled.get("symbols"))
    components: list[dict[str, Any]] = []
    pin_nets: dict[str, str] = {}
    for net in labeled.get("nets") or []:
        net_name = str(_attr(net, "name", ""))
        for pin_ref in _attr(net, "pins", []) or []:
            pin_nets[str(pin_ref)] = net_name
    comp_list = sorted((_component_dict(comp) for comp in (labeled.get("components") or [])),
                       key=lambda comp: str(comp.get("ref", "")))
    for comp in comp_list:
        ref = str(comp.get("ref", ""))
        kind = str(comp.get("kind", ""))
        pose = _pose_item(comp.get("pose") or {})
        sym = symbols.get(kind) if isinstance(symbols, dict) else None
        if isinstance(sym, dict) and sym.get("dynamic_pins"):
            from ..symbols.dynamic import expand_dynamic
            from ..symbols.spec import SymbolSpec
            try:
                sym = expand_dynamic(SymbolSpec.from_dict(dict(sym)),
                                     dict(comp.get("params") or {})).as_dict()
            except Exception:
                pass
        bbox = (transform_bbox(sym.get("bbox", [-0.5, -0.5, 0.5, 0.5]), pose, page_y_axis)
                if isinstance(sym, dict) else Rect(
                    pose["x"] - 0.5, pose["y"] - 0.5, pose["x"] + 0.5, pose["y"] + 0.5))
        ink = (_spec_ink_bbox(sym, pose, page_y_axis) if isinstance(sym, dict) else bbox)
        element_ids: list[str] = []
        pins: list[dict[str, Any]] = []
        if isinstance(sym, dict):
            for pin in sym.get("pins") or []:
                at = pin.get("at") or [0, 0]
                point = transform_point(Point(float(at[0]), float(at[1])), pose,
                                        page_y_axis)
                pin_name = str(pin.get("name", ""))
                pins.append({"name": pin_name,
                             "number": str(pin.get("number", "")),
                             "x": _round(point.x), "y": _round(point.y),
                             "net": pin_nets.get("%s.%s" % (ref, pin_name), "")})
            for element in emit_symbol(sym, pose, "sym:%s" % ref, page_y_axis,
                                       cell_cm=cs["cell_cm"],
                                       default_width=spec.symbol_width_cell):
                elements.append(element)
                element_ids.append(str(element["id"]))
        components.append({"ref": ref, "kind": kind, "pose": pose,
                           "bbox": [_round(v) for v in bbox.as_tuple()],
                           "ink_bbox": [_round(v) for v in ink.as_tuple()],
                           "pins": pins,
                           "element_ids": element_ids})
    # ---- wires -----------------------------------------------------------
    wire_views: list[dict[str, Any]] = []
    wire_items = sorted((dict(w) for w in (labeled.get("wires") or [])),
                        key=lambda w: (str(w.get("net", "")),
                                       tuple((round(float(p[0]), 6), round(float(p[1]), 6))
                                             for p in (w.get("points") or []))))
    for index, wire in enumerate(wire_items):
        net = str(wire.get("net", ""))
        pts = [Point(float(p[0]), float(p[1])) for p in wire.get("points") or []]
        if len(pts) < 2:
            continue
        element_id = "wire:%s:%d" % (net, index)
        elements.append({"id": element_id, "type": "path", "layer": "wire",
                         "points": [[p.x, p.y] for p in pts], "closed": False,
                         "fill": False, "stroke_width": spec.wire_width_cell})
        wire_views.append({"id": element_id, "net": net,
                           "points": [[_round(p.x), _round(p.y)] for p in pts]})
    # ---- junctions -------------------------------------------------------
    junctions: list[dict[str, Any]] = []
    junction_items = sorted((dict(j) for j in (labeled.get("junctions") or [])),
                            key=lambda j: (float(j.get("x", 0.0)),
                                           float(j.get("y", 0.0))))
    for index, junction in enumerate(junction_items):
        element_id = "junction:%d" % index
        elements.append({"id": element_id, "type": "circle", "layer": "junction",
                         "cx": float(junction.get("x", 0.0)),
                         "cy": float(junction.get("y", 0.0)),
                         "r": float(spec.junction_radius),
                         "fill": True, "stroke_width": 0.0})
        junctions.append({"id": element_id, "x": _round(float(junction.get("x", 0.0))),
                          "y": _round(float(junction.get("y", 0.0))),
                          "r": float(spec.junction_radius)})
    # ---- component labels ------------------------------------------------
    label_views: list[dict[str, Any]] = []
    label_items = sorted((dict(item) for item in (labeled.get("labels") or [])),
                         key=lambda it: (str(it.get("owner", "")),
                                         str(it.get("kind", "")),
                                         str(it.get("text", "")),
                                         float(it.get("x", 0.0)),
                                         float(it.get("y", 0.0))))
    for item in label_items:
        owner = str(item.get("owner", ""))
        kind = str(item.get("kind", "label"))
        text = str(item.get("text", ""))
        x, y = float(item.get("x", 0.0)), float(item.get("y", 0.0))
        rect = text_rect(x, y, text, text_style)
        element_id = "label:%s:%s" % (owner, kind)
        leader = item.get("leader")
        if leader:
            leader_id = "leader:%s:%s" % (owner, kind)
            pts = [(float(p[0]), float(p[1])) for p in leader]
            elements.append({"id": leader_id, "type": "path", "layer": "leader",
                             "points": [[p[0], p[1]] for p in pts],
                             "closed": False, "fill": False,
                             "stroke_width": spec.pt_to_cell(0.40)})
            # A small filled arrowhead makes the leader unambiguously an
            # annotation pointer rather than a (possibly random-looking) wire.
            if len(pts) >= 2:
                sx, sy = pts[-2]
                tx, ty = pts[-1]
                dx, dy = tx - sx, ty - sy
                length = math.hypot(dx, dy)
                if length > 0.06:
                    ux, uy = dx / length, dy / length
                    size = min(0.14, length * 0.45)
                    bx, by = tx - ux * size, ty - uy * size
                    px, py = -uy * size * 0.42, ux * size * 0.42
                    elements.append({
                        "id": leader_id + ":arrow", "type": "path",
                        "layer": "leader",
                        "points": [[tx, ty], [bx + px, by + py],
                                   [bx - px, by - py]],
                        "closed": True, "fill": True,
                        "stroke_width": spec.pt_to_cell(0.40)})
                else:
                    elements.append({
                        "id": leader_id + ":dot", "type": "circle",
                        "layer": "leader", "cx": tx, "cy": ty, "r": 0.035,
                        "fill": True, "stroke_width": spec.pt_to_cell(0.40)})
        elements.append({"id": element_id, "type": "text", "layer": "label",
                         "x": x, "y": y, "text": text,
                         "font_size": text_style.size_cell,
                         "cell_cm": text_style.cell_cm,
                         "font_family": text_style.font_stack,
                         "font_key": family_key(text_style.family),
                         "font_metrics": text_style.metrics,
                         "anchor": _label_anchor(str(item.get("anchor", "center"))),
                         "rotate": 0.0, "role": kind})
        label_views.append({"id": element_id, "owner": owner, "kind": kind,
                            "text": text, "x": _round(x), "y": _round(y),
                            "anchor": str(item.get("anchor", "center")),
                            "leader": leader,
                            "rect": [_round(v) for v in rect.as_tuple()]})
    # ---- net labels ------------------------------------------------------
    # Power / ground nets are rendered as real supply symbols (bar / ground
    # ladder) attached to their rail, with the net name as the symbol label.
    # Everything else keeps the plain net-label text path.
    net_label_views: list[dict[str, Any]] = []
    rail_views: list[dict[str, Any]] = []
    net_classes = dict(labeled.get("net_classes") or {})
    junction_xs = [float(j.get("x", 0.0)) for j in junctions]
    wire_segments: list[tuple[str, tuple[float, float], tuple[float, float]]] = []
    for wire in wire_views:
        pts = [(float(p[0]), float(p[1])) for p in (wire.get("points") or [])]
        for a, b in zip(pts, pts[1:]):
            wire_segments.append((str(wire.get("net", "")), a, b))
    avoid_rects = [Rect(float(r[0]), float(r[1]), float(r[2]), float(r[3]))
                   for r in (item.get("rect") for item in label_views)
                   if isinstance(r, (list, tuple)) and len(r) == 4]
    for comp in components:
        ink = comp.get("ink_bbox")
        if isinstance(ink, (list, tuple)) and len(ink) == 4:
            avoid_rects.append(Rect(float(ink[0]), float(ink[1]),
                                    float(ink[2]), float(ink[3])))
    # Port names are page annotations drawn at the frame edge; rail symbols
    # (ground ladders etc.) must keep their net name clear of them too, not
    # only of component labels and symbol ink.
    ports_pre = annotations_mod.port_slots(
        list(page_info.get("ports") or []), layout, cfg)
    port_annotations = [{
        "id": "annot:port:%s" % slot["name"], "text": str(slot["name"]),
        "x": slot["text_x"], "y": slot["text_y"], "anchor": slot["anchor"],
        "size_cell": float(layout.size_cell) * float(slot.get("size_scale", 1.0)),
    } for slot in ports_pre]
    for _pid, prect in annotations_mod.annotation_rects(port_annotations,
                                                          text_style):
        avoid_rects.append(prect)
    local_ground_nets = {str(lg.get("net") or "") for lg in (labeled.get("local_grounds") or [])}
    net_items = sorted((dict(item) for item in (labeled.get("net_labels") or [])),
                       key=lambda it: (str(it.get("net", "")), str(it.get("text", "")),
                                       float(it.get("x", 0.0)), float(it.get("y", 0.0))))
    for index, item in enumerate(net_items):
        net = str(item.get("net", ""))
        text = str(item.get("text", ""))
        x, y = float(item.get("x", 0.0)), float(item.get("y", 0.0))
        kind = _rail_kind(net, net_classes.get(net) or item.get("class"))
        anchor = _rail_anchor(_horizontal_segments(wire_views, net), kind, x,
                              junction_xs, layout.content, avoid_rects) if kind else None
        if kind and anchor is None and not _horizontal_segments(wire_views, net):
            # 单引脚电源/地网没有水平走线可挂：标签求解器给出的锚点就是
            # 那个引脚端点，直接在此画电源条/地梯。
            anchor = (round(x, _NDIGITS), round(y, _NDIGITS))
        if kind and anchor is not None:
            ax, rail_y = anchor
            if kind == "ground" and net in local_ground_nets:
                continue
            rail_elements = _rail_symbol_elements(
                net, text, kind, ax, rail_y, layout.content, spec, text_style,
                wire_segments, avoid_rects)
            elements.extend(rail_elements)
            text_element = next((el for el in rail_elements
                                 if str(el.get("role")) == "rail"), None)
            rail_view = {"id": "rail:%s" % net, "net": net, "kind": kind,
                         "x": _round(ax), "y": _round(rail_y)}
            if text_element is not None:
                label = str(text_element.get("text", text or net))
                ty = float(text_element.get("y", 0.0))
                tx = float(text_element.get("x", 0.0))
                text_anchor = str(text_element.get("anchor", "middle"))
                size = float(text_element.get("font_size")
                             or text_style.size_cell * 0.82)
                rect = _rail_text_rect(tx, ty, label, text_anchor, size,
                                       text_style)
                rail_view.update({"text": label, "text_x": _round(tx),
                                  "text_y": _round(ty),
                                  "rect": [_round(v) for v in rect.as_tuple()]})
                net_label_views.append({"id": text_element["id"], "net": net,
                                        "text": label, "x": _round(tx),
                                        "y": _round(ty),
                                        "rect": [_round(v) for v in rect.as_tuple()],
                                        "symbol": kind})
                avoid_rects.append(rect)
            rail_views.append(rail_view)
            continue
        rect = text_rect(x, y, text, text_style)
        element_id = "netlabel:%s:%d" % (net, index)
        elements.append({"id": element_id, "type": "text", "layer": "netlabel",
                         "x": x, "y": y, "text": text,
                         "font_size": text_style.size_cell,
                         "cell_cm": text_style.cell_cm,
                         "font_family": text_style.font_stack,
                         "font_key": family_key(text_style.family),
                         "font_metrics": text_style.metrics,
                         "anchor": "middle", "rotate": 0.0, "role": "net"})
        net_label_views.append({"id": element_id, "net": net, "text": text,
                                "x": _round(x), "y": _round(y),
                                "rect": [_round(v) for v in rect.as_tuple()]})
    # Local ground glyphs for DC supply sources whose return pin is drawn
    # with its own ground ladder instead of a wire looping around the input.
    for lg_index, lg in enumerate(labeled.get("local_grounds") or []):
        lx, ly = float(lg.get("x", 0.0)), float(lg.get("y", 0.0))
        lnet = "local:%s:%d" % (str(lg.get("ref") or "v"), lg_index)
        lrail = _rail_symbol_elements(
            lnet, "GND", "ground", lx, ly, layout.content, spec, text_style,
            wire_segments, avoid_rects)
        elements.extend(lrail)
        text_el = next((el for el in lrail if str(el.get("role")) == "rail"), None)
        if text_el is not None:
            tsize = float(text_el.get("font_size") or text_style.size_cell * 0.82)
            trect = _rail_text_rect(float(text_el.get("x", 0.0)),
                                    float(text_el.get("y", 0.0)),
                                    str(text_el.get("text", "GND")),
                                    str(text_el.get("anchor", "middle")), tsize,
                                    text_style)
            avoid_rects.append(trect)
    # ---- page annotations (from label solver or generated here) ---------
    raw_annotations = labeled.get("page_annotations")
    annotation_page = str(labeled.get("page_annotations_page") or "")
    ann_index = int(labeled.get("page_annotations_index") or 1)
    ann_total = int(labeled.get("page_annotations_total") or 1)
    page_index = int(page_info.get("index") or page_info.get("number")
                     or cfg.get("page_index") or 1)
    page_total = int(page_info.get("total") or cfg.get("page_total") or 1)
    same_page = True
    if annotation_page and page_info.get("id"):
        same_page = annotation_page == str(page_info.get("id"))
    if page_total > 1 and (ann_total != page_total or ann_index != page_index):
        same_page = False
    if not isinstance(raw_annotations, list) or not same_page:
        raw_annotations = annotations_mod.build_page_annotations(
            page_info, text_style, cfg,
            index=page_index, total=page_total, theme=spec.theme)
    annotations = [dict(item) for item in raw_annotations]
    for element in frame_mod.annotation_elements(annotations, spec):
        element["font_metrics"] = text_style.metrics
        elements.append(element)
    # ---- frame / title block / ports ------------------------------------
    for element in frame_mod.frame_elements(layout, spec):
        elements.append(element)
    ports_raw = list(page_info.get("ports") or [])
    port_slots = annotations_mod.port_slots(ports_raw, layout, cfg)
    for element in frame_mod.port_elements(ports_raw, layout, spec):
        elements.append(element)
    # ---- deterministic order + hashes -----------------------------------
    # Elements are appended in deterministic construction order (components,
    # wires, junctions and labels are sorted above); keep symbol body order so
    # later primitives still paint over earlier ones exactly as authored.
    ink_rects = [r for r in (_element_bbox(e) for e in elements
                             if str(e.get("layer", "")) in INK_LAYERS)
                 if r is not None]
    if ink_rects:
        ink = ink_rects[0]
        for rect in ink_rects[1:]:
            ink = ink.union(rect)
        ink_tuple = [_round(v) for v in ink.as_tuple()]
    else:
        ink_tuple = [0.0, 0.0, 0.0, 0.0]
    scene: dict[str, Any] = {
        "version": 3,
        "page": {"w": _round(page_info["w"]), "h": _round(page_info["h"]),
                 "unit": "cell", "margin": _round(page_info["margin"]),
                 "w_cm": _round(page_info["w_cm"]), "h_cm": _round(page_info["h_cm"]),
                 "id": page_info["id"], "sheet": page_info["sheet"],
                 "frame": page_info["frame"],
                 "number": int(page_info.get("index") or 1),
                 "total": int(page_info.get("total") or 1),
                 "title_block": dict(page_info["title_block"])},
        "coordinate_space": cs,
        "style": spec.as_dict(),
        "layout": layout.as_dict(),
        "font": {"family": text_style.family, "stack": text_style.font_stack,
                 "size_pt": text_style.size_pt, "size_cell": _round(text_style.size_cell),
                 "cell_cm": text_style.cell_cm, "metrics": text_style.metrics},
        "symbols": components,
        "wires": wire_views,
        "junctions": junctions,
        "labels": label_views,
        "net_labels": net_label_views,
        "rail_symbols": rail_views,
        "annotations": annotations,
        "ports": [dict(slot) for slot in port_slots],
        "elements": elements,
        "ink_bbox": ink_tuple,
    }
    scene["element_count"] = len(elements)
    scene["scene_hash"] = scene_hash(scene)
    return scene


# ---------------------------------------------------------------------------
# Multi-page (PageIR) support
# ---------------------------------------------------------------------------
def _page_view(labeled: dict, page: Mapping[str, Any]) -> dict[str, Any]:
    """Overlay one PageIR page onto the design-level LabeledIR fields."""
    data = dict(labeled)
    for key in ("components", "wires", "junctions", "labels", "net_labels",
                "opens", "ports", "symbols", "net_classes"):
        if key in page and page[key] is not None:
            data[key] = page[key]
    poses = page.get("poses")
    if isinstance(poses, Mapping) and data.get("components"):
        merged = []
        for comp in data["components"]:
            item = _component_dict(comp)
            ref = str(item.get("ref", ""))
            if ref in poses:
                item["pose"] = poses[ref]
                merged.append(item)
        data["components"] = merged
    data["page"] = dict(page)
    data["page_id"] = str(page.get("id") or page.get("page_id") or "main:p1")
    data["sheet_id"] = str(page.get("sheet") or labeled.get("sheet_id") or "main")
    data["page_y_axis"] = str(page.get("page_y_axis")
                              or labeled.get("page_y_axis") or "up")
    if isinstance(page.get("annotations"), list):
        data["page_annotations"] = page["annotations"]
    elif "page_annotations" in data and page.get("id") and page.get("id") != labeled.get("page_id"):
        # Page-specific annotations must be regenerated for this page.
        data.pop("page_annotations", None)
    return data


def _page_to_mapping(page: Any) -> dict[str, Any]:
    """Accept both dict PageIR pages and dataclass/object PageIR pages."""
    if isinstance(page, Mapping):
        return dict(page)
    out: dict[str, Any] = {}
    for key in ("id", "page_id", "sheet", "w", "h", "margin", "frame",
                "title_block", "theme", "page_y_axis", "ports", "poses",
                "components", "wires", "junctions", "labels", "net_labels",
                "opens", "annotations", "number", "index", "total"):
        value = _attr(page, key, None)
        if value is not None:
            out[key] = value
    if not out:
        raise TypeError("PageIR page must be a mapping or page-like object, got %r"
                        % (type(page),))
    return out


def build_pages(labeled: dict, pages: Iterable[Mapping[str, Any]] | None = None,
                coordinate_space: dict | None = None,
                config: dict | None = None) -> list[dict[str, Any]]:
    """Build one scene per PageIR page (v3 contract; single page is the 1-list case)."""
    if pages is None:
        raw_pages = labeled.get("pages")
        if not isinstance(raw_pages, list):
            return [build_scene(labeled, coordinate_space=coordinate_space,
                                config=config)]
        page_list = list(raw_pages)
    else:
        page_list = list(pages)
    scenes: list[dict[str, Any]] = []
    for index, page in enumerate(page_list):
        page_copy = _page_to_mapping(page)
        if "index" not in page_copy and page_copy.get("number") is not None:
            page_copy["index"] = page_copy["number"]
        page_copy.setdefault("index", index + 1)
        page_copy.setdefault("total", len(page_list))
        scenes.append(build_scene(_page_view(labeled, page_copy),
                                  page=page_copy,
                                  coordinate_space=coordinate_space,
                                  config=config))
    return scenes


def scene_hash(scene: dict) -> str:
    """Stable SHA-256 of the scene geometry (scene_hash itself excluded)."""
    core = {k: v for k, v in scene.items() if k != "scene_hash"}
    payload = json.dumps(core, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


__all__ = ["build_scene", "build_pages", "scene_hash"]
