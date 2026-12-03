"""Schematic Compiler v2 — rendering package.

Public modules:
  * :mod:`schc.render.svg`     — ``render(labeled, page, coordinate_space, config) -> str``
  * :mod:`schc.render.sidecar` — ``build(labeled, page, coordinate_space) -> dict``

Both consume :func:`schc.render.scene.build_scene`, the single geometry source.
"""
from __future__ import annotations

from .scene import build_scene, scene_hash
from . import sidecar, svg

__all__ = ["build_scene", "scene_hash", "sidecar", "svg"]
