#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Performance gate (contract §6): 50-component geometry < 2s, 42 figures < 60s.

What is timed (and why):

* ``geometry_50``  — the 50-component *geometry* pass: frontend → place
  (layout geometry). This is the "50 元件几何 < 2s" budget.
* ``verify_50``    — the whole verification stack (report ERC/DRC +
  page-aware DRC/ERC + native exam) on the same 50-component figure: the
  verification side of the same budget.
* ``corpus``       — all 42+9 electrical figures through the complete native
  pipeline (frontend/place/route/label) *and* the complete verification stack;
  this is the "42 图全量 < 60s" budget.
* ``solve_50``     — full 50-component pipeline including routing, reported
  for triage only (routing cost is a t4 concern, and the contract phrases the
  50-part budget as geometry).

TeX compilation is deliberately excluded: publish is an external process per
figure (tectonic) whose runtime depends on the local cache; the visual gate
measures that wall time separately.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Iterable, Mapping

from . import corpus, exam_gate, native_golden, page_gate, pages, report

DEFAULT_GEOMETRY_BUDGET_S = 2.0
DEFAULT_CORPUS_BUDGET_S = 60.0


def build_50_component_spec() -> dict[str, Any]:
    """A deterministic 25-stage RC ladder: 51 components, 27 nets."""
    nodes = ["VIN"] + ["N%d" % (i + 1) for i in range(25)]
    netlist: list[dict[str, Any]] = [
        {"type": "V", "name": "V1", "nodes": ["VIN", "0"], "value": 5.0}]
    for index in range(25):
        netlist.append({"type": "R", "name": "R%d" % (index + 1),
                        "nodes": [nodes[index], nodes[index + 1]],
                        "value": "10k"})
        netlist.append({"type": "C", "name": "C%d" % (index + 1),
                        "nodes": [nodes[index + 1], "0"], "value": "10n"})
    return {"id": "PERF50", "netlist": netlist,
            "port_names": {"VIN": "IN", nodes[-1]: "OUT"},
            "open_ports": True}


def _pipeline(spec: Mapping[str, Any], symbols: Mapping[str, Any],
              timing: dict[str, float] | None = None) -> dict[str, Any]:
    from ..frontend import elaborate
    from ..place import solve as solve_placement
    from ..route import solve as solve_route
    from ..label import solve as solve_labels

    marks: dict[str, float] = {}
    t0 = time.perf_counter()
    design = elaborate(dict(spec))
    if spec.get("open_ports"):
        design.styles["open_ports"] = True
    t1 = time.perf_counter()
    placement = solve_placement(design, symbols, {})
    t2 = time.perf_counter()
    routed = solve_route(design, placement, symbols, {})
    t3 = time.perf_counter()
    labeled = solve_labels(design, routed, symbols, {})
    t4 = time.perf_counter()
    marks.update({"frontend": t1 - t0, "place": t2 - t1,
                  "route": t3 - t2, "label": t4 - t3, "total": t4 - t0})
    if timing is not None:
        timing.update(marks)
    return {"design": design, "placement": placement, "routed": routed,
            "labeled": labeled, "timing": marks}


def _verify(compiled: Mapping[str, Any], symbols: Mapping[str, Any]) -> dict[str, Any]:
    design = compiled["design"]
    placement = compiled["placement"]
    routed = compiled["routed"]
    labeled = compiled["labeled"]
    rep = report.build(design, routed=routed, labeled=labeled,
                       symbols=symbols, placement=placement)
    pmap = pages.collect(design, placement=placement, routed=routed,
                         labeled=labeled)
    pgate = page_gate.run(design, placement=placement, routed=routed,
                          labeled=labeled, symbols=symbols)
    exam = exam_gate.run(design, labeled, symbols, pmap=pmap)
    return {"erc_errors": len(rep["erc"]["errors"]),
            "drc_errors": len(rep["drc"]["errors"]),
            "page_errors": len(pgate["errors"]),
            "exam_hard": len(exam.get("hard") or [])}


def _time_call(func: Callable[[], Any]) -> tuple[float, Any]:
    started = time.perf_counter()
    value = func()
    return time.perf_counter() - started, value


