"""Schematic Compiler v2 — label solver package.

Public entry point: ``solve(design, routed, symbols, config) -> LabeledIR``
(contract §4).  See :mod:`schc.label.solve` for the algorithm and
:mod:`schc.label.metrics` for the single text-measurement implementation.
"""
from __future__ import annotations

from .metrics import TextStyle, resolve_text_style, text_rect, text_size
from .solve import DEFAULT_CONFIG, resolve_page, solve, validate

__all__ = ["DEFAULT_CONFIG", "TextStyle", "resolve_text_style", "text_rect",
           "text_size", "resolve_page", "solve", "validate"]
