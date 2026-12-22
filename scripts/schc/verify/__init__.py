#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v3 — verification package.

Public surface (contract §5):

    from schc.verify import report
    report.build(design, routed=None, labeled=None, symbols=None, config=None)

Sub-modules (v2):

    erc          electrical rule check on DesignIR
    drc          geometry design rule check on Placement/RoutedIR
    readability  label/wire readability metrics + score
    exam_score   0-100 combined sheet score
    report       frozen-schema report builder
    golden       golden report snapshots (compare/update)
    corpus       fixed 42+7 corpus loader
    random_specs deterministic legal-spec generator
    mutation     positive/negative fixtures + mutation self-proof

v3 gates (``python -m schc.verify <gate>``):

    pages        page view normal form over Placement/Routed/Labeled IR
    page_gate    page-aware DRC + ERC (PDRC-*/PERC-*)
    exam_gate    native exam hard checks (v1 D1..D7) on page scenes
    native_golden native golden gate: 42+7, 0 hard defects, 0 allowlist
    visual       PNG/SSIM visual regression against a stored baseline
    determinism  same spec twice ⇒ identical TikZ/SVG/sidecar bytes
    perf         50-component geometry <2s, whole corpus <60s
    random1000   1000-spec deterministic random corpus gate
"""
from __future__ import annotations

from . import (analog, behavioral, corpus, determinism, drc, electrical, erc, exam_gate,
               exam_score, functional, golden, model, mutation, native_golden, nonlinear,
               page_gate, pages, perf, random1000, random_specs, readability,
               report, transient, visual)

__all__ = ["corpus", "determinism", "drc", "erc", "exam_gate", "exam_score",
           "analog", "behavioral", "electrical", "functional", "golden", "model", "mutation", "native_golden", "nonlinear", "page_gate",
           "pages", "perf", "random1000", "random_specs", "readability",
           "report", "transient", "visual"]