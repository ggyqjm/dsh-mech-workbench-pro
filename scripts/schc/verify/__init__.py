#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — verification package.

Public surface (contract §5):

    from schc.verify import report
    report.build(design, routed=None, labeled=None, symbols=None, config=None)

Sub-modules:

    erc          electrical rule check on DesignIR
    drc          geometry design rule check on Placement/RoutedIR
    readability  label/wire readability metrics + score
    exam_score   0-100 combined sheet score
    report       frozen-schema report builder
    golden       golden report snapshots (compare/update)
    corpus       fixed 42+7 corpus loader
    random_specs deterministic legal-spec generator
    mutation     positive/negative fixtures + mutation self-proof
"""
from __future__ import annotations

from . import (corpus, drc, erc, exam_score, golden, model, mutation,
               random_specs, readability, report)

__all__ = ["corpus", "drc", "erc", "exam_score", "golden", "model",
           "mutation", "random_specs", "readability", "report"]
