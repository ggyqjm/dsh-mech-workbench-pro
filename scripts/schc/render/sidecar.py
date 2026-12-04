#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The single sidecar builder for schematic v3 (contract §4).

Schema ``schc.sidecar.v3``::

    {
      "schema": "schc.sidecar.v3",
      "version": 3,
      "design_hash": "<sha256 of the design payload carried by LabeledIR>",
      "pages": [{
        "id": "main:p1", "sheet": "main",
        "page": {"w": <cell>, "h": <cell>, "w_cm": <cm>, "h_cm": <cm>,
                 "unit": "cell", "margin": <cell>, "frame": "..."},
        "coordinate_space": {"unit": "cell", "y_axis": "down",
                             "origin": "top-left", "cell_cm": <cm>},
        "font": {...}, "style": {...}, "layout": {...},
        "symbols": [{ref, kind, pose, bbox, ink_bbox, pins, element_ids}],
        "pins": [{ref, pin, net, x, y}],
        "wires": [...], "junctions": [...], "labels": [...],
        "net_labels": [...], "ports": [...], "annotations": [...],
        "body_ink": [[x0,y0,x1,y1], ...],
        "readability": {...},
        "scene_hash": "...", "element_count": <int>,
        "elements": [<scene primitives, identical to the SVG/TikZ source>]
      }]
    }

The flat single-page fields are kept at the top level as well so v2 consumers
(``schematic_ink_audit`` etc.) keep working; ``pages`` is the canonical v3 view.
Both this module and :mod:`schc.render.svg` / :mod:`schc.render.tikz` consume
``render.scene.build_scene`` — the sidecar is not a second geometry computation.
"""
from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Mapping

from .scene import build_pages as build_scene_pages
from .scene import build_scene


def _design_hash(labeled: Mapping[str, Any]) -> str:
    payload = {
        "sheet_id": labeled.get("sheet_id", ""),
        "components": labeled.get("components") or [],
        "nets": labeled.get("nets") or [],
        "ports": labeled.get("ports") or [],
        "styles": labeled.get("styles") or {},
    }
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _page_sidecar(scene: Mapping[str, Any], labeled: Mapping[str, Any]) -> dict[str, Any]:
    stats = dict(labeled.get("label_stats") or {})
    readability = {
        "label_overlap": int(stats.get("overlap", 0)),
        "label_on_wire": int(stats.get("on_wire", 0)),
        "out_of_page": int(stats.get("out_of_page", 0)),
        "label_count": int(stats.get("labels", 0)) + int(stats.get("net_labels", 0)),
    }
    pins: list[dict[str, Any]] = []
    for symbol in scene["symbols"]:
        for pin in symbol.get("pins") or []:
            pins.append({"ref": symbol["ref"], "pin": pin.get("name", ""),
                         "number": pin.get("number", ""), "net": pin.get("net", ""),
                         "x": pin.get("x"), "y": pin.get("y")})
    page = dict(scene["page"])
    return {
        "id": page.get("id", ""),
        "sheet": page.get("sheet", ""),
        "page": page,
        "coordinate_space": dict(scene["coordinate_space"]),
        "font": dict(scene["font"]),
        "style": dict(scene.get("style") or {}),
        "layout": dict(scene.get("layout") or {}),
        "symbols": list(scene["symbols"]),
        "pins": pins,
        "wires": list(scene["wires"]),
        "junctions": list(scene["junctions"]),
        "labels": list(scene["labels"]),
        "net_labels": list(scene["net_labels"]),
        "ports": list(scene.get("ports") or []),
        "annotations": list(scene.get("annotations") or []),
        "body_ink": [symbol["ink_bbox"] for symbol in scene["symbols"]],
        "readability": readability,
        "scene_hash": scene["scene_hash"],
        "element_count": scene["element_count"],
        "elements": list(scene["elements"]),
        "ink_bbox": scene["ink_bbox"],
    }


def build(labeled: dict, page: dict | None = None,
          coordinate_space: dict | None = None,
          config: dict | None = None) -> dict[str, Any]:
    """Build the canonical sidecar dict for a LabeledIR.

    Single-page LabeledIR keeps the v2-compatible flat view; a multi-page
    ``labeled["pages"]`` (PageIR result from label.solve) returns the v3
    ``pages: [...]`` document.
    """
    raw_pages = labeled.get("pages") if isinstance(labeled, dict) else None
    if page is None and isinstance(raw_pages, list) and len(raw_pages) > 1:
        return build_pages(labeled, pages=raw_pages,
                           coordinate_space=coordinate_space, config=config)
    scene = build_scene(labeled, page=page, coordinate_space=coordinate_space,
                        config=config)
    flat = _page_sidecar(scene, labeled)
    sidecar: dict[str, Any] = {
        "schema": "schc.sidecar.v3",
        "version": 3,
        "design_hash": _design_hash(labeled),
        "page_count": 1,
        "pages": [flat],
    }
    # v2-compatible flat view (first page).
    for key in ("scene_hash", "element_count", "page", "coordinate_space",
                "font", "style", "layout", "symbols", "pins", "wires",
                "junctions", "labels", "net_labels", "ports", "annotations",
                "body_ink", "readability", "elements", "ink_bbox"):
        sidecar[key] = flat[key]
    return sidecar


def build_pages(labeled: dict, pages: list[dict] | None = None,
                coordinate_space: dict | None = None,
                config: dict | None = None) -> dict[str, Any]:
    """Build the multi-page v3 sidecar: ``{schema, version, pages: [...]}``."""
    scenes = build_scene_pages(labeled, pages=pages, coordinate_space=coordinate_space,
                               config=config)
    page_list = [_page_sidecar(scene, labeled) for scene in scenes]
    return {
        "schema": "schc.sidecar.v3",
        "version": 3,
        "design_hash": _design_hash(labeled),
        "page_count": len(page_list),
        "pages": page_list,
    }


def dumps(sidecar: dict[str, Any]) -> str:
    """Canonical JSON text for a sidecar (stable key order)."""
    return json.dumps(sidecar, ensure_ascii=False, indent=2, sort_keys=False) + "\n"


def _write_json(data: dict[str, Any], path: str) -> str:
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(dumps(data))
    return path


def write(labeled: dict, path: str, page: dict | None = None,
          coordinate_space: dict | None = None,
          config: dict | None = None) -> str:
    """Build and write the single-page sidecar JSON; returns the path."""
    return _write_json(build(labeled, page=page, coordinate_space=coordinate_space,
                             config=config), path)


def write_pages(labeled: dict, path: str, pages: list[dict] | None = None,
                coordinate_space: dict | None = None,
                config: dict | None = None) -> str:
    """Build and write the multi-page sidecar JSON; returns the path."""
    return _write_json(build_pages(labeled, pages=pages,
                                   coordinate_space=coordinate_space,
                                   config=config), path)


__all__ = ["build", "build_pages", "dumps", "write", "write_pages"]
