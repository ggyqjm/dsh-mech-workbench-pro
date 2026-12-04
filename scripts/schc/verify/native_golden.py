#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Native golden gate — the v3 "42+7, 0 hard defects, 0 allowlist" gate.

Compiles every electrical corpus entry through the native pipeline
(frontend → place → route → label), then runs:

    * the frozen v2 ERC/DRC report (hard errors),
    * the page-aware gate (``page_gate``: page bbox/ports/labels/cross-page),
    * the native exam gate (``exam_gate``: v1 D1..D7 sheet hard errors).

There is **no allowlist**.  ``ALLOWLIST_PATHS`` is empty on purpose and the
runner additionally refuses to run when an allowlist file exists under
``test/corpus`` — a figure that fails is a defect to fix, not to exempt
(contract §6).

Corpus accounting is enforced, not assumed: the loader must yield exactly 42
golden specs (34 electrical + 8 templates) and 7 synthetic specs.  Template
specs (waveform/struct/curve) carry no netlist and are rendered by the v1
template path; they are reported as ``template`` rows, never silently dropped.
"""
from __future__ import annotations

import json
import os
import time
import traceback
from typing import Any, Callable, Iterable, Mapping

from . import corpus, exam_gate, page_gate, pages, report

#: Deliberately empty: contract §6 forbids exemptions for the native gate.
ALLOWLIST_PATHS: tuple[str, ...] = ()

EXPECTED_GOLDEN = 42
EXPECTED_SYNTHETIC = 7


def repo_root() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.dirname(os.path.dirname(os.path.dirname(here)))


def _load_symbols(root: str, explicit: str | None = None,
                  disabled: bool = False) -> dict[str, Any]:
    if disabled:
        return {}
    from ..symbols.spec import load_library

    directory = explicit or os.path.join(root, "symbols")
    if not os.path.isdir(directory):
        return {}
    return load_library(directory)


def compile_native(spec: Mapping[str, Any], symbols: Mapping[str, Any]
                   ) -> dict[str, Any]:
    """Run frontend/place/route/label; return the four pass payloads."""
    from ..frontend import elaborate
    from ..place import solve as solve_placement
    from ..route import solve as solve_route
    from ..label import solve as solve_labels

    design = elaborate(dict(spec))
    if spec.get("open_ports"):
        # DesignIR.styles is free-form; ERC reads the v1 open_ports exemption.
        design.styles["open_ports"] = True
    placement = solve_placement(design, symbols, {})
    routed = solve_route(design, placement, symbols, {})
    labeled = solve_labels(design, routed, symbols, {})
    return {"design": design, "placement": placement, "routed": routed,
            "labeled": labeled}


def verify_entry(entry: corpus.CorpusEntry, symbols: Mapping[str, Any],
                 config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Compile and verify one corpus entry; a row shaped for the gate table."""
    started = time.perf_counter()
    row: dict[str, Any] = {"id": entry.id, "source": entry.source,
                           "kind": entry.kind, "hard": [], "warnings": []}
    if not entry.is_schematic:
        row.update({"status": "template", "reason": "no netlist (v1 template path)",
                    "hard_count": 0, "pages": 0,
                    "sec": round(time.perf_counter() - started, 3)})
        return row
    try:
        compiled = compile_native(entry.spec, symbols)
    except Exception as exc:  # noqa: BLE001 - the gate must report, not crash
        row.update({"status": "error", "error": "%s: %s" % (type(exc).__name__, exc),
                    "trace": traceback.format_exc()[-1500:], "hard_count": 1,
                    "hard": ["compile: %s: %s" % (type(exc).__name__, exc)]})
        row["sec"] = round(time.perf_counter() - started, 3)
        return row

    design = compiled["design"]
    placement = compiled["placement"]
    routed = compiled["routed"]
    labeled = compiled["labeled"]
    try:
        rep = report.build(design, routed=routed, labeled=labeled,
                           symbols=symbols, placement=placement)
    except Exception as exc:  # noqa: BLE001
        row.update({"status": "error",
                    "error": "report: %s: %s" % (type(exc).__name__, exc),
                    "hard_count": 1,
                    "hard": ["report: %s: %s" % (type(exc).__name__, exc)]})
        row["sec"] = round(time.perf_counter() - started, 3)
        return row
    pmap = pages.collect(design, placement=placement, routed=routed,
                         labeled=labeled)
    pgate = page_gate.run(design, placement=placement, routed=routed,
                          labeled=labeled, symbols=symbols, config=config)
    exam = exam_gate.run(design, labeled, symbols, pmap=pmap, config=config)

    erc_errors = [row_item["message"] for row_item in rep["erc"]["errors"]]
    drc_errors = [row_item["message"] for row_item in rep["drc"]["errors"]]
    page_errors = [row_item["message"] for row_item in pgate["errors"]]
    exam_hard = list(exam.get("hard") or [])
    hard: list[str] = []
    hard += ["erc: " + msg for msg in erc_errors]
    hard += ["drc: " + msg for msg in drc_errors]
    hard += ["page: " + msg for msg in page_errors]
    hard += ["exam: " + msg for msg in exam_hard]
    row.update({
        "status": "pass" if not hard else "fail",
        "components": len(design.sheet().components),
        "erc_errors": len(rep["erc"]["errors"]),
        "erc_warnings": len(rep["erc"]["warnings"]),
        "drc_errors": len(rep["drc"]["errors"]),
        "drc_warnings": len(rep["drc"]["warnings"]),
        "drc_rules": sorted({f["rule"] for f in rep["drc"]["errors"]}),
        "page_status": pgate["status"],
        "page_errors": len(pgate["errors"]),
        "page_warnings": len(pgate["warnings"]),
        "page_confirmed": [
            {"rule": f["rule"], "message": f["message"]}
            for f in pgate["errors"] + pgate["warnings"][:4]],
        "exam_status": exam["status"],
        "exam_hard": exam_hard,
        "exam_soft": [item for page in exam.get("pages") or []
                      for item in page.get("soft") or []],
        "exam_details": [
            {"page": page.get("page"),
             "pin_gaps": page.get("details", {}).get("pin_gaps") or [],
             "dangling": page.get("details", {}).get("dangling") or [],
             "label_on_wire": page.get("details", {}).get("label_on_wire") or [],
             "label_on_body": page.get("details", {}).get("label_on_body") or [],
             "missing_designators":
                 page.get("details", {}).get("missing_designators") or []}
            for page in exam.get("pages") or [] if page.get("hard")],
        "exam_score": exam.get("score"),
        "pages": len(pmap.pages),
        "page_map": pmap.stats(),
        "hard": hard,
        "hard_count": len(hard),
        "sec": round(time.perf_counter() - started, 3),
    })
    return row


