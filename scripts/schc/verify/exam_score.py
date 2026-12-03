#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Exam score: one 0-100 number for "could this sheet be handed in".

The score is a transparent weighted sum of the three verification blocks; it
is intentionally not a second rule engine.  Weights are exposed in
``WEIGHTS`` so tests and tools can explain every deducted point.

    exam_score = 100
                 - 12 per ERC error      - 3 per ERC warning
                 - 15 per DRC error      - 4 per DRC warning
                 - (100 - readability.score)
"""
from __future__ import annotations

from typing import Any, Mapping

WEIGHTS = {
    "erc_error": 12.0,
    "erc_warning": 3.0,
    "drc_error": 15.0,
    "drc_warning": 4.0,
}


def compute(erc: Mapping[str, Any] | None = None,
            drc_block: Mapping[str, Any] | None = None,
            readability: Mapping[str, Any] | None = None,
            ) -> tuple[int, dict[str, Any]]:
    """Return ``(exam_score, cost_breakdown)`` from report blocks."""
    erc = erc or {}
    drc_block = drc_block or {}
    readability = readability or {}
    erc_errors = len(erc.get("errors") or [])
    erc_warnings = len(erc.get("warnings") or [])
    drc_status = str(drc_block.get("status") or "")
    drc_errors = len(drc_block.get("errors") or [])
    drc_warnings = len(drc_block.get("warnings") or [])
    readability_score = readability.get("score")
    readability_score = 100.0 if readability_score is None else float(readability_score)

    penalty_erc_err = WEIGHTS["erc_error"] * erc_errors
    penalty_erc_warn = WEIGHTS["erc_warning"] * erc_warnings
    penalty_drc_err = WEIGHTS["drc_error"] * drc_errors
    penalty_drc_warn = WEIGHTS["drc_warning"] * drc_warnings
    penalty_read = max(0.0, 100.0 - readability_score)
    total = (penalty_erc_err + penalty_erc_warn + penalty_drc_err
             + penalty_drc_warn + penalty_read)
    score = int(round(max(0.0, min(100.0, 100.0 - total))))
    breakdown = {
        "erc_error": erc_errors,
        "erc_warning": erc_warnings,
        "drc_error": drc_errors,
        "drc_warning": drc_warnings,
        "erc_penalty": round(penalty_erc_err + penalty_erc_warn, 2),
        "drc_penalty": round(penalty_drc_err + penalty_drc_warn, 2),
        "readability_penalty": round(penalty_read, 2),
        "drc_status": drc_status or "skipped",
        "weights": dict(WEIGHTS),
    }
    return score, breakdown


def from_report(report: Mapping[str, Any]) -> tuple[int, dict[str, Any]]:
    return compute(report.get("erc"), report.get("drc"), report.get("readability"))


__all__ = ["WEIGHTS", "compute", "from_report"]
