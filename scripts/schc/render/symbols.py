#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Symbol-primitive expansion for the SVG scene builder.

SymbolSpec body primitives are local, y-up geometry (contract §2); the scene
is page-space, y-down.  This module performs that one rigid transform and
expands every primitive into backend-neutral scene elements.  Arcs are
sampled into polylines so SVG and sidecar always describe identical geometry.
"""
from __future__ import annotations

import math
from typing import Any

from ..geometry import Point, Rect

_EPS = 1e-9
PT_PER_CELL = 72.27 / 2.54  # SymbolSpec primitive width/font are in pt; scene is cells.


def _attr(obj: object, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _pose(pose: object) -> dict[str, Any]:
    if pose is None:
        return {"x": 0.0, "y": 0.0, "rot": 0, "mirror": 0}
    if isinstance(pose, dict):
        return {"x": float(pose.get("x", 0.0)), "y": float(pose.get("y", 0.0)),
                "rot": int(pose.get("rot", 0)), "mirror": int(pose.get("mirror", 0))}
    return {"x": float(getattr(pose, "x", 0.0)), "y": float(getattr(pose, "y", 0.0)),
            "rot": int(getattr(pose, "rot", 0)), "mirror": int(getattr(pose, "mirror", 0))}


def transform_point(point: Point, pose: object, page_y_axis: str = "up") -> Point:
    p = _pose(pose)
    dx, dy = float(point.x), float(point.y)
    if p["mirror"]:
        dy = -dy
    if page_y_axis == "down":
        dy = -dy
    theta = math.radians(p["rot"] % 360)
    cos_t, sin_t = math.cos(theta), math.sin(theta)
    if page_y_axis == "down":
        rx = dx * cos_t + dy * sin_t
        ry = -dx * sin_t + dy * cos_t
    else:
        rx = dx * cos_t - dy * sin_t
        ry = dx * sin_t + dy * cos_t
    return Point(p["x"] + rx, p["y"] + ry)


def transform_points(points: list[Point], pose: object,
                     page_y_axis: str = "up") -> list[Point]:
    return [transform_point(p, pose, page_y_axis) for p in points]


def transform_bbox(raw: list[float], pose: object, page_y_axis: str = "up") -> Rect:
    x0, y0, x1, y1 = (float(v) for v in raw)
    pts = transform_points([Point(x0, y0), Point(x1, y0),
                            Point(x0, y1), Point(x1, y1)], pose, page_y_axis)
    return Rect(min(p.x for p in pts), min(p.y for p in pts),
                max(p.x for p in pts), max(p.y for p in pts))


def _sample_arc(cx: float, cy: float, r: float, a0: float, a1: float,
                steps_per_quarter: int = 6, ry: float | None = None) -> list[Point]:
    if abs(a1 - a0) < _EPS:
        return []
    span = math.radians(a1 - a0)
    ry = float(r if ry is None else ry)
    steps = max(2, int(math.ceil(abs(span) / (math.pi / 2.0) * steps_per_quarter)))
    out: list[Point] = []
    for i in range(steps + 1):
        angle = math.radians(a0) + span * (i / float(steps))
        out.append(Point(cx + r * math.cos(angle), cy + ry * math.sin(angle)))
    return out


def _prim_points(prim: object) -> list[Point]:
    op = str(_attr(prim, "op", ""))
    if op in ("line", "polyline", "polygon"):
        raw = _attr(prim, "pts", None)
        if raw is None:
            a = _attr(prim, "a", [0, 0]) or [0, 0]
            b = _attr(prim, "b", [0, 0]) or [0, 0]
            raw = [a, b]
        return [Point(float(p[0]), float(p[1])) for p in raw]
    return []


def _pt_to_cell(value: float, cell_cm: float = 1.0) -> float:
    """Convert SymbolSpec point values to scene cells (1 cell = cell_cm)."""
    return float(value) / 72.0 * 2.54 / max(float(cell_cm), 1e-9)


def emit_symbol(spec: object, pose: object, prefix: str,
                page_y_axis: str = "up",
                default_width: float = 0.02,
                cell_cm: float = 1.0) -> list[dict[str, Any]]:
    """Expand one symbol instance into scene elements.

    SymbolSpec primitive ``width`` values are in points (contract §2); text
    ``size`` values are multiples of 9pt (same convention as the symbol
    compiler in :mod:`schc.symbols.svg`).
    """
    elements: list[dict[str, Any]] = []
    body = list(_attr(spec, "body", []) or [])
    for index, prim in enumerate(body):
        op = str(_attr(prim, "op", ""))
        raw_width = _attr(prim, "width", None)
        width = (_pt_to_cell(float(raw_width), cell_cm) if raw_width is not None
                 else float(default_width))
        element_id = "%s:body:%d" % (prefix, index)
        if op in ("line", "polyline", "polygon"):
            pts = transform_points(_prim_points(prim), pose, page_y_axis)
            if len(pts) < 2:
                continue
            elements.append({
                "id": element_id, "type": "path", "layer": "symbol",
                "points": [[p.x, p.y] for p in pts],
                "closed": op == "polygon" or bool(_attr(prim, "closed", False)),
                "fill": bool(_attr(prim, "fill", False)),
                "stroke_width": width,
            })
        elif op == "rect":
            raw = _attr(prim, "rect", [0, 0, 0, 0]) or [0, 0, 0, 0]
            x0, y0, x1, y1 = (float(v) for v in raw)
            pts = transform_points([Point(x0, y0), Point(x1, y0),
                                    Point(x1, y1), Point(x0, y1)], pose, page_y_axis)
            elements.append({
                "id": element_id, "type": "path", "layer": "symbol",
                "points": [[p.x, p.y] for p in pts], "closed": True,
                "fill": bool(_attr(prim, "fill", False)), "stroke_width": width,
            })
        elif op == "circle":
            c = _attr(prim, "c", [0, 0]) or [0, 0]
            center = transform_point(Point(float(c[0]), float(c[1])), pose, page_y_axis)
            elements.append({
                "id": element_id, "type": "circle", "layer": "symbol",
                "cx": center.x, "cy": center.y,
                "r": float(_attr(prim, "r", 0.0) or 0.0),
                "fill": bool(_attr(prim, "fill", False)), "stroke_width": width,
            })
        elif op == "arc":
            c = _attr(prim, "c", [0, 0]) or [0, 0]
            r = float(_attr(prim, "r", 0.0) or 0.0)
            a0 = float(_attr(prim, "start", _attr(prim, "start_angle",
                         _attr(prim, "a0", 0.0))) or 0.0)
            a1 = float(_attr(prim, "end", _attr(prim, "end_angle",
                         _attr(prim, "a1", 360.0))) or 0.0)
            ry = _attr(prim, "ry", None)
            pts = _sample_arc(float(c[0]), float(c[1]), r, a0, a1,
                              ry=float(ry) if ry is not None else None)
            pts = transform_points(pts, pose, page_y_axis)
            if len(pts) >= 2:
                elements.append({
                    "id": element_id, "type": "path", "layer": "symbol",
                    "points": [[p.x, p.y] for p in pts], "closed": False,
                    "fill": False, "stroke_width": width,
                })
        elif op == "text":
            at = _attr(prim, "at", [0, 0]) or [0, 0]
            center = transform_point(Point(float(at[0]), float(at[1])), pose, page_y_axis)
            anchor = str(_attr(prim, "anchor", _attr(prim, "ha", "center")))
            anchor = {"center": "middle", "left": "start", "right": "end"}.get(anchor, anchor)
            elements.append({
                "id": element_id, "type": "text", "layer": "symbol",
                "x": center.x, "y": center.y,
                "text": str(_attr(prim, "text", "")),
                "font_size": _pt_to_cell(float(_attr(prim, "size", 1.0) or 1.0) * 9.0, cell_cm),
                "anchor": anchor,
                "rotate": float(_pose(pose)["rot"] or 0.0)
                          + float(_attr(prim, "rotation", 0.0) or 0.0),
                "font_family": "sans-serif",
                "font_weight": ("bold" if str(_attr(prim, "weight", "")) == "bold"
                                else "normal"),
                "role": "symbol-text",
            })
    for index, text in enumerate(list(_attr(spec, "texts", []) or [])):
        at = _attr(text, "at", [0, 0]) or [0, 0]
        center = transform_point(Point(float(at[0]), float(at[1])), pose, page_y_axis)
        elements.append({
            "id": "%s:text:%d" % (prefix, index), "type": "text", "layer": "symbol",
            "x": center.x, "y": center.y,
            "text": str(_attr(text, "text", "")),
            "font_size": _pt_to_cell(float(_attr(text, "size", 1.0) or 1.0) * 9.0, cell_cm),
            "anchor": str(_attr(text, "anchor", _attr(text, "ha", "middle"))),
            "rotate": float(_pose(pose)["rot"] or 0.0),
            "role": "symbol-text",
        })
    return elements


__all__ = ["transform_point", "transform_points", "transform_bbox", "emit_symbol"]