def _find_allowlists(root: str) -> list[str]:
    """Any allowlist file under test/corpus is a contract violation."""
    found: list[str] = []
    base = os.path.join(root, "test", "corpus")
    if not os.path.isdir(base):
        return found
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d != "out")
        for name in sorted(filenames):
            low = name.lower()
            if "allowlist" in low or "allow_list" in low or "exempt" in low:
                found.append(os.path.relpath(os.path.join(dirpath, name), root))
    return found


def run(root: str | None = None, symbols: Mapping[str, Any] | None = None,
        only: Iterable[str] | None = None, config: Mapping[str, Any] | None = None,
        logger: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Run the native golden gate over the fixed 42+7 corpus."""
    root = root or repo_root()
    say = logger or (lambda _msg: None)
    allowlists = _find_allowlists(root)
    if symbols is None:
        symbols = _load_symbols(root)
    entries = corpus.load_corpus(root)
    counts = corpus.counts(entries)
    wanted = set(str(x) for x in (only or ()))
    if wanted:
        entries = [entry for entry in entries if entry.id in wanted]
        counts = corpus.counts(entries)

    corpus_issues: list[str] = []
    if not wanted:
        if counts["golden"] != EXPECTED_GOLDEN:
            corpus_issues.append("golden corpus has %d entries, expected %d"
                                 % (counts["golden"], EXPECTED_GOLDEN))
        if counts["synthetic"] != EXPECTED_SYNTHETIC:
            corpus_issues.append("synthetic corpus has %d entries, expected %d"
                                 % (counts["synthetic"], EXPECTED_SYNTHETIC))
    if allowlists:
        corpus_issues.append("allowlist file(s) present (contract forbids them): %s"
                             % ", ".join(allowlists))

    rows: list[dict[str, Any]] = []
    for entry in entries:
        row = verify_entry(entry, symbols, config=config)
        rows.append(row)
        say("[%-4s] %-6s %s" % (
            "PASS" if row["status"] == "pass" else
            ("SKIP" if row["status"] == "template" else "FAIL"),
            entry.id,
            "; ".join(row.get("hard") or [])[:220] or
            ("%d page(s), exam %s" % (row.get("pages", 0), row.get("exam_score")))
            if row["status"] != "template" else row.get("reason", "")))

    native_rows = [row for row in rows if row["status"] != "template"]
    template_rows = [row for row in rows if row["status"] == "template"]
    hard_rows = [row for row in native_rows if row.get("hard")]
    error_rows = [row for row in native_rows if row["status"] == "error"]
    total_hard = sum(int(row.get("hard_count") or 0) for row in native_rows)
    ok = not hard_rows and not corpus_issues and not error_rows
    payload = {
        "format": "schc.native-golden-gate.v1",
        "ok": ok,
        "corpus": counts,
        "native_checked": len(native_rows),
        "template_skipped": len(template_rows),
        "failed": len(hard_rows),
        "errors": len(error_rows),
        "hard_issues": total_hard,
        "allowlist": 0,
        "allowlist_files": allowlists,
        "corpus_issues": corpus_issues,
        "rows": rows,
    }
    return payload


def summary_text(payload: Mapping[str, Any]) -> str:
    counts = payload.get("corpus") or {}
    lines = [
        "native golden gate: %s" % ("PASS" if payload.get("ok") else "FAIL"),
        "  corpus: %d (%d golden + %d synthetic); native-checked %d; "
        "template-skipped %d"
        % (counts.get("total", 0), counts.get("golden", 0),
           counts.get("synthetic", 0), payload.get("native_checked", 0),
           payload.get("template_skipped", 0)),
        "  hard issues: %d across %d figure(s); compile errors: %d; allowlist: %d"
        % (payload.get("hard_issues", 0), payload.get("failed", 0),
           payload.get("errors", 0), payload.get("allowlist", 0)),
    ]
    by_source: dict[str, int] = {}
    for row in payload.get("rows") or []:
        for item in row.get("hard") or []:
            source = str(item).split(":", 1)[0]
            by_source[source] = by_source.get(source, 0) + 1
    if by_source:
        lines.append("  hard by source: %s"
                     % ", ".join("%s=%d" % (key, by_source[key])
                                 for key in sorted(by_source)))
    for issue in payload.get("corpus_issues") or []:
        lines.append("  CORPUS ISSUE: %s" % issue)
    for row in payload.get("rows") or []:
        if row.get("hard"):
            lines.append("  FAIL %-6s %s" % (row["id"],
                                             "; ".join(row["hard"])[:400]))
    return "\n".join(lines)


def write_json(payload: Mapping[str, Any], path: str) -> str:
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=1)
        handle.write("\n")
    return path


__all__ = ["ALLOWLIST_PATHS", "EXPECTED_GOLDEN", "EXPECTED_SYNTHETIC",
           "repo_root", "compile_native", "verify_entry", "run", "summary_text",
           "write_json"]