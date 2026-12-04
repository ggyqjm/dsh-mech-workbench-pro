#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""SVG serializer for schematic v3.

The serializer consumes the shared :func:`schc.render.scene.build_scene`
output.  It never recomputes symbol/label geometry, so the SVG, the sidecar
and the TikZ source are three views of one scene (``data-scene-hash`` on the
root matches ``sidecar["scene_hash"]`` and the TikZ ``scene_hash``).
"""
from __future__ import annotations

import os
from typing import Any
from xml.sax.saxutils import escape, quoteattr

from .scene import build_scene

_STYLE = """
.page { fill: #ffffff; }
.frame { fill: none; stroke: #111111; stroke-linecap: square; }
.titleblock { fill: none; stroke: #111111; }
.port { fill: #111111; stroke: none; }
.symbol { fill: none; stroke: #111111; stroke-linecap: round; stroke-linejoin: round; }
.symbol-fill { fill: #111111; stroke: none; }
.wire { fill: none; stroke: #111111; stroke-linecap: round; stroke-linejoin: round; }
.junction { fill: #111111; stroke: none; }
.leader { fill: none; stroke: #111111; stroke-width: 0.012; }
.leader-fill { fill: #111111; stroke: none; }
.label { fill: #111111; }
.symbol-text { fill: #111111; }
.netlabel { fill: #111111; }
.annotation { fill: #111111; }
.titleblock-text { fill: #111111; }
""".strip()


def _fmt(value: float) -> str:
    text = ("%.4f" % float(value)).rstrip("0").rstrip(".")
    if text in ("-0", ""):
        return "0"
    return text


def _points_attr(points: list[list[float]]) -> str:
    return " ".join("%s,%s" % (_fmt(p[0]), _fmt(p[1])) for p in points)


def _path_d(points: list[list[float]], closed: bool) -> str:
    if not points:
        return ""
    parts = ["M %s %s" % (_fmt(points[0][0]), _fmt(points[0][1]))]
    for point in points[1:]:
        parts.append("L %s %s" % (_fmt(point[0]), _fmt(point[1])))
    if closed:
        parts.append("Z")
    return " ".join(parts)


def _sy(y: float, page_h: float, flip: bool) -> float:
    return (page_h - float(y)) if flip else float(y)


def _flip_points(points: list[list[float]], page_h: float,
                 flip: bool) -> list[list[float]]:
    return [[float(p[0]), _sy(float(p[1]), page_h, flip)] for p in points]


def _element_svg(element: dict[str, Any], default_font_size: float,
                 page_h: float = 0.0, flip: bool = False) -> str:
    etype = str(element.get("type", ""))
    layer = str(element.get("layer", "symbol"))
    element_id = str(element.get("id", ""))
    if etype == "path":
        closed = bool(element.get("closed"))
        fill = bool(element.get("fill"))
        if layer == "leader":
            if fill:
                css, fill_attr, stroke_attr = "leader-fill", "#111111", "none"
            else:
                css, fill_attr, stroke_attr = "leader", "none", "#111111"
        elif layer == "wire":
            css, fill_attr, stroke_attr = "wire", "none", "#111111"
        elif layer in ("frame", "titleblock"):
            css = "frame" if layer == "frame" else "titleblock"
            fill_attr, stroke_attr = "none", "#111111"
        elif layer == "port":
            css = "port"
            fill_attr = "#111111" if fill else "none"
            stroke_attr = "none" if fill else "#111111"
        elif fill:
            css, fill_attr, stroke_attr = "symbol-fill", "#111111", "none"
        else:
            css, fill_attr, stroke_attr = "symbol", "none", "#111111"
        width = float(element.get("stroke_width", 0.02) or 0.02)
        pts = _flip_points(element.get("points") or [], page_h, flip)
        return ('<path d=%s class="%s" fill="%s" stroke="%s" stroke-width="%s" '
                'stroke-linecap="round" stroke-linejoin="round" data-id=%s/>'
                % (quoteattr(_path_d(pts, closed)), css, fill_attr, stroke_attr,
                   _fmt(width), quoteattr(element_id)))
    if etype == "circle":
        fill = bool(element.get("fill")) or layer == "junction"
        css = "junction" if layer == "junction" else ("symbol-fill" if fill else "symbol")
        fill_attr = "#111111" if fill else "none"
        stroke_attr = "none" if fill else "#111111"
        width = float(element.get("stroke_width", 0.02) or 0.02)
        return ('<circle cx="%s" cy="%s" r="%s" class="%s" fill="%s" stroke="%s" '
                'stroke-width="%s" data-id=%s/>'
                % (_fmt(element.get("cx", 0.0)),
                   _fmt(_sy(element.get("cy", 0.0), page_h, flip)),
                   _fmt(element.get("r", 0.0)), css, fill_attr, stroke_attr,
                   _fmt(width), quoteattr(element_id)))
    if etype == "text":
        size = float(element.get("font_size") or 0.0) or default_font_size
        anchor = str(element.get("anchor", "middle"))
        if anchor not in ("middle", "start", "end"):
            anchor = "middle"
        if layer == "symbol":
            css = "symbol-text"
        elif layer == "netlabel":
            css = "netlabel"
        elif layer == "annotation":
            css = "titleblock-text" if str(element.get("role", "")).startswith("titleblock") else "annotation"
        else:
            css = "label"
        rotate = float(element.get("rotate", 0.0) or 0.0)
        transform = ""
        if abs(rotate) > 1e-9:
            transform = ' transform="rotate(%s %s %s)"' % (
                _fmt(-rotate), _fmt(element.get("x", 0.0)),
                _fmt(_sy(element.get("y", 0.0), page_h, flip)))
        family = element.get("font_family")
        family_attr = ' font-family=%s' % quoteattr(str(family)) if family else ""
        weight = str(element.get("font_weight", "") or "")
        weight_attr = ' font-weight="bold"' if weight == "bold" else ""
        return ('<text x="%s" y="%s" font-size="%s"%s text-anchor="%s" '
                'dy="0.35em" fill="#111111" class="%s" data-id=%s%s>%s</text>'
                % (_fmt(element.get("x", 0.0)),
                   _fmt(_sy(element.get("y", 0.0), page_h, flip)),
                   _fmt(size), family_attr + weight_attr, anchor, css,
                   quoteattr(element_id), transform,
                   escape(str(element.get("text", "")))))
    return ""


def render_from_scene(scene: dict[str, Any]) -> str:
    """Serialize a pre-built scene to an SVG document."""
    page = scene.get("page") or {}
    width_cm = float(page.get("w_cm", page.get("w", 12.0)))
    height_cm = float(page.get("h_cm", page.get("h", 16.0)))
    width_cells = float(page.get("w", 12.0))
    height_cells = float(page.get("h", 16.0))
    font = scene.get("font") or {}
    default_font_size = float(font.get("size_cell", 0.35))
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        ('<svg xmlns="http://www.w3.org/2000/svg" width="%scm" height="%scm" '
         'viewBox="0 0 %s %s" data-scene-hash=%s data-element-count="%d" '
         'data-page-id=%s data-theme=%s data-sheet=%s>'
         % (_fmt(width_cm), _fmt(height_cm), _fmt(width_cells), _fmt(height_cells),
            quoteattr(str(scene.get("scene_hash", ""))), int(scene.get("element_count", 0)),
            quoteattr(str(page.get("id", ""))),
            quoteattr(str((scene.get("style") or {}).get("theme", ""))),
            quoteattr(str(page.get("sheet", ""))))),
        '  <title>schematic-v3</title>',
        '  <defs><style><![CDATA[%s]]></style></defs>' % _STYLE,
        ('  <rect class="page" x="0" y="0" width="%s" height="%s" '
         'fill="#ffffff" stroke="none"/>'
         % (_fmt(width_cells), _fmt(height_cells))),
    ]
    grouped: dict[str, list[dict[str, Any]]] = {}
    for element in scene.get("elements") or []:
        grouped.setdefault(str(element.get("layer", "symbol")), []).append(element)
    flip = str((scene.get("coordinate_space") or {}).get("y_axis", "up")) == "up"
    for layer in ("frame", "titleblock", "symbol", "wire", "junction", "port",
                  "leader", "label", "netlabel", "annotation"):
        items = grouped.get(layer) or []
        if not items:
            continue
        lines.append('  <g id=%s>' % quoteattr(layer))
        for element in items:
            lines.append("    " + _element_svg(element, default_font_size,
                                               height_cells, flip))
        lines.append("  </g>")
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def render(labeled: dict, page: dict | None = None,
           coordinate_space: dict | None = None,
           config: dict | None = None) -> str:
    """Render a LabeledIR to an SVG string."""
    scene = build_scene(labeled, page=page, coordinate_space=coordinate_space,
                        config=config)
    return render_from_scene(scene)


def write(labeled: dict, path: str, page: dict | None = None,
          coordinate_space: dict | None = None,
          config: dict | None = None) -> str:
    """Render and write an SVG file; multi-page writes ``.p1/.p2`` and returns first."""
    raw_pages = labeled.get("pages") if isinstance(labeled, dict) else None
    if page is None and isinstance(raw_pages, list) and len(raw_pages) > 1:
        return write_pages(labeled, path, pages=raw_pages,
                           coordinate_space=coordinate_space, config=config)[0]
    svg = render(labeled, page=page, coordinate_space=coordinate_space, config=config)
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(svg)
    return path


# ---------------------------------------------------------------------------
# Multi-page (PageIR) rendering
# ---------------------------------------------------------------------------
def render_pages(labeled: dict, pages: list[dict] | None = None,
                 coordinate_space: dict | None = None,
                 config: dict | None = None) -> list[str]:
    """Render every PageIR page to its own SVG document (same order as pages)."""
    from .scene import build_pages

    return [render_from_scene(scene)
            for scene in build_pages(labeled, pages=pages,
                                     coordinate_space=coordinate_space,
                                     config=config)]


def page_paths(path: str, count: int) -> list[str]:
    """Stable per-page file names: ``<stem>.p1.svg`` ... ``<stem>.pN.svg``."""
    base, ext = os.path.splitext(str(path))
    if not ext:
        ext = ".svg"
    return ["%s.p%d%s" % (base, index + 1, ext) for index in range(count)]


def write_pages(labeled: dict, path: str, pages: list[dict] | None = None,
                coordinate_space: dict | None = None,
                config: dict | None = None) -> list[str]:
    """Render all pages and write one SVG per page; returns the written paths."""
    documents = render_pages(labeled, pages=pages,
                             coordinate_space=coordinate_space, config=config)
    paths = page_paths(path, len(documents))
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    for target, document in zip(paths, documents):
        with open(target, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(document)
    return paths


__all__ = ["render", "render_from_scene", "render_pages", "write", "write_pages",
           "page_paths"]
