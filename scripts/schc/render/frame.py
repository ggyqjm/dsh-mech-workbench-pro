#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Page frame / title block / port glyphs for schematic v3.

All returned records are backend-neutral scene elements (``path`` / ``text``),
exactly the same schema consumed by :mod:`schc.render.svg` and
:mod:`schc.render.tikz`.  Frame geometry is derived from
:class:`schc.label.annotations.PageLayout`, the same layout object the label
solver used to place the page annotations, so frame lines and annotation text
cannot drift apart.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

from ..label.annotations import PageLayout, port_slots
from .style import StyleSpec

_EPS = 1e-9


def _rect_path(x0: float, y0: float, x1: float, y1: float, element_id: str,
               width: float, layer: str = "frame") -> dict[str, Any]:
    return {
        "id": element_id, "type": "path", "layer": layer,
        "points": [[float(x0), float(y0)], [float(x1), float(y0)],
                   [float(x1), float(y1)], [float(x0), float(y1)]],
        "closed": True, "fill": False, "stroke_width": float(width),
    }


def _line(points: list[list[float]], element_id: str, width: float,
          layer: str = "frame") -> dict[str, Any]:
    return {
        "id": element_id, "type": "path", "layer": layer,
        "points": [[float(x), float(y)] for x, y in points],
        "closed": False, "fill": False, "stroke_width": float(width),
    }


def _triangle(tip: tuple[float, float], base_a: tuple[float, float],
              base_b: tuple[float, float], element_id: str,
              width: float) -> dict[str, Any]:
    return {
        "id": element_id, "type": "path", "layer": "port",
        "points": [[float(tip[0]), float(tip[1])],
                   [float(base_a[0]), float(base_a[1])],
                   [float(base_b[0]), float(base_b[1])]],
        "closed": True, "fill": True, "stroke_width": float(width),
    }


def frame_elements(layout: PageLayout, style: StyleSpec) -> list[dict[str, Any]]:
    """Draw page border(s), header/footer rules and the title-block box."""
    elements: list[dict[str, Any]] = []
    width = style.frame_width_cell
    if layout.frame == "none" or width <= 0:
        return elements
    margin = layout.margin
    x0, y0, x1, y1 = margin, margin, layout.w - margin, layout.h - margin
    if layout.frame == "exam":
        # Double border: the outer ring lives in the page margin band.
        ring = min(margin * 0.45, 0.30)
        ox0, oy0, ox1, oy1 = x0 - ring, y0 - ring, x1 + ring, y1 + ring
        elements.append(_rect_path(ox0, oy0, ox1, oy1, "frame:outer", width * 1.5))
        elements.append(_rect_path(x0, y0, x1, y1, "frame:inner", width * 0.8))
    else:
        elements.append(_rect_path(x0, y0, x1, y1, "frame:box", width))
    # Header / footer rules: exam frame has real inner bands; box frame uses
    # the border itself (header/footer text lives in the page margin band).
    if layout.header.height > _EPS and layout.frame == "exam":
        if layout.y_axis == "up":
            y = layout.header.y0
        else:
            y = layout.header.y1
        elements.append(_line([[x0, y], [x1, y]], "frame:header_rule", width * 0.7))
    if layout.footer.height > _EPS and layout.frame == "exam":
        if layout.y_axis == "up":
            y = layout.footer.y1
        else:
            y = layout.footer.y0
        elements.append(_line([[x0, y], [x1, y]], "frame:footer_rule", width * 0.7))
    if layout.title_block is not None:
        block = layout.title_block
        elements.append(_rect_path(block.x0, block.y0, block.x1, block.y1,
                                   "titleblock:box", width * 0.8, layer="titleblock"))
        rows = 5
        row_h = block.height / rows
        for row in range(1, rows):
            # Row boundaries are indexed from the visual top of the block.
            if layout.y_axis == "up":
                y = block.y1 - row * row_h
            else:
                y = block.y0 + row * row_h
            elements.append(_line([[block.x0, y], [block.x1, y]],
                                  "titleblock:row:%d" % row, width * 0.5,
                                  layer="titleblock"))
        split = block.x0 + block.width * 0.24
        elements.append(_line([[split, block.y0], [split, block.y1]],
                              "titleblock:split", width * 0.5, layer="titleblock"))
    return elements


def annotation_elements(annotations: Iterable[Mapping[str, Any]],
                        style: StyleSpec) -> list[dict[str, Any]]:
    """Turn label-produced page annotations into scene text elements."""
    elements: list[dict[str, Any]] = []
    for item in annotations:
        text = str(item.get("text", ""))
        if not text:
            continue
        elements.append({
            "id": str(item.get("id", "annot")),
            "type": "text",
            "layer": "annotation",
            "x": float(item.get("x", 0.0)),
            "y": float(item.get("y", 0.0)),
            "text": text,
            "font_size": float(item.get("size_cell") or style.size_cell),
            "font_family": style.font_stack,
            "font_key": style.font_key,
            "font_weight": str(item.get("font_weight", "normal")),
            "anchor": str(item.get("anchor", "start")),
            "rotate": 0.0,
            "role": str(item.get("role", "annotation")),
        })
    return elements


def port_elements(ports: Iterable[Mapping[str, Any]], layout: PageLayout,
                  style: StyleSpec) -> list[dict[str, Any]]:
    """Draw port arrow glyphs at the page border (text comes from annotations)."""
    elements: list[dict[str, Any]] = []
    width = style.frame_width_cell
    size = 0.18
    half = size * 0.62
    for slot in port_slots(ports, layout):
        side = slot["side"]
        direction = slot["direction"]
        x, y = float(slot["x"]), float(slot["y"])
        element_id = "port:arrow:%s" % slot["name"]
        if side in ("left", "right"):
            inward = 1.0 if side == "left" else -1.0
            if direction in ("out", "output"):
                tip = (x, y)
                base_a = (x + inward * size, y + half)
                base_b = (x + inward * size, y - half)
            elif direction in ("bidir", "bidirectional", "inout", "input_output"):
                # Diamond: two triangles sharing the border point.
                elements.append(_triangle((x, y), (x + inward * size, y + half),
                                          (x + inward * size, y - half),
                                          element_id + ":a", width))
                tip = (x, y)
                base_a = (x - inward * size, y + half)
                base_b = (x - inward * size, y - half)
            else:  # input arrow points into the page
                tip = (x + inward * size, y)
                base_a = (x, y + half)
                base_b = (x, y - half)
        else:
            inward = 1.0 if side == "bottom" else -1.0
            if direction in ("out", "output"):
                tip = (x, y)
                base_a = (x + half, y + inward * size)
                base_b = (x - half, y + inward * size)
            elif direction in ("bidir", "bidirectional", "inout", "input_output"):
                elements.append(_triangle((x, y), (x + half, y + inward * size),
                                          (x - half, y + inward * size),
                                          element_id + ":a", width))
                tip = (x, y)
                base_a = (x + half, y - inward * size)
                base_b = (x - half, y - inward * size)
            else:
                tip = (x, y + inward * size)
                base_a = (x + half, y)
                base_b = (x - half, y)
        elements.append(_triangle(tip, base_a, base_b, element_id, width))
    return elements


__all__ = ["annotation_elements", "frame_elements", "port_elements"]