def run(root: str | None = None, symbols: Mapping[str, Any] | None = None,
        geometry_budget: float = DEFAULT_GEOMETRY_BUDGET_S,
        corpus_budget: float = DEFAULT_CORPUS_BUDGET_S,
        only: Iterable[str] | None = None,
        logger: Callable[[str], None] | None = None) -> dict[str, Any]:
    root = root or native_golden.repo_root()
    say = logger or (lambda _msg: None)
    if symbols is None:
        symbols = native_golden._load_symbols(root)
    entries = [entry for entry in corpus.load_corpus(root) if entry.is_schematic]
    wanted = set(str(x) for x in (only or ()))
    if wanted:
        entries = [entry for entry in entries if entry.id in wanted]

    # Warm-up: import bytecode and lazily-built tables are not geometry cost.
    warm = next((entry for entry in entries if entry.id == "SYN02"),
                entries[-1] if entries else None)
    if warm is not None:
        try:
            _pipeline(warm.spec, symbols)
        except Exception as exc:  # noqa: BLE001 - the measured run reports it
            say("warm-up failed: %s: %s" % (type(exc).__name__, exc))

    fifty = build_50_component_spec()
    fifty_error = ""
    try:
        fifty_timing: dict[str, float] = {}
        fifty_compiled = _pipeline(fifty, symbols, fifty_timing)
        geometry_50 = float(fifty_timing["frontend"]) + float(fifty_timing["place"])
        solve_50 = float(fifty_timing["total"])
        verify_50, fifty_verify = _time_call(lambda: _verify(fifty_compiled, symbols))
    except Exception as exc:  # noqa: BLE001
        fifty_error = "%s: %s" % (type(exc).__name__, exc)
        geometry_50 = solve_50 = verify_50 = float("inf")
        fifty_timing, fifty_verify = {}, {}

    rows: list[dict[str, Any]] = []
    total = 0.0
    compile_total = 0.0
    verify_total = 0.0
    corpus_error = ""
    for entry in entries:
        started = time.perf_counter()
        components = None
        checks: dict[str, Any] = {}
        compile_sec = float("inf")
        verify_sec = float("inf")
        try:
            compiled = _pipeline(entry.spec, symbols)
            compile_sec = time.perf_counter() - started
            t_verify = time.perf_counter()
            checks = _verify(compiled, symbols)
            verify_sec = time.perf_counter() - t_verify
            components = len(compiled["design"].sheet().components)
        except Exception as exc:  # noqa: BLE001
            corpus_error = "%s: %s: %s" % (entry.id, type(exc).__name__, exc)
        elapsed = time.perf_counter() - started
        rows.append({"id": entry.id, "sec": round(elapsed, 3),
                     "compile_sec": round(compile_sec, 3),
                     "verify_sec": round(verify_sec, 3),
                     "components": components, **checks})
        total += elapsed
        compile_total += compile_sec
        verify_total += verify_sec

    ok = (not fifty_error and not corpus_error
          and geometry_50 <= geometry_budget
          and verify_50 <= geometry_budget
          and total <= corpus_budget)
    say("[%s] 50-component geometry (frontend+place): %.3fs (budget %.2fs)%s"
        % ("PASS" if geometry_50 <= geometry_budget and not fifty_error else "FAIL",
           geometry_50, geometry_budget,
           "" if not fifty_error else " error=" + fifty_error))
    say("[%s] 50-component verification stack: %.3fs (budget %.2fs)"
        % ("PASS" if verify_50 <= geometry_budget else "FAIL",
           verify_50, geometry_budget))
    say("[info] 50-component full pipeline incl. route: %.3fs" % solve_50)
    say("[%s] corpus compilation+verification (%d figures): %.3fs (budget %.2fs)%s"
        % ("PASS" if total <= corpus_budget and not corpus_error else "FAIL",
           len(rows), total, corpus_budget,
           "" if not corpus_error else " error=" + corpus_error))
    return {"ok": ok, "geometry_budget": geometry_budget,
            "corpus_budget": corpus_budget,
            "fifty": {"geometry_sec": round(geometry_50, 3),
                      "solve_sec": round(solve_50, 3),
                      "verify_sec": round(verify_50, 3),
                      "timing": {k: round(v, 3) for k, v in fifty_timing.items()},
                      "checks": fifty_verify, "error": fifty_error},
            "corpus": {"sec": round(total, 3),
                       "compile_sec": round(compile_total, 3),
                       "verify_sec": round(verify_total, 3),
                       "count": len(rows),
                       "error": corpus_error, "rows": rows}}


def summary_text(payload: Mapping[str, Any]) -> str:
    fifty = payload.get("fifty") or {}
    corpus_block = payload.get("corpus") or {}
    return "\n".join([
        "perf: %s" % ("PASS" if payload.get("ok") else "FAIL"),
        "  50-component geometry: %.3fs (budget %.2fs)"
        % (float(fifty.get("geometry_sec", 0.0)),
           float(payload.get("geometry_budget", 0.0))),
        "  50-component verification: %.3fs (budget %.2fs)"
        % (float(fifty.get("verify_sec", 0.0)),
           float(payload.get("geometry_budget", 0.0))),
        "  corpus compile+verify (%d figures): %.3fs (budget %.2fs); "
        "compile %.3fs + verify %.3fs"
        % (int(corpus_block.get("count", 0)), float(corpus_block.get("sec", 0.0)),
           float(payload.get("corpus_budget", 0.0)),
           float(corpus_block.get("compile_sec", 0.0)),
           float(corpus_block.get("verify_sec", 0.0))),
    ])


__all__ = ["DEFAULT_GEOMETRY_BUDGET_S", "DEFAULT_CORPUS_BUDGET_S",
           "build_50_component_spec", "run", "summary_text"]