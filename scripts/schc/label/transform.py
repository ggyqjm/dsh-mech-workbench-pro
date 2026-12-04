#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Symbol / pose helpers for the label solver.

SymbolSpec local coordinates are y-up (see contract §2: a transistor's
collector sits at ``[0, +0.55]``).  Page coordinates in schematic v2 are
y-down (row order), matching SVG.  The single conversion lives here:

    mirror (x-axis mirror in symbol frame) -> rotation -> translation

``page_y_axis="up"`` is supported for callers that use a mathematical page
frame; in that case the local y sign is preserved and the rotation turns the
other way so that ``rot`` stays visually counter-clockwise.
"""
from __future__ import annotations

import math

from ..geometry import Point, Rect

_EPS = 1e-9


def attr(obj: object, name: str, default: object = None) -> object:
    """Read *name* from a dataclass-like object or a dict."""
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def spec_with_params(spec: object, params: object = None) -> object:
    """Expand parameterised symbols (IC/Block/Header/R_array/MIXER_RING).

    A SymbolSpec with ``dynamic_pins`` is only a template: the instance
    geometry (pin names/sides/bbox) lives in ``Component.params``.  Label
    placement must see the expanded shape, otherwise an IC with explicit
    netlist pins is measured as the static default and labels/obstacles land
    on the wrong box.  Non-dynamic specs pass through unchanged.
    """
    if spec is None:
        return None
    dynamic = attr(spec, "dynamic_pins", None)
    if not dynamic:
        return spec
    from ..symbols.dynamic import expand_dynamic
    if isinstance(spec, dict):
        from ..symbols.spec import SymbolSpec
        spec = SymbolSpec.from_dict(dict(spec))
    return expand_dynamic(spec, dict(params or {}))


def spec_pin_points(spec: object) -> list[tuple[str, Point]]:
    """Return ``[(pin_name, local_point), ...]`` for a SymbolSpec."""
    out: list[tuple[str, Point]] = []
    for pin in attr(spec, "pins", []) or []:
        name = str(attr(pin, "name", ""))
        at = attr(pin, "at", [0.0, 0.0]) or [0.0, 0.0]
        out.append((name, Point(float(at[0]), float(at[1]))))
    return out


def spec_pin_numbers(spec: object) -> dict[str, str]:
    """Map pin-name -> pin-number (empty when the spec omits numbers)."""
    out: dict[str, str] = {}
    for pin in attr(spec, "pins", []) or []:
        name = str(attr(pin, "name", ""))
        out[name] = str(attr(pin, "number", name))
    return out


def spec_bbox(spec: object) -> Rect:
    raw = attr(spec, "bbox", [-0.5, -0.5, 0.5, 0.5]) or [-0.5, -0.5, 0.5, 0.5]
    return Rect(float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3]))


def spec_body(spec: object) -> list[dict]:
    return [dict(item) if isinstance(item, dict) else item
            for item in (attr(spec, "body", []) or [])]


def spec_texts(spec: object) -> list[dict]:
    return [dict(item) if isinstance(item, dict) else item
            for item in (attr(spec, "texts", []) or [])]


def pose_dict(pose: object) -> dict:
    """Normalize a Pose dataclass / dict to a plain dict."""
    if pose is None:
        return {"x": 0.0, "y": 0.0, "rot": 0, "mirror": 0}
    if isinstance(pose, dict):
        return {"x": float(pose.get("x", 0.0)), "y": float(pose.get("y", 0.0)),
                "rot": int(pose.get("rot", 0)), "mirror": int(pose.get("mirror", 0))}
    return {"x": float(getattr(pose, "x", 0.0)), "y": float(getattr(pose, "y", 0.0)),
            "rot": int(getattr(pose, "rot", 0)), "mirror": int(getattr(pose, "mirror", 0))}


def _rotate(dx: float, dy: float, rot: int, page_y_axis: str) -> tuple[float, float]:
    theta = math.radians(rot % 360)
    cos_t, sin_t = math.cos(theta), math.sin(theta)
    if page_y_axis == "down":
        # A visually counter-clockwise turn in a y-down frame is a
        # mathematical clockwise rotation.
        return (dx * cos_t + dy * sin_t, -dx * sin_t + dy * cos_t)
    return (dx * cos_t - dy * sin_t, dx * sin_t + dy * cos_t)


def transform_point(point: Point, pose: object, page_y_axis: str = "up") -> Point:
    """Transform a SymbolSpec local point into page coordinates."""
    p = pose_dict(pose)
    dx, dy = float(point.x), float(point.y)
    if p["mirror"]:
        dy = -dy
    if page_y_axis == "down":
        dy = -dy          # symbol local frame is y-up; page frame is y-down
    rx, ry = _rotate(dx, dy, p["rot"], page_y_axis)
    return Point(p["x"] + rx, p["y"] + ry)


def transform_rect(rect: Rect, pose: object, page_y_axis: str = "up") -> Rect:
    """Axis-aligned bounding box of *rect* after a pose transform."""
    corners = [Point(rect.x0, rect.y0), Point(rect.x1, rect.y0),
               Point(rect.x0, rect.y1), Point(rect.x1, rect.y1)]
    pts = [transform_point(c, pose, page_y_axis) for c in corners]
    return Rect(min(p.x for p in pts), min(p.y for p in pts),
                max(p.x for p in pts), max(p.y for p in pts))


def world_bbox(spec: object, pose: object, page_y_axis: str = "up") -> Rect:
    return transform_rect(spec_bbox(spec), pose, page_y_axis)


def world_pins(spec: object, pose: object, page_y_axis: str = "up") -> dict[str, Point]:
    return {name: transform_point(point, pose, page_y_axis)
            for name, point in spec_pin_points(spec)}


def world_ink_bbox(spec: object, pose: object, page_y_axis: str = "up") -> Rect:
    """Bounding box of pins + body primitives (contract §2, ink_bbox)."""
    points: list[Point] = [p for _, p in spec_pin_points(spec)]
    for prim in spec_body(spec):
        op = str(attr(prim, "op", ""))
        if op in ("line", "polyline", "polygon"):
            pts = attr(prim, "pts", []) or []
            points.extend(Point(float(x), float(y)) for x, y in pts)
        elif op == "rect":
            raw = attr(prim, "rect", [0, 0, 0, 0]) or [0, 0, 0, 0]
            x0, y0, x1, y1 = (float(v) for v in raw)
            points.extend([Point(x0, y0), Point(x1, y0), Point(x0, y1), Point(x1, y1)])
        elif op in ("circle", "arc"):
            c = attr(prim, "c", [0, 0]) or [0, 0]
            r = float(attr(prim, "r", 0.0) or 0.0)
            points.extend([Point(float(c[0]) - r, float(c[1]) - r),
                           Point(float(c[0]) + r, float(c[1]) + r)])
        elif op == "text":
            at = attr(prim, "at", [0, 0]) or [0, 0]
            points.append(Point(float(at[0]), float(at[1])))
    for text in spec_texts(spec):
        at = attr(text, "at", [0, 0]) or [0, 0]
        points.append(Point(float(at[0]), float(at[1])))
    if not points:
        return world_bbox(spec, pose, page_y_axis)
    pts = [transform_point(p, pose, page_y_axis) for p in points]
    return Rect(min(p.x for p in pts), min(p.y for p in pts),
                max(p.x for p in pts), max(p.y for p in pts))


def transform_polyline(points: list[Point], pose: object, page_y_axis: str = "up") -> list[Point]:
    return [transform_point(p, pose, page_y_axis) for p in points]


__all__ = ["attr", "spec_with_params", "spec_pin_points", "spec_pin_numbers",
           "spec_bbox", "spec_body", "spec_texts", "pose_dict",
           "transform_point", "transform_rect", "world_bbox", "world_pins",
           "world_ink_bbox", "transform_polyline"]
