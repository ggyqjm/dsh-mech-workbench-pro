"""Schematic Compiler v3 — label solver package.

Public entry points: ``solve(design, routed, symbols, config) -> LabeledIR``
(single page; multi-page dispatch when ``routed["pages"]`` is present) and
``solve_pages(...)`` (explicit PageIR per-page solve).  See
:mod:`schc.label.solve` for the algorithm, :mod:`schc.label.metrics` for the
single text-measurement implementation (real TikZ-probed metrics with a
committed cache) and :mod:`schc.label.annotations` for per-page global
annotations.
"""
from __future__ import annotations

from .annotations import (PageLayout, annotate_page, build_page_annotations,
                          content_rect, page_number_text, port_slots,
                          resolve_page_layout)
from .fontprobe import (FontProbeError, build_cache, load_cache,
                        probe_font_metrics, write_cache)
from .metrics import (FontMetricsError, TextStyle, metrics_source,
                      resolve_text_style, text_rect, text_size)
from .solve import DEFAULT_CONFIG, resolve_page, solve, solve_pages, validate

__all__ = ["DEFAULT_CONFIG", "TextStyle", "FontMetricsError", "FontProbeError",
           "PageLayout", "annotate_page", "build_page_annotations", "build_cache",
           "content_rect", "load_cache", "metrics_source", "page_number_text",
           "port_slots", "probe_font_metrics", "resolve_page_layout",
           "resolve_text_style", "text_rect", "text_size", "resolve_page",
           "solve", "solve_pages", "validate", "write_cache"]
