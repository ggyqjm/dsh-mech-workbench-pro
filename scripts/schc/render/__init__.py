"""Schematic Compiler v3 — rendering package.

Public modules:
  * :mod:`schc.render.scene`   — ``build_scene(labeled, ...)`` / ``build_pages``:
    the single backend-neutral geometry source (contract §0.4).
  * :mod:`schc.render.style`   — ``StyleSpec`` + ``exam|textbook|datasheet`` presets.
  * :mod:`schc.render.frame`   — page frame / title block / port glyphs.
  * :mod:`schc.render.svg`     — ``render(labeled, ...) -> str`` and page sets.
  * :mod:`schc.render.tikz`    — ``build_tikz(labeled, ...) -> FinalIR`` and page sets.
  * :mod:`schc.render.sidecar` — ``schc.sidecar.v3`` per-page sidecars.

Both serializers consume the same scene element list, so TikZ and SVG are two
views of one geometry; TikZ failures raise (no silent downgrade).
"""
from __future__ import annotations

from . import frame, sidecar, style, svg, tikz
from .scene import build_pages, build_scene, scene_hash
from .style import STYLE_PRESETS, StyleSpec, resolve_style

__all__ = ["STYLE_PRESETS", "StyleSpec", "build_pages", "build_scene", "frame",
           "resolve_style", "scene_hash", "sidecar", "style", "svg", "tikz"]
