#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The single sidecar builder for schematic v2 (contract §4).

Schema ``schc.sidecar.v2``::

    {
      "schema": "schc.sidecar.v2",
      "version": 2,
      "scene_hash": "<sha256 of the shared render scene>",
      "element_count": <int>,
      "page": {"w": <cell>, "h": <cell>, "w_cm": <cm>, "h_cm": <cm>,
               "unit": "cell", "margin": <cell>},
      "coordinate_space": {"unit": "cell", "y_axis": "down",
                           "origin": "top-left", "cell_cm": <cm>},
      "font": {"family", "stack", "size_pt", "size_cell", "cell_cm"},
      "symbols":      [{ref, kind, pose, bbox, ink_bbox, element_ids}],
      "wires":        [{id, net, points}],
      "junctions":    [{id, x, y, r}],
      "labels":       [{id, owner, kind, text, x, y, anchor, leader, rect}],
      "net_labels":   [{id, net, text, x, y, rect}],
      "ports":        [{name, net, direction}],
      "body_ink":     [[x0,y0,x1,y1], ...],
      "readability":  {label_overlap, label_on_wire, out_of_page, label_count},
      "elements":     [<scene primitives, identical to the SVG source>]
    }

Both this module and :mod:`schc.render.svg` call ``scene.build_scene`` — the
sidecar is not a second geometry computation.
"""
from __future__ import annotations

import json
import os
from typing import Any

from .scene import build_scene


def build(labeled: dict, page: dict | None = None,
          coordinate_space: dict | None = None,
          config: dict | None = None) -> dict[str, Any]:
    """Build the one canonical sidecar dict for a LabeledIR."""
    scene = build_scene(labeled, page=page, coordinate_space=coordinate_space,
                        config=config)
    stats = dict(labeled.get("label_stats") or {})
    readability = {
        "label_overlap": int(stats.get("overlap", 0)),
        "label_on_wire": int(stats.get("on_wire", 0)),
        "out_of_page": int(stats.get("out_of_page", 0)),
        "label_count": int(stats.get("labels", 0)) + int(stats.get("net_labels", 0)),
    }
    sidecar: dict[str, Any] = {
        "schema": "schc.sidecar.v2",
        "version": 2,
        "scene_hash": scene["scene_hash"],
        "element_count": scene["element_count"],
        "page": scene["page"],
        "coordinate_space": scene["coordinate_space"],
        "font": scene["font"],
        "symbols": scene["symbols"],
        "wires": scene["wires"],
        "junctions": scene["junctions"],
        "labels": scene["labels"],
        "net_labels": scene["net_labels"],
        "ports": list(labeled.get("ports") or []),
        "body_ink": [symbol["ink_bbox"] for symbol in scene["symbols"]],
        "readability": readability,
        "elements": scene["elements"],
        "ink_bbox": scene["ink_bbox"],
    }
    return sidecar


def dumps(sidecar: dict[str, Any]) -> str:
    """Canonical JSON text for a sidecar (stable key order)."""
    return json.dumps(sidecar, ensure_ascii=False, indent=2, sort_keys=False) + "\n"


def write(labeled: dict, path: str, page: dict | None = None,
          coordinate_space: dict | None = None,
          config: dict | None = None) -> str:
    """Build and write the sidecar JSON; returns the path."""
    sidecar = build(labeled, page=page, coordinate_space=coordinate_space,
                    config=config)
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(dumps(sidecar))
    return path


__all__ = ["build", "dumps", "write"]
