#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Backend-neutral render scene — the single geometry source for SVG + sidecar.

``build_scene(labeled, page, coordinate_space, config)`` expands a LabeledIR
into a flat list of primitive elements with stable ids.  ``render.svg``
serializes those elements to SVG; ``render.sidecar`` serializes the same list
to JSON.  Neither serializer invents geometry of its own, which is what
"SVG 与 sidecar 同源" means in the v2 contract.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from ..geometry import Point, Rect
from ..label.metrics import TextStyle, resolve_text_style, text_rect, text_size, text_width_em
from .symbols import emit_symbol, transform_bbox, transform_point, transform_points

_NDIGITS = 6


def _round(value: float) -> float:
    return round(float(value), _NDIGITS)


def _attr(obj: object, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _normalize_page(page: dict | None, labeled: dict, config: dict,
                    cell_cm: float) -> dict[str, Any]:
    raw = page if isinstance(page, dict) else None
    if raw is None:
        raw = labeled.get("page") if isinstance(labeled.get("page"), dict) else None
    if raw is None:
        sizes = labeled.get("sheet_sizes") or {}
        if isinstance(sizes, dict) and sizes:
            raw = next(iter(sizes.values()))
    if not isinstance(raw, dict):
        raw = {"w": 12.0, "h": 16.0}
    if "w" in raw and "h" in raw:
        w, h = float(raw["w"]), float(raw["h"])
        unit = str(raw.get("unit", "cell"))
    elif "w_cm" in raw and "h_cm" in raw:
        w, h = float(raw["w_cm"]) / cell_cm, float(raw["h_cm"]) / cell_cm
        unit = "cell"
    else:
        w, h = 12.0, 16.0
        unit = "cell"
    if unit == "cm":
        w, h = w / cell_cm, h / cell_cm
    margin = float(raw.get("margin", config.get("page_margin", 0.30)))
    return {"w": w, "h": h, "unit": "cell", "margin": margin,
            "w_cm": w * cell_cm, "h_cm": h * cell_cm}


def _normalize_coordinate_space(cs: dict | None, cell_cm: float) -> dict[str, Any]:
    raw = dict(cs or {})
    y_axis = str(raw.get("y_axis", "up"))
    return {"unit": "cell",
            "y_axis": y_axis,
            "origin": str(raw.get("origin", "bottom-left" if y_axis == "up" else "top-left")),
            "cell_cm": float(raw.get("cell_cm", cell_cm))}


def _style_for(labeled: dict, config: dict) -> TextStyle:
    info = labeled.get("label_style")
    if isinstance(info, dict):
        merged = dict(config or {})
        merged.setdefault("font_family", info.get("family"))
        merged.setdefault("font_size_pt", info.get("size_pt"))
        merged.setdefault("cell_cm", info.get("cell_cm"))
        return resolve_text_style(merged, labeled.get("styles"))
    return resolve_text_style(config, labeled.get("styles"))


def _label_anchor(anchor: str) -> str:
    return {"center": "middle", "middle": "middle",
            "left": "start", "start": "start",
            "right": "end", "end": "end"}.get(str(anchor), "middle")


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
        w = text_width_em(str(element.get("text", ""))) * size
        h = size
        x, y = float(element["x"]), float(element["y"])
        return Rect(x - w / 2.0, y - h / 2.0, x + w / 2.0, y + h / 2.0)
    return None


def build_scene(labeled: dict, page: dict | None = None,
                coordinate_space: dict | None = None,
                config: dict | None = None) -> dict[str, Any]:
    """Expand *labeled* into a deterministic, backend-neutral scene dict."""
    cfg = dict(config or {})
    style = _style_for(labeled, cfg)
    cs = _normalize_coordinate_space(coordinate_space, style.cell_cm)
    page_info = _normalize_page(page, labeled, cfg, cs["cell_cm"])
    page_y_axis = str(cfg.get("page_y_axis", labeled.get("page_y_axis", cs.get("y_axis", "up"))))
    elements: list[dict[str, Any]] = []
    symbols = labeled.get("symbols") or {}
    components: list[dict[str, Any]] = []
    for comp in labeled.get("components") or []:
        ref = str(comp.get("ref", ""))
        kind = str(comp.get("kind", ""))
        pose = comp.get("pose") or {}
        spec = symbols.get(kind) if isinstance(symbols, dict) else None
        bbox = (transform_bbox(spec.get("bbox", [-0.5, -0.5, 0.5, 0.5]), pose, page_y_axis)
                if isinstance(spec, dict) else Rect(
                    float(pose.get("x", 0.0)) - 0.5, float(pose.get("y", 0.0)) - 0.5,
                    float(pose.get("x", 0.0)) + 0.5, float(pose.get("y", 0.0)) + 0.5))
        ink = (_spec_ink_bbox(spec, pose, page_y_axis) if isinstance(spec, dict) else bbox)
        element_ids: list[str] = []
        if isinstance(spec, dict):
            for element in emit_symbol(spec, pose, "sym:%s" % ref, page_y_axis,
                                       cell_cm=cs["cell_cm"]):
                elements.append(element)
                element_ids.append(str(element["id"]))
        components.append({"ref": ref, "kind": kind, "pose": pose,
                           "bbox": [_round(v) for v in bbox.as_tuple()],
                           "ink_bbox": [_round(v) for v in ink.as_tuple()],
                           "element_ids": element_ids})
    wire_views: list[dict[str, Any]] = []
    for index, wire in enumerate(labeled.get("wires") or []):
        net = str(wire.get("net", ""))
        pts = [Point(float(p[0]), float(p[1])) for p in wire.get("points") or []]
        if len(pts) < 2:
            continue
        element_id = "wire:%s:%d" % (net, index)
        elements.append({"id": element_id, "type": "path", "layer": "wire",
                         "points": [[p.x, p.y] for p in pts], "closed": False,
                         "fill": False, "stroke_width": 0.02})
        wire_views.append({"id": element_id, "net": net,
                           "points": [[_round(p.x), _round(p.y)] for p in pts]})
    junctions: list[dict[str, Any]] = []
    for index, junction in enumerate(sorted(labeled.get("junctions") or [],
                                            key=lambda j: (float(j.get("x", 0.0)),
                                                           float(j.get("y", 0.0))))):
        element_id = "junction:%d" % index
        elements.append({"id": element_id, "type": "circle", "layer": "junction",
                         "cx": float(junction.get("x", 0.0)),
                         "cy": float(junction.get("y", 0.0)), "r": 0.055,
                         "fill": True, "stroke_width": 0.0})
        junctions.append({"id": element_id, "x": _round(float(junction.get("x", 0.0))),
                          "y": _round(float(junction.get("y", 0.0))), "r": 0.055})
    label_views: list[dict[str, Any]] = []
    for item in labeled.get("labels") or []:
        owner = str(item.get("owner", ""))
        kind = str(item.get("kind", "label"))
        text = str(item.get("text", ""))
        x, y = float(item.get("x", 0.0)), float(item.get("y", 0.0))
        rect = text_rect(x, y, text, style)
        element_id = "label:%s:%s" % (owner, kind)
        leader = item.get("leader")
        if leader:
            leader_id = "leader:%s:%s" % (owner, kind)
            elements.append({"id": leader_id, "type": "path", "layer": "leader",
                             "points": [[float(p[0]), float(p[1])] for p in leader],
                             "closed": False, "fill": False, "stroke_width": 0.012})
        elements.append({"id": element_id, "type": "text", "layer": "label",
                         "x": x, "y": y, "text": text,
                         "font_size": style.size_cell,
                         "cell_cm": style.cell_cm,
                         "font_family": style.font_stack,
                         "anchor": _label_anchor(str(item.get("anchor", "center"))),
                         "rotate": 0.0, "role": kind})
        label_views.append({"id": element_id, "owner": owner, "kind": kind,
                            "text": text, "x": _round(x), "y": _round(y),
                            "anchor": str(item.get("anchor", "center")),
                            "leader": leader,
                            "rect": [_round(v) for v in rect.as_tuple()]})
    net_label_views: list[dict[str, Any]] = []
    for index, item in enumerate(labeled.get("net_labels") or []):
        net = str(item.get("net", ""))
        text = str(item.get("text", ""))
        x, y = float(item.get("x", 0.0)), float(item.get("y", 0.0))
        rect = text_rect(x, y, text, style)
        element_id = "netlabel:%s:%d" % (net, index)
        elements.append({"id": element_id, "type": "text", "layer": "netlabel",
                         "x": x, "y": y, "text": text,
                         "font_size": style.size_cell,
                         "cell_cm": style.cell_cm,
                         "font_family": style.font_stack,
                         "anchor": "middle", "rotate": 0.0, "role": "net"})
        net_label_views.append({"id": element_id, "net": net, "text": text,
                                "x": _round(x), "y": _round(y),
                                "rect": [_round(v) for v in rect.as_tuple()]})
    ink_rects = [r for r in (_element_bbox(e) for e in elements) if r is not None]
    if ink_rects:
        ink = ink_rects[0]
        for rect in ink_rects[1:]:
            ink = ink.union(rect)
        ink_tuple = [_round(v) for v in ink.as_tuple()]
    else:
        ink_tuple = [0.0, 0.0, 0.0, 0.0]
    scene: dict[str, Any] = {
        "version": 2,
        "page": {"w": _round(page_info["w"]), "h": _round(page_info["h"]),
                 "unit": "cell", "margin": _round(page_info["margin"]),
                 "w_cm": _round(page_info["w_cm"]), "h_cm": _round(page_info["h_cm"])},
        "coordinate_space": cs,
        "font": {"family": style.family, "stack": style.font_stack,
                 "size_pt": style.size_pt, "size_cell": _round(style.size_cell),
                 "cell_cm": style.cell_cm},
        "symbols": components,
        "wires": wire_views,
        "junctions": junctions,
        "labels": label_views,
        "net_labels": net_label_views,
        "elements": elements,
        "ink_bbox": ink_tuple,
    }
    scene["element_count"] = len(elements)
    scene["scene_hash"] = scene_hash(scene)
    return scene


def scene_hash(scene: dict) -> str:
    """Stable SHA-256 of the scene geometry (scene_hash itself excluded)."""
    core = {k: v for k, v in scene.items() if k != "scene_hash"}
    payload = json.dumps(core, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


__all__ = ["build_scene", "scene_hash"]
