#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Report builder — the single entry point behind contract §5.

    verify.report.build(design, routed=None, labeled=None,
                        symbols=None, config=None) -> dict

The returned dict always has the frozen five top-level keys::

    {"version": 2,
     "erc": {"errors": [...], "warnings": [...]},
     "drc": {"errors": [...], "warnings": [...]},
     "readability": {"score": ..., "label_overlap": ...,
                     "label_on_wire": ..., "crossings": ..., "wire_length": ...},
     "exam_score": ...,
     "cost_breakdown": {...}}

Extra keys inside ``erc``/``drc`` (``status``, ``checked``, ``rules``) and in
``cost_breakdown`` are diagnostics; consumers that validate the frozen shape
only need to ignore unknown keys.
"""
from __future__ import annotations

from typing import Any, Mapping

from .. import ir
from . import drc, erc, exam_score, model, readability


def build(design: ir.Design | Mapping[str, Any], routed: Any = None,
          labeled: Any = None, symbols: Any = None,
          config: Mapping[str, Any] | None = None,
          placement: Any = None) -> dict[str, Any]:
    """Build a full verification report for one design."""
    d = model.as_design(design)
    # LabeledIR extends RoutedIR (contract §4); a caller that only has the
    # labeled result still gets wire-level DRC/readability.
    if routed is None and labeled is not None:
        lab = model.labeled_dict(labeled)
        if "wires" in lab:
            routed = labeled
    erc_block = erc.run(d, symbols=symbols, config=config)
    if routed is None and placement is None:
        drc_block: dict[str, Any] = {
            "errors": [], "warnings": [], "status": "skipped",
            "checked": {}, "rules": list(drc.DRC_RULES),
        }
    else:
        drc_block = drc.run(d, routed=routed, placement=placement,
                            symbols=symbols, config=config)
    read = readability.analyze(d, routed=routed, labeled=labeled,
                               symbols=symbols, config=config)
    read_block = readability.public_block(read)
    score, breakdown = exam_score.compute(erc_block, drc_block, read_block)
    breakdown["readability_details"] = {
        key: read["details"][key]
        for key in ("labels", "estimated_rects", "label_on_body", "off_grid",
                    "status", "penalty_breakdown")
        if key in read["details"]
    }
    return {
        "version": 2,
        "erc": erc_block,
        "drc": drc_block,
        "readability": read_block,
        "exam_score": score,
        "cost_breakdown": breakdown,
    }


def summary(report: Mapping[str, Any]) -> dict[str, Any]:
    """Compact counters for CLI tables and golden entries."""
    erc_block = report.get("erc") or {}
    drc_block = report.get("drc") or {}
    read = report.get("readability") or {}
    return {
        "erc_errors": len(erc_block.get("errors") or []),
        "erc_warnings": len(erc_block.get("warnings") or []),
        "drc_errors": len(drc_block.get("errors") or []),
        "drc_warnings": len(drc_block.get("warnings") or []),
        "drc_status": drc_block.get("status"),
        "readability_score": read.get("score"),
        "label_overlap": read.get("label_overlap"),
        "label_on_wire": read.get("label_on_wire"),
        "crossings": read.get("crossings"),
        "wire_length": read.get("wire_length"),
        "exam_score": report.get("exam_score"),
    }


__all__ = ["build", "summary"]
