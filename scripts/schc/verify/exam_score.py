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

``NON_PENALIZED_DRC_RULES`` lists DRC rules that stay in ``drc.warnings`` as
drafting diagnostics but do not deduct points.  DRC-010 (an off-grid free
wire vertex) is one: the native schc placer works in absolute page
coordinates, so its corners are not expected to sit on the 0.5-cell drafting
grid; flooding the score with those notes made a clean adder sheet score 9
while the same report claimed "DRC 0".
"""
from __future__ import annotations

from typing import Any, Mapping

WEIGHTS = {
    "erc_error": 12.0,
    "erc_warning": 3.0,
    "drc_error": 15.0,
    "drc_warning": 4.0,
}

# DRC rules reported in drc.warnings but excluded from the score penalty.
NON_PENALIZED_DRC_RULES = frozenset({"DRC-010"})


def _penalized_drc_warnings(drc_block: Mapping[str, Any]) -> list[Any]:
    warnings = list(drc_block.get("warnings") or [])
    return [w for w in warnings
            if str((w or {}).get("rule") if isinstance(w, Mapping) else "")
            not in NON_PENALIZED_DRC_RULES]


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
    drc_warnings_all = len(drc_block.get("warnings") or [])
    drc_warnings_counted = _penalized_drc_warnings(drc_block)
    drc_warnings = len(drc_warnings_counted)
    readability_score = readability.get("score")
    readability_score = 100.0 if readability_score is None else float(readability_score)

    penalty_erc_err = WEIGHTS["erc_error"] * erc_errors
    penalty_erc_warn = WEIGHTS["erc_warning"] * erc_warnings
    penalty_drc_err = WEIGHTS["drc_error"] * drc_errors
    penalty_drc_warn = WEIGHTS["drc_warning"] * drc_warnings
    penalty_read = max(0.0, 100.0 - readability_score)
    total = (penalty_erc_err + penalty_erc_warn + penalty_drc_err
             + penalty_drc_warn + penalty_read)
    raw_score = int(round(max(0.0, min(100.0, 100.0 - total))))
    # 硬伤一票否决：ERC 错误（电源短路、引脚冲突等）或 DRC 错误（开路、
    # 短路、悬空引脚、导线穿体、越出图框、元件重叠等）说明这张图在电气或
    # 图面上根本站不住，不是“扣几分”的问题——卷面分直接记 0（原始加权分
    # 保留在 raw_score 里，便于定位扣分来源）。
    hard_fail = (erc_errors + drc_errors) > 0
    score = 0 if hard_fail else raw_score
    breakdown = {
        "erc_error": erc_errors,
        "erc_warning": erc_warnings,
        "drc_error": drc_errors,
        "drc_warning": drc_warnings,
        "drc_warnings_reported": drc_warnings_all,
        "drc_warnings_not_penalized": drc_warnings_all - drc_warnings,
        "erc_penalty": round(penalty_erc_err + penalty_erc_warn, 2),
        "drc_penalty": round(penalty_drc_err + penalty_drc_warn, 2),
        "readability_penalty": round(penalty_read, 2),
        "raw_score": raw_score,
        "hard_fail": hard_fail,
        "hard_fail_rules": sorted({str(e.get("rule")) for e in list(
            erc.get("errors") or []) + list(drc_block.get("errors") or [])
            if isinstance(e, Mapping) and e.get("rule")}),
        "drc_status": drc_status or "skipped",
        "weights": dict(WEIGHTS),
        "non_penalized_drc_rules": sorted(NON_PENALIZED_DRC_RULES),
    }
    return score, breakdown


def from_report(report: Mapping[str, Any]) -> tuple[int, dict[str, Any]]:
    return compute(report.get("erc"), report.get("drc"), report.get("readability"))


__all__ = ["WEIGHTS", "NON_PENALIZED_DRC_RULES", "compute", "from_report"]
